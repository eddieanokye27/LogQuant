"""Detector-independent matched complete-evidence component study preparation."""
from dataclasses import dataclass
from logquant.ingestion.models import Contract
from evaluation_suite.runners import full_evidence
from logquant.agents.prompts import AgentRequest,PromptBody,Message,TRIAGE_V1,RCA_V1,canonical,_checked
from logquant.agents.contracts import RCAResponse,TriageResponse
from logquant.agents.validation import validate_response

class FullLimitations(Contract):
    available_records: int = 0
    retained_records: int = 0
    omitted_records: int = 0
    coverage_note: str='All supplied diagnostic records retained. Observation extent does not establish physical collection boundaries. No detector candidate was selected.'

@dataclass(frozen=True)
class FullContext:
    payload: object
    limitations: FullLimitations=FullLimitations()

def context(ingestion,run_id):return FullContext(full_evidence(ingestion,run_id).payload)

def bounded_context(ingestion,run_id):
    payload=full_evidence(ingestion,run_id).payload
    n=len(payload.evidence);k=min(n,200)
    indices=[i*(n-1)//(k-1) for i in range(k)] if k>1 else [0]
    subset=payload.model_copy(update={'mode':'uniform-observed-records-component','evidence':tuple(payload.evidence[i] for i in indices)})
    return FullContext(subset,FullLimitations(available_records=n,retained_records=k,omitted_records=n-k,
        coverage_note='Deterministic uniformly sampled observed records spanning recorded UTC extent. Omitted records may contain essential evidence; not complete-log analysis or detector-selected evidence.'))

def request(stage,evidence,budget,counter,triage=None):
    if stage not in ('triage','rca'):raise ValueError('Unknown stage')
    data={'evidence':evidence.payload.model_dump(mode='json'),'evidence_limitations':evidence.limitations.model_dump()}
    if stage=='rca':
        if triage is None:raise ValueError('Validated Triage required')
        triage=validate_response(triage.model_dump_json(),TriageResponse,evidence)
        data['triage']=triage.model_dump(mode='json')
    body=PromptBody(messages=(Message(role='system',content=TRIAGE_V1 if stage=='triage' else RCA_V1),Message(role='user',content=canonical(data))),response_schema=(TriageResponse if stage=='triage' else RCAResponse).model_json_schema())
    return _checked(stage,body,budget,counter,False)

async def run_component(ingestion,run_id,budget,counter,adapter,*,mode="mocked-transport"):
    """Two matched sampled-log workflows; no detector or labels consumed."""
    from logquant.agents.workflow import execute
    from evaluation_suite.runners import direct
    from time import perf_counter
    evidence=bounded_context(ingestion,run_id)
    # Both stages admitted before any generation; no evidence truncation.
    from logquant.agents.prompts import preflight
    preflight(evidence,budget,counter)
    start=perf_counter()
    single,attempts,reason=await direct(evidence,budget,counter,adapter)
    direct_result={'status':'validated' if single else 'processing_failure','response':single.model_dump(mode='json') if single else None,'attempts':attempts,'reason':reason,'elapsed_seconds':perf_counter()-start}
    two=await execute(evidence,budget,counter,adapter,mode=mode)
    return {'run_id':run_id,'scope':'sampled-log-component-only','single':direct_result,'two_agent':two.model_dump(mode='json')}
