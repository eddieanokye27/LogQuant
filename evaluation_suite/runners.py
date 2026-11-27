"""Label-free comparison runners; callers supply validated original evidence."""
from dataclasses import dataclass
from pydantic import model_serializer
from datetime import datetime
import hashlib
from time import perf_counter
from typing import Literal
from uuid import uuid4
from logquant.ingestion.models import Contract, IngestionResult, LogRecord, SOURCE_NAMES
from logquant.evidence.contracts import Citation, EvidenceRecord
from logquant.agents.contracts import RCAResponse, ExecutionBudget
from logquant.agents.prompts import COMMON, CATALOGUE_TEXT, AgentRequest, Message, PromptBody, canonical
from logquant.agents.validation import AgentEvidence, validate_response, prepare_evidence
from logquant.agents.workflow import execute
from logquant.agents.provider import strict_schema, MODEL
from logquant.evidence.contracts import EvidenceResult
from .contracts import Outcome

class DirectRequest(AgentRequest):
    prompt_version: Literal['single-rca-v1'] = 'single-rca-v1'

class FullRecord(Contract):
    citation: Citation
    record: LogRecord

class FullPayload(Contract):
    mode: Literal['complete-diagnostic-observations','uniform-observed-records-component'] = 'complete-diagnostic-observations'
    run_id: str
    evidence: tuple[FullRecord, ...]

    @model_serializer
    def wire(self):
        return {'mode':self.mode,'run_id':self.run_id,'encoding':'original-physical-jsonl-once-v1',
                'evidence':[{'citation':e.citation.model_dump(mode='json'),'timestamp':e.record.timestamp.isoformat(),
                             'service':e.record.service,'raw_text':e.record.raw_text} for e in self.evidence]}

@dataclass(frozen=True)
class FullEvidence:
    payload: FullPayload


def full_evidence(ingestion: IngestionResult, run_id: str) -> FullEvidence:
    if not ingestion.complete or not ingestion.records: raise ValueError('Complete nonempty ingestion required')
    records = sorted(ingestion.records, key=lambda r: (r.timestamp, SOURCE_NAMES.index(r.source), r.line_number))
    if len({r.line_id for r in records}) != len(records): raise ValueError('Duplicate source identity')
    if any(r.line_id != f'{r.source}:{r.line_number}' for r in records): raise ValueError('Invalid citation identity')
    return FullEvidence(FullPayload(run_id=run_id, evidence=tuple(FullRecord(
        citation=Citation(run_id=run_id,line_id=r.line_id),record=r) for r in records)))


def direct_request(evidence, budget, counter, previous=None, errors=(), *, repair_feedback_factory=None):
    data = {'evidence': evidence.payload.model_dump(mode='json')}
    if hasattr(evidence, 'limitations'): data['evidence_limitations'] = evidence.limitations.model_dump(mode='json')
    else: data['coverage_note'] = 'All supplied diagnostic observations, not certified collection boundaries. No detector candidate is asserted.'
    instruction = COMMON+'\nCatalogue v1: '+CATALOGUE_TEXT+'\nSingle RCA: analyze original records directly, with no Triage summary. Return supported diagnosis or abstain. Separate observations from causal inferences; provide human-review mitigations for the leading hypothesis.'
    messages = [Message(role='system',content=instruction),Message(role='user',content=canonical(data))]
    if previous is not None:
        feedback=({'previous_output':previous,'validation_errors':errors} if repair_feedback_factory is None else repair_feedback_factory(evidence,previous,errors))
        messages.append(Message(role='user',content=canonical({'repair_feedback':feedback})))
    body = PromptBody(messages=tuple(messages),response_schema=RCAResponse.model_json_schema())
    count = counter.count_request(body)
    if type(count) is not int or count < 0: raise ValueError('Invalid token estimate')
    if count > budget.max_input_tokens or count+budget.rca_output_tokens > budget.context_limit_tokens:
        raise ValueError('Complete request cannot fit; no truncation')
    return DirectRequest(stage='rca',body=body,max_output_tokens=budget.rca_output_tokens,
        timeout_seconds=budget.timeout_seconds,counter_identity=counter.identity,accounting_unit=counter.unit,
        input_count=count,repair=previous is not None)


