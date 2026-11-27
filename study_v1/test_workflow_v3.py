"""Synthetic/mock tests only; no paid calls or held-out discovery."""
import asyncio,json
from dataclasses import replace
from types import SimpleNamespace
import pytest,httpx2
from study_v1 import workflow_v3 as v3
from study_v1.test_live_safety import sample
from study_v1.development import evidence_for
from evaluation_suite.runners import full_evidence,FullEvidence
from logquant.agents.provider import MODEL,OpenAIAdapter,ConservativeCounter
from logquant.agents.transport_mock import MockHTTP,HTTPEvent
from logquant.agents.contracts import RCAResponse
from logquant.agents.validation import validate_response


class VersionedMockHTTP:
    """Recognize the NEW schema title; keep actual wire body for assertions."""
    def __init__(self,events):self.events=events;self.calls=[]
    async def __call__(self,request):
        body=json.loads(request.content);title=body['response_format']['json_schema']['schema']['title']
        stage='triage' if title=='TriageDraft' else 'rca'
        index=sum(c['stage']==stage for c in self.calls);self.calls.append({'stage':stage,'body':body,'timeout':request.extensions.get('timeout')})
        event=self.events[stage][index]
        if event.status=='timeout':raise httpx2.ReadTimeout('Synthetic timeout',request=request)
        return httpx2.Response(200,json={'id':f'mock-{len(self.calls)}','object':'chat.completion','created':0,'model':MODEL,
            'choices':[{'index':0,'finish_reason':'length' if event.status=='truncated' else 'stop',
                'message':{'role':'assistant','content':event.output}}]})


def draft(evidence):
    e=evidence.payload.evidence[0]
    return {'schema_version':2,'symptoms':[],'affected_services':[],'timeline':[{'description':'Synthetic event','citation':e.citation.model_dump(mode='json')}],
        'uncertainties':['Mock only'],'evidence_limitations':['Bounded']}


def abstain():return {'schema_version':1,'status':'insufficient_evidence','summary':'Synthetic only','observations':[],'hypotheses':[],'uncertainties':['Mock'],'evidence_limitations':['Synthetic']}


def test_reference_timestamp_is_exact_not_tolerant(sample):
    data,selection,*_=sample;ev=evidence_for(data[0],selection,'triage-rca');raw=draft(ev)
    result=v3.validate(json.dumps(raw),v3.TriageDraft,ev)
    assert result.timeline[0].timestamp==ev.payload.evidence[0].record.timestamp
    raw['timeline'][0]['timestamp']='2026-01-01T00:00:00Z'
    with pytest.raises(ValueError):v3.validate(json.dumps(raw),v3.TriageDraft,ev)
    raw=draft(ev);raw['timeline'][0]['citation']['line_id']='application.jsonl:999999'
    with pytest.raises(ValueError,match='retained'):v3.validate(json.dumps(raw),v3.TriageDraft,ev)


@pytest.mark.parametrize('stage_failure',[None,'triage','rca','timeout'])
def test_same_graph_no_repairs_original_validation_and_new_caps(sample,stage_failure):
    data,selection,*_=sample;ev=evidence_for(data[0],selection,'triage-rca')
    h=VersionedMockHTTP({'triage':(HTTPEvent(status='timeout' if stage_failure=='timeout' else 'completed',output='{}' if stage_failure=='triage' else json.dumps(draft(ev))),),
        'rca':(HTTPEvent(status='truncated' if stage_failure=='rca' else 'completed',output=json.dumps(abstain())),)})
    async def go():
        a=OpenAIAdapter(model=MODEL,api_key='mock',transport=httpx2.MockTransport(h))
        try:return await v3.graph_execution()(ev,v3.limits(),ConservativeCounter(MODEL),a,mode='live')
        finally:await a.close()
    result=asyncio.run(go())
    assert v3.Result.model_validate_json(result.model_dump_json())==result
    assert result.status==('validated' if stage_failure is None else 'processing_failure')
    assert len(h.calls)==(1 if stage_failure in ('triage','timeout') else 2)
    assert result.attempts[0].request.timeout_seconds==60 and result.attempts[0].request.max_output_tokens==8192
    assert result.attempts[0].schema_version=='triage-citation-timeline-v2'
    assert h.calls[0]['timeout']['read']==60
    if stage_failure not in ('triage','timeout'):
        assert h.calls[1]['timeout']['read']==30
        assert result.attempts[1].request.timeout_seconds==30 and result.attempts[1].request.max_output_tokens==4096
        inputs=[json.loads(c['body']['messages'][1]['content']) for c in h.calls]
        assert inputs[0]['evidence']==inputs[1]['evidence']==ev.payload.model_dump(mode='json')
        assert inputs[1]['triage']['timeline'][0]['timestamp']==result.triage.timeline[0].timestamp.isoformat().replace('+00:00','Z')


