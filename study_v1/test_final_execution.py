"""No production observation loaders or Docker commands in these tests."""
import asyncio,json,sys
from pathlib import Path
from types import ModuleType,SimpleNamespace
import pytest,httpx2
from study_v1 import final_execute as runner,final_study as policy,final_workflows as wf
from study_v1.provider_errors_v2 import SafeOpenAIAdapter
from study_v1.test_live_safety import sample
from study_v1.development import evidence_for
from study_v1.test_workflow_v3 import VersionedMockHTTP,draft,abstain
from logquant.agents.provider import MODEL
from logquant.agents.transport_mock import HTTPEvent
from evaluation_suite.runners import full_evidence


def test_unsealed_gate_prevents_any_test_access_or_collection(tmp_path,monkeypatch):
    monkeypatch.setattr(policy,'check_proposal',lambda **kw:({},{}));monkeypatch.setattr(policy,'FREEZE',tmp_path/'absent.json')
    monkeypatch.setattr(runner,'require_final',policy.require_final)
    with pytest.raises(FileNotFoundError):runner.phase_gate('test')
    with pytest.raises(FileNotFoundError):runner.load_selected({},tmp_path)
    with pytest.raises(FileNotFoundError):runner.collect(tmp_path,{})
    assert list(tmp_path.iterdir())==[]


def test_live_flag_and_consumed_claim_reject_without_provider(tmp_path,monkeypatch):
    with pytest.raises(ValueError):asyncio.run(runner.run('test'))
    monkeypatch.setattr(runner,'check_proposal',lambda:({},{}));monkeypatch.setattr(runner,'DEV',tmp_path/'dev')
    monkeypatch.setattr(runner,'LEDGER',tmp_path/'ledger');runner.LEDGER.mkdir()
    (runner.LEDGER/(runner.PROTOCOL+'-development-claim.json')).write_text('{}')
    with pytest.raises(FileExistsError):runner.phase_gate('development')


def test_complete_log_capacity_failure_is_zero_calls_and_not_excluded(sample,tmp_path,monkeypatch):
    data,selection,*_=sample;d={**data[0],'scorable':True}
    from study_v1 import a2_v3
    monkeypatch.setattr(a2_v3,'chunks',lambda *args:(None,)*4)
    bound=SimpleNamespace(generate=lambda *a:pytest.fail('No partial A calls permitted'))
    outcome,raw=asyncio.run(runner.run_case(d,selection,'full-log',bound))
    assert outcome.status=='processing_failure' and 'three_complete_chunks' in outcome.reason
    assert outcome.attempts==() and raw is None


def test_matched_B_C_bound_real_mock_path_and_no_retries(sample,tmp_path):
    data,selection,*_=sample;d={**data[0],'scorable':True};ev=evidence_for(d,selection,'triage-rca')
    h=VersionedMockHTTP({'triage':(HTTPEvent(output=json.dumps(draft(ev))),),
                       'rca':(HTTPEvent(output=json.dumps(abstain())),HTTPEvent(output=json.dumps(abstain())))})
    out=tmp_path/'out';out.mkdir();ledger=tmp_path/'ledger'
    async def go():
        sdk=SafeOpenAIAdapter(model=MODEL,api_key='mock',diagnostic_directory=out/'errors',transport=httpx2.MockTransport(h))
        b=runner.Bound(sdk,ledger,out,3)
        try:
            left,_=await runner.run_case(d,selection,'evidence-only',b)
            right,raw=await runner.run_case(d,selection,'triage-rca',b)
            assert b.calls==3 and not b.hard_failure
            with pytest.raises(ValueError):b.bind(d['run_id'],'evidence-only',wf.Counter())
            return left,right,raw
        finally:await sdk.close()
    left,right,raw=asyncio.run(go())
    assert left.status==right.status=='validated' and left.evidence_sha256==right.evidence_sha256
    assert len(h.calls)==3 and raw['route_trace'][-1]=='completion'


def test_null_scores_not_healthy_and_predictions_before_labels(sample,tmp_path):
    d={**sample[0][0],'scorable':False}
    selection=sample[1].model_copy(update={'report':sample[1].report.model_copy(update={'bundles':()}),'payloads':()})
    o,_=asyncio.run(runner.run_case(d,selection,'evidence-only',None));assert o.status=='unscorable'
    with pytest.raises(ValueError,match='precede labels'):runner.evaluate(tmp_path,[d],[o])
    assert not (tmp_path/'labels-evaluation-only.json').exists()


