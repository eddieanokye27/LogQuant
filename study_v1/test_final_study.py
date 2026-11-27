"""Synthetic/mocked contracts and manifest-only budget/selection checks."""
import asyncio,json
from pathlib import Path
from types import SimpleNamespace
from decimal import Decimal
import pytest,httpx2
from evaluation_suite.runners import full_evidence
from evaluation_suite.contracts import Outcome,Truth
from logquant.agents.contracts import RCAResponse
from logquant.agents.prompts import Message
from logquant.agents.transport_mock import HTTPEvent
from logquant.agents.provider import MODEL
from study_v1 import final_workflows as wf,final_study as policy,final_execute as runner
from study_v1.final_scoring import paired
from study_v1.provider_errors_v2 import SafeOpenAIAdapter
from study_v1.test_live_safety import sample
from study_v1.test_workflow_v3 import VersionedMockHTTP,draft,abstain
from study_v1.development import evidence_for
from study_v1.budget import exclusive


def test_exact_shared_rca_and_original_evidence(sample):
    data,selection,*_=sample;ev=evidence_for(data[0],selection,'triage-rca');counter=wf.Counter()
    from study_v1.workflow_v3 import validate,TriageDraft
    triage=validate(json.dumps(draft(ev)),TriageDraft,ev)
    b=wf.direct_request(ev,counter);c=wf.build('rca',ev,wf.limits(),counter,triage=triage)
    assert b.body.messages[0]==c.body.messages[0]
    assert b.body.response_schema==c.body.response_schema==RCAResponse.model_json_schema()
    bd=json.loads(b.body.messages[1].content);cd=json.loads(c.body.messages[1].content)
    assert bd['evidence']==cd['evidence'] and bd['evidence_limitations']==cd['evidence_limitations']
    assert bd['triage'] is None and cd['triage']==triage.model_dump(mode='json')
    assert b.max_output_tokens==c.max_output_tokens==4096 and b.timeout_seconds==c.timeout_seconds==30


@pytest.mark.parametrize('failure',[None,'triage','rca','chronology'])
def test_graph_actual_mock_sdk_stops_invalid_triage_and_uses_originals(sample,tmp_path,failure):
    data,selection,*_=sample;ev=evidence_for(data[0],selection,'triage-rca');raw=draft(ev)
    if failure=='chronology':raw['timeline']=[{'description':'Later','citation':ev.payload.evidence[-1].citation.model_dump(mode='json')},raw['timeline'][0]]
    h=VersionedMockHTTP({'triage':(HTTPEvent(output='{}' if failure=='triage' else json.dumps(raw)),),
        'rca':(HTTPEvent(status='truncated' if failure=='rca' else 'completed',output=json.dumps(abstain())),)})
    async def go():
        sdk=SafeOpenAIAdapter(model=MODEL,api_key='mock',diagnostic_directory=tmp_path/'errors',transport=httpx2.MockTransport(h))
        try:return await wf.execute_graph()(ev,wf.limits(),wf.Counter(),sdk,mode='live')
        finally:await sdk.close()
    result=asyncio.run(go())
    assert result.status==('validated' if failure is None else 'processing_failure')
    assert len(h.calls)==(1 if failure in ('triage','chronology') else 2)
    assert h.calls[0]['body']['max_completion_tokens']==8192 and h.calls[0]['timeout']['read']==60
    assert result.attempts[0].schema_version=='triage-citation-timeline-v2'
    if len(h.calls)==2:
        assert h.calls[1]['body']['max_completion_tokens']==4096 and h.calls[1]['timeout']['read']==30
        assert json.loads(h.calls[1]['body']['messages'][1]['content'])['evidence']==ev.payload.model_dump(mode='json')


def test_handoff_cushion_and_complete_input_admission(sample):
    data,selection,*_=sample;ev=evidence_for(data[0],selection,'triage-rca')
    class Large:
        identity='synthetic';unit='mock_units'
        def count_request(self,body):return 230000
    # Fits Triage but not RCA with30,720 padded handoff reserve.
    with pytest.raises(ValueError,match='handoff'):wf.preflight(ev,wf.limits(),Large())
    class Overflow(Large):
        def count_request(self,body):return 250001
    with pytest.raises(ValueError,match='input'):wf.direct_request(ev,Overflow())


def test_budget_full_and_balanced_roster_and_unknown_retention(tmp_path):
    full=policy.bounds(23);small=policy.bounds(13)
    assert full['combined_reservation_usd']=='61.428768' and full['test_maximum_calls']==161
    assert small['combined_reservation_usd']=='38.954208' and small['test_maximum_calls']==91
    exclusive(tmp_path/'reservation-old.json',{'client_request_id':'old','reserved_usd':'9.92327250'})
    result=policy.budget_check(13,ledger=tmp_path)
    assert result['admitted'] and result['remaining_after_maximum_usd']=='1.12251950'
    assert not policy.budget_check(23,ledger=tmp_path)['admitted']
    exclusive(tmp_path/'reservation-extra.json',{'client_request_id':'extra','reserved_usd':'2'})
    assert not policy.budget_check(13,ledger=tmp_path)['admitted']
    # Completed qualification is already in the ledger; final admission must not
    # reserve it a second time. Unknown prior charges remain included.
    exclusive(tmp_path/'reservation-qualified.json',{'client_request_id':'qualified','reserved_usd':'7.737280'})
    assert not policy.budget_check(13,ledger=tmp_path)['admitted']
    assert policy.budget_check(13,include_development=False,ledger=tmp_path)['admitted']


