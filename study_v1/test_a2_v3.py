"""Synthetic-only A2-v3 contracts, real SDK/mock HTTP and orchestration checks."""
import asyncio
import json
from pathlib import Path

import httpx2
import pytest
from evaluation_suite.runners import full_evidence
from logquant.agents.contracts import RCAResponse
from logquant.agents.provider import MODEL, ConservativeCounter, OpenAIAdapter
from logquant.agents.transport_mock import HTTPEvent, MockHTTP
from logquant.agents.validation import validate_response
from study_v1 import a2_v3 as v3, a2_v3_execute as runner
from study_v1.budget import exclusive
from study_v1.budget_v2 import summary
from study_v1.provider_errors_v2 import SafeOpenAIAdapter
from study_v1.test_live_safety import sample
from study_v1.test_workflow_v3 import SizedCounter, abstain


def evidence(sample):
    data,*_=sample
    return full_evidence(data[0]['ingestion'],data[0]['run_id'])


def diagnosis(ev):
    cite=ev.payload.evidence[0].citation.model_dump(mode='json')
    return {**abstain(),'status':'diagnosis',
            'observations':[{'text':'Synthetic observed record','citations':[cite]}],
            'hypotheses':[{'rank':1,'category':'Application exception','probable_component':'application',
                           'explanation':'Synthetic hypothesis, not a research result','citations':[cite],
                           'mitigations':['Inspect the synthetic application']} ]}


def test_complete_wire_counter_counts_instructions_schema_framing_and_handoff(sample):
    import math
    from logquant.agents.prompts import canonical,Message
    from logquant.agents.provider import wire_body
    counter=v3.Counter(MODEL);body=v3.map_request(evidence(sample),counter).body
    measured=counter.measure(body)
    raw=counter.count_text(canonical({**wire_body(MODEL,body),'max_completion_tokens':4096}))
    assert measured['wire_json_tokens']==raw
    assert measured['padded_input_tokens']==math.ceil(raw*1.25)+1024
    assert measured['provider_input_headroom_tokens']>=22000
    for changed in [body.model_copy(update={'messages':(*body.messages,Message(role='user',content='synthetic summary '*100))}),
                    body.model_copy(update={'response_schema':{**body.response_schema,'description':'synthetic schema '*100}}),
                    body.model_copy(update={'messages':(Message(role='system',content=body.messages[0].content+' instructions '*100),*body.messages[1:])})]:
        assert counter.count_request(changed)>counter.count_request(body)
    assert counter.encoding.name=='o200k_base'
    with pytest.raises(ValueError):v3.Counter('unqualified-model')


@pytest.mark.parametrize('stage',[v3.MAP,v3.REDUCE])
@pytest.mark.parametrize('count',[250000,250001,272000,390000])
def test_input_boundary_applies_to_every_request_stage(sample,stage,count):
    class Counter:
        identity='synthetic';unit='mock_units'
        def count_request(self,body):return count
    body=v3.map_request(evidence(sample),v3.Counter(MODEL)).body
    if count==250000:
        q=v3.checked(body,Counter(),stage);assert q.input_count==250000
    else:
        with pytest.raises(ValueError,match='admission'):v3.checked(body,Counter(),stage)


def test_reducer_rejects_handoff_above_new_limit_even_below_old_limit(sample):
    ev=evidence(sample);parts=v3.chunks(ev,SizedCounter())
    responses=[RCAResponse.model_validate_json(json.dumps(abstain())) for _ in parts]
    class Counter:
        identity='synthetic';unit='mock_units'
        def count_request(self,body):return 250001
    with pytest.raises(ValueError,match='admission'):v3.reduce_request(parts,responses,Counter())


def test_representative_citation_instructions_preserve_original_schema(sample):
    q=v3.map_request(evidence(sample),v3.Counter(MODEL))
    text=q.body.messages[0].content
    assert 'at most four observation groups' in text and 'at most three genuinely supporting' in text
    assert q.max_output_tokens==4096 and q.timeout_seconds==30
    assert q.body.response_schema==RCAResponse.model_json_schema()