async def direct(evidence, budget, counter, adapter, *, repair_feedback_factory=None):
    attempts=[]; response=None; reason=None; previous=None; errors=()
    for number in range(1, 2+budget.max_repair_attempts):
        try: request=direct_request(evidence,budget,counter,previous,errors,repair_feedback_factory=repair_feedback_factory)
        except ValueError as exc: reason=str(exc); break
        client_id=str(uuid4())
        outcome=await adapter.generate(request,client_id)
        attempt={'stage':'rca','number':number,'client_request_id':client_id,
                 'request':request.model_dump(mode='json'),'outcome':outcome.model_dump(mode='json'),
                 'schema_version':'rca-response-v1', 'wire_schema_sha256': hashlib.sha256(canonical(strict_schema(request.body.response_schema)).encode()).hexdigest(),
                 'validation_errors':[], 'validated':False}
        attempts.append(attempt)
        if outcome.status != 'completed': reason=outcome.status; break
        if ((outcome.usage.input_tokens is not None and outcome.usage.input_tokens > request.input_count)
            or (outcome.usage.output_tokens is not None and outcome.usage.output_tokens > request.max_output_tokens)):
            reason='Provider usage exceeds admitted budget'; break
        try: response=validate_response(outcome.raw_output,RCAResponse,evidence)
        except (ValueError,TypeError) as exc:
            # Pydantic errors omit invalid input values; raw output remains in attempt.
            from pydantic import ValidationError
            errors=tuple(e['msg'] for e in exc.errors(include_input=False)) if isinstance(exc,ValidationError) else (str(exc),)
            attempt['validation_errors']=list(errors);previous=outcome.raw_output
            reason='validation/repair allowance exhausted'
        else: attempt['validated']=True;reason=None;break
    return response,tuple(attempts),reason


async def run_variant(variant, ingestion, selection: EvidenceResult, budget, counter, adapter, *, mode='mocked-transport', scorable=True):
    if mode != 'mocked-transport': raise ValueError('Research/live execution requires a separately authorized admission adapter')
    if selection.report.input_usage != 'synthetic-test-only': raise ValueError('Only synthetic integration execution is enabled')
    if variant not in ('full-log','evidence-only','triage-rca'): raise ValueError('Unknown variant')
    budget=ExecutionBudget.model_validate_json(budget.model_dump_json())
    if adapter.model != MODEL or budget.context_limit_tokens > 400000 or max(budget.triage_output_tokens,budget.rca_output_tokens)>128000:
        raise ValueError('Budget/model exceeds supported profile')
    started=perf_counter();run_id=selection.report.run_id
    if not ingestion.complete: raise ValueError('Incomplete ingestion')
    if selection.report.diagnostic_sha256 != {s.source:s.sha256 for s in ingestion.report.sources}:
        raise ValueError('Evidence and complete-log diagnostic fingerprints differ')
    lookup={r.line_id:r for r in ingestion.records}
    for payload in selection.payloads:
        if payload.run_id!=run_id: raise ValueError('Mixed run evidence')
        for item in payload.evidence:
            if lookup.get(item.record.line_id)!=item.record:
                raise ValueError('Selected evidence differs from supplied original records')
    for audit in selection.report.bundles:
        if any(i not in lookup for i in audit.candidate.line_ids):
            raise ValueError('Candidate cites absent original records')
    audits=sorted(selection.report.bundles,key=lambda a:(a.candidate.start,a.candidate.candidate_id))
    if any(a.candidate.run_id != run_id for a in audits): raise ValueError('Mixed run candidates')
    ids=tuple(a.candidate.candidate_id for a in audits)
    if len(set(ids))!=len(ids): raise ValueError('Duplicate candidates')
    common=dict(run_id=run_id,variant=variant,candidate_ids=ids if variant!='full-log' else (),
                selected_candidate=ids[0] if ids and variant!='full-log' else None)
    if variant!='full-log' and not ids:
        if selection.report.status!='no_candidates' or selection.payloads: raise ValueError('No-candidate export mismatch')
        return Outcome(**common,status='no_candidate' if scorable else 'unscorable')
    try:
        if variant=='full-log': evidence=full_evidence(ingestion,run_id)
        else:
            matches=[p for p in selection.payloads if p.candidate_id==ids[0] and p.run_id==run_id]
            if len(matches)!=1: raise ValueError('First candidate evidence unavailable; no substitution')
            evidence=prepare_evidence(matches[0],audits[0])
        fingerprint=hashlib.sha256(canonical(evidence.payload.model_dump(mode='json')).encode()).hexdigest()
        if variant=='triage-rca':
            value=await execute(evidence,budget,counter,adapter,mode=mode)
            response=value.rca if value.status=='validated' else None
            attempts=tuple(a.model_dump(mode='json') for a in value.attempts);reason=value.terminal_reason
        else: response,attempts,reason=await direct(evidence,budget,counter,adapter)
        return Outcome(**common,status='validated' if response else 'processing_failure',response=response,
                       attempts=attempts,reason=reason,evidence_sha256=fingerprint,elapsed_seconds=perf_counter()-started)
    except (ValueError,TypeError) as exc:
        return Outcome(**common,status='processing_failure',reason=str(exc),elapsed_seconds=perf_counter()-started)
