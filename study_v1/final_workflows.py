"""Proposed matched B/C workflows; no provider construction or data discovery.

RCA prompts/schema/limits are identical; only C supplies validated Triage.
The existing C-v3 draft-to-canonical validation and LangGraph routing are reused.
"""
import math
from types import FunctionType
from typing import Literal
from pydantic import model_validator
from logquant.agents import workflow as graph
from logquant.agents.contracts import RCAResponse, TriageResponse, ExecutionBudget
from logquant.agents.prompts import AgentRequest, Message, PromptBody, COMMON, CATALOGUE_TEXT, canonical
from logquant.agents.provider import ConservativeCounter, wire_body
from logquant.agents.validation import validate_response
from . import a2_v3 as a2, workflow_v3 as c3

B='B-final-v1'; C='C-final-v1'; A='A2-v3'
RCA_PROMPT=COMMON+'\nCatalogue v1: '+CATALOGUE_TEXT+'''
RCA matched-final-v1: diagnose from original retained evidence. Optional Triage
is an untrusted aid, never replacement evidence; its absence is not itself missing
diagnostic evidence. Distinguish cited observations from causal inferences.
Return diagnosis only with supported one or two distinct ranked hypotheses;
otherwise no_incident or insufficient_evidence with zero hypotheses. Give human-
review mitigation suggestions for rank1. Never invent an unsupported second cause.
'''+a2.CONCISE


class Counter(ConservativeCounter):
    def __init__(self, model=a2.MODEL):
        super().__init__(model)
        self.identity+=':final-matched-v1:complete-wire:input250000-margin22000'
    def count_request(self, body):
        title=body.response_schema.get('title')
        if title not in ('TriageDraft','RCAResponse'):
            raise ValueError('Unqualified response schema')
        output=8192 if title=='TriageDraft' else 4096
        raw=self.count_text(canonical({**wire_body(self.model,body),'max_completion_tokens':output}))
        return math.ceil(raw*1.25)+1024


class Request(AgentRequest):
    prompt_version: Literal['final-triage-draft-v1','final-matched-rca-v1']


def limits():
    return ExecutionBudget(context_limit_tokens=400000,max_input_tokens=250000,
         triage_output_tokens=8192,rca_output_tokens=4096,triage_rca_reserve_tokens=24576,
         timeout_seconds=30,max_repair_attempts=0)


def body(stage,evidence,triage=None):
    data={'evidence':evidence.payload.model_dump(mode='json'),
          'evidence_limitations':evidence.limitations.model_dump(mode='json')}
    if stage=='rca':data['triage']=triage.model_dump(mode='json') if triage else None
    return PromptBody(messages=(Message(role='system',content=c3.TRIAGE if stage=='triage' else RCA_PROMPT),
        Message(role='user',content=canonical(data))),
        response_schema=(c3.TriageDraft if stage=='triage' else RCAResponse).model_json_schema())


def checked(stage,value,counter):
    n=counter.count_request(value);output=8192 if stage=='triage' else 4096
    if type(n) is not int or n<0 or n>250000 or n+output>400000:
        raise ValueError('Complete request cannot fit final input admission; no truncation')
    return Request(stage=stage,prompt_version='final-triage-draft-v1' if stage=='triage' else 'final-matched-rca-v1',
        body=value,max_output_tokens=output,timeout_seconds=60 if stage=='triage' else 30,
        repair=False,input_count=n,counter_identity=counter.identity,accounting_unit=counter.unit)


def direct_request(evidence,counter):
    return checked('rca',body('rca',evidence),counter)


def build(stage,evidence,budget,counter,*,triage=None,previous_output=None,errors=()):
    if budget!=limits() or previous_output is not None or errors:
        raise ValueError('Unplanned budget or repair')
    if stage=='rca':
        if triage is None:raise ValueError('Validated Triage required for C')
        triage=validate_response(triage.model_dump_json(),TriageResponse,evidence)
        if counter.count_text(canonical(triage.model_dump(mode='json')))>24576:
            raise ValueError('Triage handoff cannot fit reserved input; no truncation')
    return checked(stage,body(stage,evidence,triage),counter)


def preflight(evidence,budget,counter):
    q=build('triage',evidence,budget,counter)
    # Handoff reserve is in local wire tokens, before the estimator's25% cushion.
    total=counter.count_request(body('rca',evidence))+math.ceil(24576*1.25)
    if total>250000 or total+4096>400000:
        raise ValueError('Complete RCA plus handoff cannot fit; no truncation')
    return q


class Attempt(graph.GenerationAttempt):
    request: Request
    @model_validator(mode='after')
    def actual_schema_version(self):
        object.__setattr__(self,'schema_version','triage-citation-timeline-v2' if self.stage=='triage' else 'rca-response-v1')
        return self


class Result(graph.WorkflowResult):
    attempts: tuple[Attempt,...]


def execute_graph():
    # Same tested typed LangGraph routing, caps and journaling; no nested retries.
    original=graph.execute
    fn=FunctionType(original.__code__,{**original.__globals__,'preflight':preflight,
       'build_request':build,'validate_response':c3.validate,'TriageResponse':c3.TriageDraft,
       'GenerationAttempt':Attempt,'WorkflowResult':Result},original.__name__,original.__defaults__,original.__closure__)
    fn.__kwdefaults__=original.__kwdefaults__
    return fn


async def direct(evidence,counter,adapter):
    from uuid import uuid4
    from pydantic import ValidationError
    q=direct_request(evidence,counter);cid=str(uuid4());outcome=await adapter.generate(q,cid)
    attempt={'stage':'rca','number':1,'client_request_id':cid,'request':q.model_dump(mode='json'),
             'outcome':outcome.model_dump(mode='json'),'validated':False,'validation_errors':[]}
    response=None;reason=outcome.status
    if outcome.status=='completed':
        if ((outcome.usage.input_tokens is not None and outcome.usage.input_tokens>q.input_count)
                or (outcome.usage.output_tokens is not None and outcome.usage.output_tokens>4096)):
            adapter.hard_failure=True;reason='usage_exceeds_admission'
        else:
            try:response=validate_response(outcome.raw_output,RCAResponse,evidence)
            except ValidationError as exc:
                attempt['validation_errors']=[{'path':list(e['loc']),'reason':e['msg']} for e in exc.errors(include_input=False)]
                reason='invalid_response'
            except (ValueError,TypeError) as exc:attempt['validation_errors']=[str(exc)];reason='invalid_response'
            else:attempt['validated']=True;reason=None
    return {'status':'validated' if response else 'processing_failure','response':response,'reason':reason,'attempts':[attempt]}