def test_prompt_actual_example_original_wire_and_evidence_unchanged(sample):
    ev=evidence(sample); before=ev.payload.model_dump_json()
    q=v3.map_request(ev,v3.Counter(MODEL))
    first=ev.payload.evidence[0].citation
    assert json.dumps(first.model_dump(mode='json'),sort_keys=True,separators=(',',':')) in q.body.messages[0].content
    assert 'hypotheses MUST be []' in q.body.messages[0].content
    assert 'bare number' in q.body.messages[0].content
    assert q.body.response_schema==RCAResponse.model_json_schema()
    for e in ev.payload.evidence:
        assert f'RECORD {e.citation.line_id} UTF8_BYTES {len(e.record.raw_text.encode())}\n'+e.record.raw_text+'\nEND_RECORD\n' in q.body.messages[1].content
    assert ev.payload.model_dump_json()==before


@pytest.mark.parametrize('kind',['diagnosis','no_incident','insufficient_evidence'])
def test_valid_statuses(sample,kind):
    ev=evidence(sample); raw=diagnosis(ev) if kind=='diagnosis' else {**abstain(),'status':kind}
    if kind=='no_incident':raw['observations']=diagnosis(ev)['observations']
    assert validate_response(json.dumps(raw),RCAResponse,ev).status==kind


@pytest.mark.parametrize('kind',['bare','invented','other_run'])
def test_invalid_citations_rejected(sample,kind):
    ev=evidence(sample); raw=diagnosis(ev)
    citation=raw['hypotheses'][0]['citations'][0]
    if kind=='bare':citation['line_id']='451'
    elif kind=='invented':citation['line_id']='application.jsonl:999999'
    else:citation['run_id']='other-run'
    with pytest.raises(ValueError):validate_response(json.dumps(raw),RCAResponse,ev)


@pytest.mark.parametrize('kind',['no_incident','insufficient_evidence'])
def test_non_diagnosis_with_hypotheses_remains_invalid(sample,kind):
    raw=diagnosis(evidence(sample));raw['status']=kind
    with pytest.raises(ValueError):validate_response(json.dumps(raw),RCAResponse,evidence(sample))


def test_deterministic_chunks_preserve_duplicates_and_exact_coverage(sample):
    ev=evidence(sample);counter=SizedCounter()
    parts=v3.chunks(ev,counter)
    assert len(parts)>1 and parts==v3.chunks(ev,counter)
    records=tuple(e for p in parts for e in p.payload.evidence)
    assert records==ev.payload.evidence
    assert len({e.citation.line_id for e in records})==len(records)
    # Repeated diagnostic content remains, even with distinct physical identities.
    from dataclasses import replace
    from logquant.evidence.contracts import Citation
    first=records[0]
    second=first.model_copy(update={'citation':Citation(run_id=first.citation.run_id,line_id='application.jsonl:999'),
                                  'record':first.record.model_copy(update={'line_id':'application.jsonl:999','line_number':999})})
    duplicate=replace(ev,payload=ev.payload.model_copy(update={'evidence':(first,second)}))
    assert tuple(e for p in v3.chunks(duplicate,counter) for e in p.payload.evidence)==(first,second)


@pytest.mark.parametrize('value',[250001,272000,390000,-1,True])
def test_oversized_and_invalid_admission(sample,value):
    class Counter:
        identity='synthetic';unit='mock_units'
        def count_request(self,body):return value
    with pytest.raises(ValueError):v3.map_request(evidence(sample),Counter())


def test_reducer_preserves_cited_original_records_and_rejects_omitted(sample):
    ev=evidence(sample);counter=SizedCounter();parts=v3.chunks(ev,counter)
    responses=[]
    for p in parts:
        raw=abstain();raw['observations']=[{'text':'Synthetic observation','citations':[p.payload.evidence[0].citation.model_dump(mode='json')]}]
        responses.append(validate_response(json.dumps(raw),RCAResponse,p))
    q,retained=v3.reduce_request(parts,responses,counter)
    assert tuple(e for e in ev.payload.evidence if e in retained.payload.evidence)==retained.payload.evidence
    assert len(retained.payload.evidence)==len(parts)
    assert json.loads(q.body.messages[2].content)['untrusted_chunk_responses']==[r.model_dump(mode='json') for r in responses]
    assert 'hypotheses MUST be []' in q.body.messages[0].content
    omitted=next(e for e in ev.payload.evidence if e not in retained.payload.evidence)
    raw=abstain();raw['observations']=[{'text':'Unsupported','citations':[omitted.citation.model_dump(mode='json')]}]
    with pytest.raises(ValueError,match='retained'):validate_response(json.dumps(raw),RCAResponse,retained)
    with pytest.raises(ValueError):v3.reduce_request(parts,responses[:-1],counter)