class SizedCounter:
    identity='synthetic-characters';unit='mock_units'
    def count_request(self,body):return len(body.messages[1].content)*100
    def count_text(self,text):return len(text)*100


def test_full_wire_preserves_raw_and_ids_and_chunk_coverage(sample):
    data,*_=sample;original=full_evidence(data[0]['ingestion'],'synthetic-full');before=original.payload.model_dump_json()
    counter=SizedCounter();chunks=v3.full_chunks(original,counter)
    assert len(chunks)>1
    assert tuple(e for c in chunks for e in c.payload.evidence)==original.payload.evidence
    for c in chunks:
        request=v3.full_request(c,counter)
        assert request.input_count<=390000
        for e in c.payload.evidence:
            marker=f'RECORD {e.citation.line_id} UTF8_BYTES {len(e.record.raw_text.encode())}\n'
            assert marker+e.record.raw_text+'\nEND_RECORD\n' in request.body.messages[1].content
    assert original.payload.model_dump_json()==before


def test_full_map_reduce_mock_path_and_failed_chunk_stops(sample):
    data,*_=sample;ev=full_evidence(data[0]['ingestion'],'synthetic-full');counter=SizedCounter();chunks=v3.full_chunks(ev,counter)
    h=MockHTTP({'rca':tuple(HTTPEvent(output=json.dumps(abstain())) for _ in range(len(chunks)+1))})
    async def go():
        a=OpenAIAdapter(model=MODEL,api_key='mock',transport=httpx2.MockTransport(h))
        try:return await v3.execute_full(ev,counter,a)
        finally:await a.close()
    result=asyncio.run(go());assert result['status']=='validated' and len(h.calls)==len(chunks)+1
    assert all(c['body']['max_completion_tokens']==4096 for c in h.calls)


def test_original_bad_timestamp_still_rejected(sample):
    data,selection,*_=sample;ev=evidence_for(data[0],selection,'triage-rca')
    canonical=v3.validate(json.dumps(draft(ev)),v3.TriageDraft,ev).model_dump(mode='json')
    canonical['timeline'][0]['timestamp']='2026-01-01T00:00:00Z'
    from logquant.agents.contracts import TriageResponse
    with pytest.raises(ValueError,match='timestamp'):validate_response(json.dumps(canonical),TriageResponse,ev)


def test_service_and_chronology_checks_remain_strict(sample):
    data,selection,*_=sample;ev=evidence_for(data[0],selection,'triage-rca');raw=draft(ev)
    raw['affected_services']=[{'service':'postgresql','description':'Wrong service','citations':[ev.payload.evidence[0].citation.model_dump(mode='json')]}]
    with pytest.raises(ValueError,match='service'):v3.validate(json.dumps(raw),v3.TriageDraft,ev)
    raw=draft(ev);last=ev.payload.evidence[-1]
    raw['timeline']=[{'description':'Later','citation':last.citation.model_dump(mode='json')},raw['timeline'][0]]
    with pytest.raises(ValueError,match='chronological'):v3.validate(json.dumps(raw),v3.TriageDraft,ev)


def test_reducer_rejects_omitted_ids_and_missing_maps(sample):
    data,*_=sample;ev=full_evidence(data[0]['ingestion'],'synthetic-full');counter=SizedCounter();chunks=v3.full_chunks(ev,counter)
    response=RCAResponse.model_validate_json(json.dumps(abstain()))
    with pytest.raises(ValueError):v3.reduce_request(chunks,[response],counter)
    req,retained=v3.reduce_request(chunks,[response]*len(chunks),counter)
    # No map cited original records; reducer cannot invent a citation from an unseen record.
    bad=abstain();bad['observations']=[{'text':'Unsupported','citations':[ev.payload.evidence[0].citation.model_dump(mode='json')]}]
    with pytest.raises(ValueError,match='retained'):validate_response(json.dumps(bad),RCAResponse,retained)


def test_failed_chunk_is_not_skipped_or_reduced(sample):
    data,*_=sample;ev=full_evidence(data[0]['ingestion'],'synthetic-full')
    h=MockHTTP({'rca':(HTTPEvent(output='{}'),)})
    async def go():
        a=OpenAIAdapter(model=MODEL,api_key='mock',transport=httpx2.MockTransport(h))
        try:return await v3.execute_full(ev,SizedCounter(),a)
        finally:await a.close()
    result=asyncio.run(go())
    assert result['status']=='processing_failure' and len(h.calls)==1 and not result['attempts'][0]['validated']


def test_budget_counts_legacy_and_unknown_usage(tmp_path):
    from decimal import Decimal
    from study_v1.budget import exclusive
    result=v3.development_admission(tmp_path)
    assert result['calls']==39 and Decimal(result['gross_reservation_usd'])==Decimal('12.603168')
    exclusive(tmp_path/'reservation-pending.json',{'client_request_id':'pending','reserved_usd':'40'})
    with pytest.raises(ValueError,match='unknown'):v3.development_admission(tmp_path)
