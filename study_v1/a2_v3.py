"""A2-v3: padded input admission below observed provider limit, concise RCA.

The original RCA schema, diagnostic records and citation validator are unchanged.
No online token-count endpoint, provider call or implicit retry is used here.
"""
import math
from typing import Literal
from uuid import uuid4
from pydantic import ValidationError
from evaluation_suite.runners import FullEvidence
from logquant.agents.contracts import RCAResponse
from logquant.agents.prompts import AgentRequest, Message, canonical
from logquant.agents.provider import ConservativeCounter, wire_body, MODEL
from logquant.agents.validation import validate_response
from . import a2_v2 as previous

PROVIDER_INPUT_LIMIT = 272000
INPUT_MARGIN = 22000
MAX_INPUT = PROVIDER_INPUT_LIMIT - INPUT_MARGIN
CONTEXT = 400000
OUTPUT_TOKENS = 4096
MAP = 'a2-v3-full-map'
REDUCE = 'a2-v3-cited-reduce'
CONCISE = '''
A2-v3 concise response: group repeated symptoms instead of enumerating records.
Use at most four observation groups and at most three genuinely supporting
citations per observation or hypothesis. Choose representative records; do not
list every repeated request. Keep the summary, explanations and each observation
brief (one or two sentences). Give at most three actionable mitigations and four
entries each for uncertainties and evidence limitations. Retain diagnostically
distinct evidence and uncertainty. A second hypothesis is optional, never required.
These instructions summarize the response; they do not remove any supplied log.
Complete all required JSON fields within the output allowance. Never fabricate
support or conceal contradictory evidence to meet this brevity target.
'''


class Counter(ConservativeCounter):
    """Pinned tokenizer; complete serialized payload, 25%+1024 framing cushion."""
    def __init__(self, model=MODEL):
        super().__init__(model)  # checks snapshot, local cache SHA and o200k mapping
        self.identity += ':a2-v3-complete-wire-max-output4096:input250000-margin22000'

    def measure(self, body):
        # Include schemas/instructions/all messages, including map summaries and
        # cited originals in reduction. Count output-setting JSON conservatively
        # too; reservation tokens themselves are not input text.
        payload = {**wire_body(self.model, body), 'max_completion_tokens':OUTPUT_TOKENS}
        raw = self.count_text(canonical(payload))
        padded = math.ceil(raw * 1.25) + 1024
        return {'wire_json_tokens':raw, 'padded_input_tokens':padded,
                'admission_headroom_tokens':MAX_INPUT-padded,
                'provider_input_headroom_tokens':PROVIDER_INPUT_LIMIT-padded,
                'output_reservation_tokens':OUTPUT_TOKENS,
                'context_headroom_tokens':CONTEXT-padded-OUTPUT_TOKENS}

    def count_request(self, body):
        return self.measure(body)['padded_input_tokens']


class Request(AgentRequest):
    prompt_version: Literal['a2-v3-full-map', 'a2-v3-cited-reduce']


def revised_body(body, evidence):
    strengthened = previous.strengthen(body, evidence)
    system = strengthened.messages[0].content.replace(
        'A2-v2 citation and abstention contract', 'A2-v3 citation and abstention contract') + CONCISE
    return strengthened.model_copy(update={'messages':(
        Message(role='system', content=system), *strengthened.messages[1:])})


def checked(body, counter, version):
    count = counter.count_request(body)
    if (type(count) is not int or count < 0 or count > MAX_INPUT
            or count + OUTPUT_TOKENS > CONTEXT):
        raise ValueError('A2-v3 complete input exceeds padded input/context admission; no truncation')
    return Request(stage='rca',prompt_version=version,body=body,input_count=count,
                   max_output_tokens=OUTPUT_TOKENS,timeout_seconds=30,repair=False,
                   counter_identity=counter.identity,accounting_unit=counter.unit)


def map_request(evidence, counter):
    return checked(revised_body(previous.predecessor.full_body(evidence),evidence),counter,MAP)


def chunks(evidence, counter):
    """Original greedy chronological-prefix partition, with revised admission."""
    records=evidence.payload.evidence
    if not records:
        raise ValueError('Complete nonempty original evidence required')
    result=[];start=0
    while start<len(records):
        lo,hi,best=start+1,len(records),None
        while lo<=hi:
            end=(lo+hi)//2
            part=FullEvidence(evidence.payload.model_copy(update={'evidence':records[start:end]}))
            try:map_request(part,counter)
            except ValueError:hi=end-1
            else:best=(end,part);lo=end+1
        if best is None:
            raise ValueError('Individual original record cannot fit; no truncation')
        start,part=best;result.append(part)
    if tuple(e for p in result for e in p.payload.evidence)!=records:
        raise ValueError('Incomplete or overlapping partition')
    return tuple(result)


def reduce_request(parts, responses, counter):
    # Existing helper validates each map against its exact original input and
    # retains every cited source record. Its legacy upper bound cannot replace
    # the stricter final check below, which includes the entire actual handoff.
    original,retained=previous.predecessor.reduce_request(parts,responses,counter)
    return checked(revised_body(original.body,retained),counter,REDUCE),retained


async def execute(evidence, counter, adapter):
    parts=chunks(evidence,counter);responses=[];attempts=[]
    async def one(request, source, stage):
        cid=str(uuid4());outcome=await adapter.generate(request,cid)
        attempt={'stage':'rca','a2_stage':stage,'number':1,'client_request_id':cid,
                 'request':request.model_dump(mode='json'),'outcome':outcome.model_dump(mode='json'),
                 'validated':False,'validation_errors':[]}
        attempts.append(attempt)
        if outcome.status!='completed':return None,outcome.status
        if ((outcome.usage.input_tokens is not None and outcome.usage.input_tokens>request.input_count)
                or (outcome.usage.output_tokens is not None and outcome.usage.output_tokens>OUTPUT_TOKENS)):
            attempt['validation_errors']=['Provider usage exceeds admission'];adapter.hard_failure=True
            return None,'usage_exceeds_admission'
        try:response=validate_response(outcome.raw_output,RCAResponse,source)
        except ValidationError as exc:
            attempt['validation_errors']=[{'path':list(e['loc']),'reason':e['msg']}
                                          for e in exc.errors(include_input=False)]
        except (ValueError,TypeError) as exc:attempt['validation_errors']=[str(exc)]
        else:attempt['validated']=True;return response,None
        return None,'invalid_response'
    response=None;reason=None
    for i,part in enumerate(parts):
        response,reason=await one(map_request(part,counter),part,f'map-{i+1}')
        if response is None:break
        responses.append(response)
    if len(responses)==len(parts) and len(parts)>1:
        try:request,retained=reduce_request(parts,responses,counter)
        except ValueError:response,reason=None,'complete_reduction_cannot_fit_or_invalid_handoff'
        else:response,reason=await one(request,retained,'reduce')
    return {'status':'validated' if response else 'processing_failure',
            'response':response,'reason':reason,'attempts':attempts}