def mock_execute(ev,counter,events,tmp_path):
    handler=MockHTTP({'rca':events})
    async def go():
        sdk=SafeOpenAIAdapter(model=MODEL,api_key='mock-only',diagnostic_directory=tmp_path/'errors',transport=httpx2.MockTransport(handler))
        try:return await v3.execute(ev,counter,sdk)
        finally:await sdk.close()
    return asyncio.run(go()),handler


def test_complete_maps_and_reducer_and_empty_citation_handoff(sample,tmp_path):
    ev=evidence(sample);counter=SizedCounter();parts=v3.chunks(ev,counter)
    result,h=mock_execute(ev,counter,tuple(HTTPEvent(output=json.dumps(abstain())) for _ in range(len(parts)+1)),tmp_path)
    assert result['status']=='validated' and len(h.calls)==len(parts)+1
    assert result['attempts'][-1]['a2_stage']=='reduce'
    assert 'No original records were retained' in h.calls[-1]['body']['messages'][0]['content']
    assert all(c['body']['max_completion_tokens']==4096 for c in h.calls)
    assert all(a['request']['timeout_seconds']==30 for a in result['attempts'])


@pytest.mark.parametrize('failure',['invalid','truncated','timeout','refusal'])
def test_failed_map_stops_without_repair_or_reducer(sample,tmp_path,failure):
    event=HTTPEvent(output='{}') if failure=='invalid' else HTTPEvent(status=failure,output='{}')
    result,h=mock_execute(evidence(sample),SizedCounter(),(event,),tmp_path)
    assert result['status']=='processing_failure' and len(h.calls)==1
    assert result['response'] is None


def test_reduction_overflow_is_explicit_without_truncation(sample,tmp_path,monkeypatch):
    ev=evidence(sample);parts=v3.chunks(ev,SizedCounter())
    def overflow(*args):raise ValueError('Synthetic full handoff does not fit')
    monkeypatch.setattr(v3,'reduce_request',overflow)
    result,h=mock_execute(ev,SizedCounter(),tuple(HTTPEvent(output=json.dumps(abstain())) for _ in parts),tmp_path)
    assert len(h.calls)==len(parts) and result['reason']=='complete_reduction_cannot_fit_or_invalid_handoff'


def test_real_safe_adapter_ledger_unknown_http400_and_terminal_flag(sample,tmp_path):
    ev=evidence(sample);counter=v3.Counter(MODEL);request=v3.map_request(ev,counter);calls=[]
    async def handle(req):
        calls.append(req)
        return httpx2.Response(400,json={'error':{'type':'invalid_request_error','code':'synthetic_code','message':'Synthetic cause only'}},headers={'x-request-id':'req_mock'})
    row={'run_id':ev.payload.run_id,'maps':1,'maximum_calls':1,'slot':'s007','map_request_sha256':[runner.digest(request.model_dump(mode='json'))]}
    plan={'cases':[row],'admission':{'maximum_calls':1}}
    output=tmp_path/'out';output.mkdir();ledger=tmp_path/'ledger'
    async def go():
        sdk=SafeOpenAIAdapter(model=MODEL,api_key='mock-only',diagnostic_directory=output/'errors',transport=httpx2.MockTransport(handle))
        a=runner.Adapter(sdk,ledger,output,plan,counter);a.bind(row)
        try:
            result=await v3.execute(ev,counter,a)
            assert a.hard_failure
            with pytest.raises(ValueError):a.bind(row)
            with pytest.raises(ValueError):await a.generate(request,'over-cap')
            return result
        finally:await sdk.close()
    result=asyncio.run(go());assert len(calls)==1 and result['status']=='processing_failure'
    assert summary(ledger)['accounted_usd']=='0.318432' and summary(ledger)['unknown_or_pending_calls']==1
    cid=result['attempts'][0]['client_request_id']
    side=json.loads((output/'errors'/f'provider-error-{cid}.json').read_bytes())
    assert side['error_code']=='synthetic_code' and side['message']=='Synthetic cause only'
    assert result['attempts'][0]['outcome']['latency_seconds']>0
    assert len(list(ledger.glob('request-*.json')))==1