def test_collector_stops_on_first_independent_invalid_without_replacement(tmp_path,monkeypatch):
    from scripts import final_study_collector as collector
    monkeypatch.chdir(tmp_path)
    (tmp_path/'research-runs').mkdir()
    package=ModuleType('fixture');package.__path__=[];monkeypatch.setitem(sys.modules,'fixture',package)
    def save(path,obj):path=Path(path);path.parent.mkdir(parents=True,exist_ok=True);path.write_text(json.dumps(obj))
    calls=[]
    async def experiment(config,root):
        calls.append(config);d=root/('a'*32);d.mkdir();return d,{'run_id':d.name,'valid':True,'invalidity_reasons':[]}
    for name,value in [('core',SimpleNamespace(Config=lambda **kw:kw,save=save)),
                       ('runner',SimpleNamespace(experiment=experiment)),
                       ('collectors',SimpleNamespace(verify_nonoverlap=lambda ranges:None)),
                       ('plans',SimpleNamespace(validate_plan=lambda parent:None))]:
        monkeypatch.setitem(sys.modules,'fixture.'+name,value)
    row={'slot_id':'s020','split':'test','config':{'category':'Database lock contention'}}
    selection={'selected_slots':[row],'deferred_slots':[]};selection_path=tmp_path/'final-selection.json';save(selection_path,selection)
    save(tmp_path/'environment.lock.json',{})
    permit={'status':'AUTHORIZED_FINAL_TEST','selection_sha256':collector.hashlib.sha256(selection_path.read_bytes()).hexdigest()}
    def read(path):
        name=str(path)
        if name=='plans/research.json':return {}
        if name=='final-selection.json':return selection
        if name=='final-execution-permit.json':return permit
        if name.endswith('/manifest.json'):return {'attempts':[]}
        return json.loads(Path(path).read_bytes())
    monkeypatch.setattr(collector,'read',read);monkeypatch.setattr(collector,'validate_selection',lambda *a:[row])
    def fail(*args):raise ValueError('synthetic export mismatch')
    monkeypatch.setattr(collector,'audit_run',fail)
    with pytest.raises(ValueError,match='synthetic'):asyncio.run(collector.collect())
    m=json.loads((tmp_path/collector.COLLECTION/'manifest.json').read_bytes())
    assert len(calls)==1 and m['status']=='stopped' and m['attempts'][0]['status']=='invalid'
    assert m['pending_slot_ids']==['s020'] and m['accepted_run_ids']=={}