@pytest.mark.parametrize('field,value',[('protocol','foreign'),('phase','test'),('outcomes',38),('pending',['s007'])])
def test_foreign_or_incomplete_qualification_cannot_seal(tmp_path,monkeypatch,field,value):
    dev=tmp_path/'development';dev.mkdir();prep=tmp_path/'prep';prep.mkdir()
    (prep/'proposal.json').write_text('{}')
    q={'status':'completed','protocol':policy.PROTOCOL,'phase':'development','outcomes':39,'new_calls':0,'pending':[],
       'proposal_sha256':policy.sha(prep/'proposal.json')};q[field]=value
    (dev/'completed.json').write_text(json.dumps(q))
    monkeypatch.setattr(policy,'DEV',dev);monkeypatch.setattr(policy,'PREP',prep)
    with pytest.raises(ValueError,match='Incomplete/foreign'):policy.qualification_bindings({})


def test_manifest_only_selection_rejects_foreign_or_changed_config():
    parent=json.loads((policy.ROOT/'logquant-fixture/plans/research.json').read_bytes())
    selected=json.loads(policy.SELECTION.read_bytes());chosen=policy.validate_selection(parent,selected)
    assert len(chosen)==13 and sum(r['config']['category'] is None for r in chosen)==3
    bad=json.loads(json.dumps(selected));bad['selected_slots'][0]['config']['seed']+=1
    with pytest.raises(ValueError):policy.validate_selection(parent,bad)


def diagnosis(rid,category='Application exception',second=None):
    cite={'run_id':rid,'line_id':'application.jsonl:1'}
    raw={**abstain(),'status':'diagnosis','observations':[{'text':'Synthetic','citations':[cite]}],
      'hypotheses':[{'rank':1,'category':category,'probable_component':'application','explanation':'Synthetic','citations':[cite],'mitigations':['Review']} ]}
    if second:raw['hypotheses'].append({**raw['hypotheses'][0],'rank':2,'category':second})
    return RCAResponse.model_validate_json(json.dumps(raw))


def scored_fixture():
    truths=[Truth.model_validate_json(json.dumps({'run_id':r,'category':c,'component':'application' if c else None}))
       for r,c in [('f1','Application exception'),('f2','Application exception'),('h',None)]]
    out=[]
    for t in truths:
        for v in ('full-log','evidence-only','triage-rca'):
            if t.run_id=='f1':
                r=diagnosis('f1','Database unavailable','Application exception') if v=='triage-rca' else diagnosis('f1')
                out.append(Outcome(run_id='f1',variant=v,status='validated',response=r,
                    candidate_ids=() if v=='full-log' else ('candidate',),selected_candidate=None if v=='full-log' else 'candidate',
                    evidence_sha256='same' if v!='full-log' else 'full'))
            elif t.run_id=='f2':
                a={'request':{'max_output_tokens':4096},'outcome':{'usage':{'input_tokens':None,'output_tokens':None}}}
                out.append(Outcome(run_id='f2',variant=v,status='processing_failure',attempts=(a,)))
            else:
                out.append(Outcome(run_id='h',variant=v,status='validated' if v=='full-log' else 'no_candidate',
                    response=RCAResponse.model_validate_json(json.dumps(abstain())) if v=='full-log' else None))
    return out,truths


def test_scoring_all_cases_paired_top2_healthy_and_unknown_cost():
    out,truths=scored_fixture();r=paired(out,truths)
    assert r['results']['A2-v3']['end_to_end_top1']['value']==.5
    assert r['results']['C-final-v1']['end_to_end_top1']['value']==0
    assert r['results']['C-final-v1']['end_to_end_top2']['value']==.5
    assert r['comparisons']['B-final-v1 vs C-final-v1']['top1_left_only']==1
    assert r['results']['B-final-v1']['healthy_response_states']=={'no_candidate':1}
    assert r['results']['A2-v3']['accounting']['total_cost_usd'] is None
    assert r['results']['A2-v3']['accounting']['unknown_reserved_usd']=='0.318432'
    assert paired(list(reversed(out)),list(reversed(truths)))['paired_cases']==r['paired_cases']
    with pytest.raises(ValueError):paired(out[:-1],truths)
    with pytest.raises(ValueError):paired(out+[out[0]],truths)
    bad=[o.model_copy(update={'evidence_sha256':'foreign'}) if o.run_id=='f1' and o.variant=='triage-rca' else o for o in out]
    with pytest.raises(ValueError,match='mismatch'):paired(bad,truths)