def test_historical_adapter_fallback_rejected(tmp_path):
    sdk=OpenAIAdapter(model=MODEL,api_key='mock-only',transport=httpx2.MockTransport(lambda r:httpx2.Response(500)))
    try:
        with pytest.raises(ValueError,match='fallback'):runner.Adapter(sdk,tmp_path,tmp_path,{},None)
    finally:asyncio.run(sdk.close())


def test_consumed_claim_and_unapproved_live_never_construct_provider(tmp_path,monkeypatch):
    monkeypatch.setattr(runner,'OUTPUT',tmp_path/'output');monkeypatch.setattr(runner,'LEDGER',tmp_path/'ledger')
    runner.LEDGER.mkdir();exclusive(runner.LEDGER/runner.CLAIM,{'consumed':True})
    with pytest.raises(FileExistsError):runner.preflight()
    with pytest.raises(ValueError,match='authorization'):asyncio.run(runner.run())
    assert not runner.OUTPUT.exists()


def test_overwrite_refusal_and_prediction_persistence_before_label_join(sample,tmp_path,monkeypatch):
    d=sample[0][0];d={**d,'category':None}
    response=RCAResponse.model_validate_json(json.dumps(abstain()))
    value={'status':'validated','response':response,'reason':None,'attempts':[]}
    saved=runner.save_prediction(tmp_path,d,value,0.1)
    with pytest.raises(FileExistsError):runner.save_prediction(tmp_path,d,value,0.1)
    (tmp_path/d['run_id']/'prediction.json').unlink()
    with pytest.raises(ValueError,match='before label'):runner.evaluate(tmp_path,[d],[saved])
    assert not (tmp_path/'labels-evaluation-only.json').exists()


@pytest.mark.parametrize('terminal',[False,True])
def test_full_mocked_runner_preserves_failures_stops_terminal_and_joins_after_predictions(sample,tmp_path,monkeypatch,terminal):
    base=sample[0][0];counter=v3.Counter(MODEL)
    data=[{**base,'run_id':f'synthetic-{i:03d}','slot':f's{i:03d}',
           'category':'Application exception' if i<17 else None} for i in range(7,20)]
    rows=[]
    for d in data:
        request=v3.map_request(full_evidence(d['ingestion'],d['run_id']),counter)
        rows.append({'run_id':d['run_id'],'slot':d['slot'],'maps':1,'maximum_calls':1,
                     'map_request_sha256':[runner.digest(request.model_dump(mode='json'))]})
    plan={'cases':rows,'admission':{'maximum_calls':13},'source_sha256':{'synthetic':'unchanged'},'predecessor_sha256':{}}
    out=tmp_path/'output';ledger=tmp_path/'ledger';ledger.mkdir();prep=tmp_path/'prep';prep.mkdir()
    exclusive(prep/'plan.json',plan)
    monkeypatch.setattr(runner,'ROOT',tmp_path);monkeypatch.setattr(runner,'OUTPUT',out)
    monkeypatch.setattr(runner,'LEDGER',ledger);monkeypatch.setattr(runner,'PREP',prep)
    monkeypatch.setattr(runner,'sources',lambda:plan['source_sha256'])
    monkeypatch.setattr(runner,'preflight',lambda:(plan,data,counter,{}))
    from evaluation_suite.contracts import Outcome
    prior=[Outcome(run_id=d['run_id'],variant=v,status='processing_failure',reason='Synthetic fixture')
           for d in data for v in ('evidence-only','triage-rca')]
    monkeypatch.setattr(runner,'development_outcomes',lambda:(prior,{}))
    mapping=tmp_path/'results/research-study-prepared-v1';mapping.mkdir(parents=True)
    exclusive(mapping/'component-label-policy.json',{'mapping':{'Application exception':'application'}})
    calls=[]
    handler=MockHTTP({'rca':tuple(HTTPEvent(output='{}' if i==0 else json.dumps(abstain())) for i in range(13))})
    async def http(req):
        assert not (out/'labels-evaluation-only.json').exists()
        if calls:assert (out/data[len(calls)-1]['run_id']/'prediction.json').is_file()
        calls.append(req.extensions.get('timeout'))
        if terminal:return httpx2.Response(400,json={'error':{'message':'Synthetic terminal','type':'invalid_request_error','code':'mock'}},headers={'x-request-id':'req_mock'})
        return await handler(req)
    original=SafeOpenAIAdapter.__init__
    def mocked_init(self,**kwargs):
        original(self,**{**kwargs,'transport':httpx2.MockTransport(http)})
    monkeypatch.setattr(SafeOpenAIAdapter,'__init__',mocked_init)
    result=asyncio.run(runner.run(authorize_live=True,accept_estimation_risk=True))
    assert result['calls']==(1 if terminal else 13)
    assert result['status']==('stopped' if terminal else 'completed')
    assert result['validated']==(0 if terminal else 12)
    assert all(c['read']==30 for c in calls)
    coverage=json.loads((out/'coverage-evaluation-only.json').read_bytes())
    assert coverage['faulty_denominator']==10 and coverage['healthy_denominator']==3
    assert len(coverage['pending'])==(12 if terminal else 0)
    assert (out/'metrics-A2-v3.json').exists() is (not terminal)
    assert json.loads((out/'synthetic-007/prediction.json').read_bytes())['status']=='processing_failure'
    assert (ledger/runner.CLAIM).is_file()