@pytest.mark.parametrize('phase',['development','test'])
def test_complete_synthetic_phase_zero_A_reuse_calls_and_paired_output(sample,tmp_path,monkeypatch,phase):
    from evaluation_suite.contracts import Outcome
    from logquant.agents.contracts import RCAResponse
    from logquant.evidence.contracts import EvidenceResult
    from study_v1.live_checks import SMOKE_RUN
    base=sample[0][0];data=[];selections={}
    for i in range(13):
        rid=f'synthetic-{i:03d}'
        d={**base,'run_id':rid,'slot':f's{i+7:03d}','category':'Application exception' if i<10 else None,'scorable':True}
        data.append(d)
        sel=EvidenceResult.model_validate_json(sample[1].model_dump_json().replace(SMOKE_RUN,rid))
        from logquant.evidence.selection import payload_bytes
        import hashlib
        payload=payload_bytes(sel.payloads[0])
        audit=sel.report.bundles[0].model_copy(update={'payload_sha256':hashlib.sha256(payload).hexdigest(),'payload_bytes':len(payload)})
        sel=sel.model_copy(update={'report':sel.report.model_copy(update={'bundles':(audit,)})})
        if i>=10:sel=sel.model_copy(update={'report':sel.report.model_copy(update={'bundles':()}),'payloads':()})
        selections[rid]=sel
    root=tmp_path/'repo';root.mkdir();out=root/'out';ledger=root/'ledger';ledger.mkdir();prep=root/'prep';prep.mkdir()
    (prep/'proposal.json').write_text('{}');(prep/'selection.json').write_text('{}')
    for d in data:
        score=root/'results/research-development-study-v1/severity-fraction-v1/scores'/d['run_id']/'scores.json'
        score.parent.mkdir(parents=True);score.write_text(json.dumps({'scores':[{'anomaly_score':.1,'coverage_unknown':False}]}))
        old=root/'results/research-a2-v3-development-v1'/d['run_id']/'prediction.json';old.parent.mkdir(parents=True)
        o=Outcome(run_id=d['run_id'],variant='full-log',status='validated',response=RCAResponse.model_validate_json(json.dumps(abstain())),usage_is_mocked=False)
        old.write_text(o.model_dump_json())
    mapping=root/'results/research-study-prepared-v1';mapping.mkdir(parents=True);(mapping/'component-label-policy.json').write_text(json.dumps({'mapping':{'Application exception':'application'}}))
    p={'source_sha256':{'mock':'unchanged'},'budget':{'qualification_calls':30,'test_maximum_calls':91},
       'selection':{'selected_slots':[{'slot_id':d['slot']} for d in data]}}
    monkeypatch.setattr(runner,'ROOT',root);monkeypatch.setattr(runner,'OUT',root/'results/research-development-study-v1')
    monkeypatch.setattr(runner,'LEDGER',ledger);monkeypatch.setattr(runner,'PREP',prep);monkeypatch.setattr(runner,'SELECTION',prep/'selection.json')
    (root/'freeze.json').write_text('{}');monkeypatch.setattr(runner,'FREEZE',root/'freeze.json')
    monkeypatch.setattr(runner,'phase_gate',lambda selected:(p,{},out,ledger/(runner.PROTOCOL+'-'+phase+'-claim.json')))
    monkeypatch.setattr(runner,'load_data',lambda:data);monkeypatch.setattr(runner,'saved_inputs',lambda data:(None,selections,{}))
    monkeypatch.setattr(runner,'sources',lambda:p['source_sha256'])
    prior=[]
    for d in data:
        for v in ('evidence-only','triage-rca'):
            active=d['category'] is not None
            prior.append(Outcome(run_id=d['run_id'],variant=v,status='processing_failure' if active else 'no_candidate',
                 candidate_ids=(selections[d['run_id']].report.bundles[0].candidate.candidate_id,) if active else (),
                 selected_candidate=selections[d['run_id']].report.bundles[0].candidate.candidate_id if active else None,
                 evidence_sha256='same' if active else None))
    monkeypatch.setattr(runner,'development_outcomes',lambda:(prior,{}))
    def collect(*args):assert phase=='test'
    monkeypatch.setattr(runner,'collect',collect);monkeypatch.setattr(runner,'load_selected',lambda *a:(data,selections))
    calls=[]
    async def http(req):
        assert not (out/'labels-evaluation-only.json').exists()
        body=json.loads(req.content);calls.append(body)
        if body['response_format']['json_schema']['schema']['title']=='TriageDraft':
            ev=json.loads(body['messages'][1]['content'])['evidence'];cite=ev['evidence'][0]['citation']
            response={'schema_version':2,'symptoms':[],'affected_services':[],
                'timeline':[{'description':'Synthetic','citation':cite}],'uncertainties':['Mock'],'evidence_limitations':['Mock']}
        else:response=abstain()
        return httpx2.Response(200,json={'id':f'mock-{len(calls)}','object':'chat.completion','created':0,'model':MODEL,
          'choices':[{'index':0,'finish_reason':'stop','message':{'role':'assistant','content':json.dumps(response)}}],
          'usage':{'prompt_tokens':50,'completion_tokens':30,'total_tokens':80}})
    original=SafeOpenAIAdapter.__init__
    def init(self,**kw):original(self,**{**kw,'transport':httpx2.MockTransport(http)})
    monkeypatch.setattr(SafeOpenAIAdapter,'__init__',init)
    result=asyncio.run(runner.run(phase,authorize_live=True))
    assert result['status']=='completed' and result['outcomes']==39 and result['pending']==[]
    assert len(calls)==result['new_calls']==(30 if phase=='development' else 43)
    if phase=='development':assert json.loads((out/'reuse.json').read_bytes())['new_calls']==0
    metrics=json.loads((out/'metrics.json').read_bytes())
    assert metrics['results']['A2-v3']['end_to_end_top1']['denominator']==10
    assert metrics['results']['B-final-v1']['healthy_unknown']==3
    assert len(metrics['paired_cases'])==13
    if phase=='development':
        for name,value in [('ROOT',root),('DEV',out),('PREP',prep),('LEDGER',ledger)]:
            monkeypatch.setattr(policy,name,value)
        rows=[]
        for d in data:
            saved=json.loads((out/d['run_id']/'evidence-only.json').read_bytes())
            rows.append({'run_id':d['run_id'],'candidate_id':saved['selected_candidate'],
                         'evidence_sha256':saved['evidence_sha256']})
        bindings=policy.qualification_bindings({'qualification_cases':rows})
        assert any('/request-' in name for name in bindings) and len(bindings)>39
        target=next(ledger.glob('outcome-*.json'));entry=json.loads(target.read_bytes());entry['usage']['input_tokens']+=1
        target.write_text(json.dumps(entry))
        with pytest.raises(ValueError,match='journal'):policy.qualification_bindings({'qualification_cases':rows})
