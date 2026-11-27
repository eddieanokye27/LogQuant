"""Paid orchestrator qualification through real SDK/graph with synthetic data."""
import asyncio,json
from pathlib import Path
import pytest,httpx2
from study_v1 import workflow_v3_execute as runner
from study_v1.test_live_safety import sample
from study_v1.test_workflow_v3 import VersionedMockHTTP,abstain
from logquant.agents.provider import OpenAIAdapter,MODEL,ConservativeCounter
from logquant.agents.transport_mock import HTTPEvent
from evaluation_suite.contracts import Outcome
from study_v1.budget import exclusive


@pytest.mark.parametrize('failure',[None,'triage','rca'])
def test_full_pass_control_and_caps(sample,tmp_path,monkeypatch,failure):
    original,selection,*_=sample
    healthy={'s010','s014','s015'}
    data=[{**original[0],'run_id':'synthetic-'+f's{i:03}','slot':f's{i:03}','category':None if f's{i:03}' in healthy else 'Application exception'} for i in range(7,20)]
    previous=[Outcome(run_id=d['run_id'],variant=v,status='no_candidate' if v!='full-log' else 'processing_failure',reason='mock',usage_is_mocked=False) for d in data for v in ('full-log','evidence-only','triage-rca')]
    selections={d['run_id']:selection for d in data}
    from study_v1.development import evidence_for
    ev=evidence_for(original[0],selection,'triage-rca')
    monkeypatch.setattr(runner,'evidence_for',lambda *a:ev)
    monkeypatch.setattr(runner,'ROOT',tmp_path);monkeypatch.setattr(runner,'OUTPUT',tmp_path/'out');monkeypatch.setattr(runner,'LEDGER',tmp_path/'ledger');monkeypatch.setattr(runner,'sources',lambda:{'mock':'hash'})
    monkeypatch.setattr(runner,'admission',lambda:({'source_sha256':{'mock':'hash'}},data,selections,previous,ConservativeCounter(MODEL),{d['run_id']:[ev] for d in data}))
    p=tmp_path/'results/research-study-prepared-v1/component-label-policy.json';p.parent.mkdir(parents=True);p.write_text(json.dumps({'mapping':{}}))
    triage={'schema_version':2,'symptoms':[],'affected_services':[],'timeline':[],'uncertainties':['Mock'],'evidence_limitations':['Synthetic']}
    ts=[HTTPEvent(output=json.dumps(triage)) for _ in range(10)];rs=[HTTPEvent(output=json.dumps(abstain())) for _ in range(23)]
    if failure=='triage':ts[0]=HTTPEvent(output='{}')
    if failure=='rca':rs[0]=HTTPEvent(status='truncated')
    h=VersionedMockHTTP({'triage':tuple(ts),'rca':tuple(rs)})
    monkeypatch.setattr(runner,'OpenAIAdapter',lambda **kw:OpenAIAdapter(model=MODEL,api_key='mock',transport=httpx2.MockTransport(h)))
    result=asyncio.run(runner.run())
    assert result['status']=='completed' and result['attempted_cases']=={'C-v3':10,'A2':13}
    assert result['calls']==(32 if failure=='triage' else 33) # synthetic A2 all single chunk
    assert result['C_triage_valid']==(9 if failure=='triage' else 10)
    assert result['C_final_valid']==(10 if failure is None else 9)
    assert result['A_final_valid']==13
    assert all(c['body']['max_completion_tokens']==(8192 if c['stage']=='triage' else 4096) for c in h.calls)
    assert (tmp_path/'out/A2/human-review/worksheet.csv').exists() and (tmp_path/'out/C-v3/human-review/worksheet.csv').exists()


def test_claim_and_partial_unknown_budget_stop(tmp_path,monkeypatch):
    monkeypatch.setattr(runner,'LEDGER',tmp_path);monkeypatch.setattr(runner,'OUTPUT',tmp_path/'not-created')
    exclusive(tmp_path/runner.CLAIM,{'output':'mock'})
    with pytest.raises(FileExistsError):runner.admission()


def test_adapter_rejects_extra_reducer_repeat_and_unplanned_limits(tmp_path):
    from study_v1.workflow_v3 import Request
    from logquant.agents.prompts import PromptBody,Message
    h=VersionedMockHTTP({});a=OpenAIAdapter(model=MODEL,api_key='mock',transport=httpx2.MockTransport(h))
    w=runner.Adapter(a,tmp_path,tmp_path);w.bind_case('A2','synthetic',1)
    with pytest.raises(ValueError):w.bind_case('A2','synthetic',1)
    req=Request(stage='rca',prompt_version='full-rca-reduce-v1',body=PromptBody(messages=(Message(role='user',content='mock'),),response_schema={}),max_output_tokens=4096,
        timeout_seconds=30,counter_identity='mock',accounting_unit='mock_units',input_count=1,repair=False)
    with pytest.raises(ValueError):asyncio.run(w.generate(req,'mock-id'))
    assert not h.calls
    asyncio.run(a.close())