def test_fresh_preflight_rejects_mismatch_without_writing(sample,tmp_path,monkeypatch):
    monkeypatch.setattr(runner,'OUTPUT',tmp_path/'out');monkeypatch.setattr(runner,'LEDGER',tmp_path/'ledger')
    prep=tmp_path/'prep';prep.mkdir();monkeypatch.setattr(runner,'PREP',prep)
    exclusive(prep/'plan.json',{'status':'old-profile'})
    monkeypatch.setattr(runner,'build_plan',lambda:({'status':'changed-profile'},[],None))
    with pytest.raises(ValueError,match='mismatch'):runner.preflight()
    assert not runner.OUTPUT.exists() and not runner.LEDGER.exists()


def test_preflight_rejects_changed_maximum_reservation(tmp_path,monkeypatch):
    monkeypatch.setattr(runner,'OUTPUT',tmp_path/'out');monkeypatch.setattr(runner,'LEDGER',tmp_path/'ledger')
    prep=tmp_path/'prep';prep.mkdir();monkeypatch.setattr(runner,'PREP',prep)
    keys=('status','profile','model','settings','runtime_versions','source_sha256','predecessor_sha256','cases',
          'maximum_maps','maximum_reducers','reduction_admission','input_limit_evidence','output')
    actual={k:None for k in keys}
    actual.update(ledger_baseline_sha256={},admission={'maximum_calls':3,'gross_reservation_usd':'0.955296'})
    prepared={**actual,'admission':{**actual['admission'],'maximum_calls':4}}
    exclusive(prep/'plan.json',prepared)
    monkeypatch.setattr(runner,'build_plan',lambda:(actual,[],None))
    with pytest.raises(ValueError,match='limit changed'):runner.preflight()
    assert not runner.OUTPUT.exists() and not runner.LEDGER.exists()


def test_missing_credential_stops_before_claim_or_adapter(tmp_path,monkeypatch):
    monkeypatch.delenv('OPENAI_API_KEY',raising=False)
    monkeypatch.setattr(runner,'preflight',lambda:({},[],None,{}))
    monkeypatch.setattr(runner,'LEDGER',tmp_path/'ledger')
    with pytest.raises(ValueError,match='missing'):asyncio.run(runner.run(authorize_live=True,accept_estimation_risk=True))
    assert not runner.LEDGER.exists()
