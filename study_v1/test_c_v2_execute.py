"""Real SDK/graph plus mock transport; ten synthetic cases, no research calls."""
import asyncio,json
from pathlib import Path
from types import SimpleNamespace
import httpx2,pytest
from study_v1 import c_v2_execute as runner
from study_v1.test_live_safety import sample
from study_v1.budget import exclusive,SpendingAdapter as HistoricalAdapter
from study_v1.budget_v2 import summary
from logquant.agents.provider import MODEL,OpenAIAdapter,ConservativeCounter,Usage
from logquant.agents.transport_mock import MockHTTP,HTTPEvent
from evaluation_suite.contracts import Outcome


@pytest.mark.parametrize('failure',[None,'triage_invalid','rca_truncated','timeout','cancelled'])
def test_ten_case_runner(sample,tmp_path,monkeypatch,failure):
    original,selection,*_=sample
    cats=['Database unavailable','Database lock contention','Application exception','Invalid database credentials','Database permission denied']*2
    data=[{**original[0],'run_id':'synthetic-'+slot,'slot':slot,'category':cats[i]} for i,slot in enumerate(runner.SLOTS)]
    selections={d['run_id']:selection for d in data}
    previous=[Outcome(run_id=d['run_id'],variant=v,status='processing_failure',reason='mock baseline',usage_is_mocked=False) for d in data for v in ('full-log','evidence-only','triage-rca')]
    monkeypatch.setattr(runner,'ROOT',tmp_path);monkeypatch.setattr(runner,'OUTPUT',tmp_path/'output');monkeypatch.setattr(runner,'LEDGER',tmp_path/'ledger')
    monkeypatch.setattr(runner,'source_hashes',lambda:{'synthetic':'hash'})
    monkeypatch.setattr(runner,'admission',lambda:({'source_sha256':{'synthetic':'hash'}},data,selections,previous,ConservativeCounter(MODEL)))
    from study_v1.development import evidence_for
    evidence=evidence_for(original[0],selection,'triage-rca')
    monkeypatch.setattr(runner,'evidence_for',lambda *args:evidence)
    p=tmp_path/'results/research-study-prepared-v1/component-label-policy.json';p.parent.mkdir(parents=True);p.write_text(json.dumps({'mapping':{}}))
    triage={'schema_version':1,'symptoms':[],'affected_services':[],'timeline':[],'uncertainties':['Mock'],'evidence_limitations':['Synthetic only']}
    rca={'schema_version':1,'status':'insufficient_evidence','summary':'Mock only','observations':[],'hypotheses':[],'uncertainties':['Mock'],'evidence_limitations':['Synthetic only']}
    usage=Usage(input_tokens=100,output_tokens=10,total_tokens=110)
    ts=[HTTPEvent(output=json.dumps(triage),usage=usage) for _ in range(10)];rs=[HTTPEvent(output=json.dumps(rca),usage=usage) for _ in range(10)]
    if failure=='triage_invalid':ts[0]=HTTPEvent(output='{}',usage=usage)
    elif failure=='rca_truncated':rs[0]=HTTPEvent(status='truncated',usage=usage)
    elif failure in ('timeout','cancelled'):ts[0]=HTTPEvent(status=failure)
    h=MockHTTP({'triage':tuple(ts),'rca':tuple(rs)})
    monkeypatch.setattr(runner,'OpenAIAdapter',lambda **kw:OpenAIAdapter(model=MODEL,api_key='mock-only',transport=httpx2.MockTransport(h)))
    result=asyncio.run(runner.run())
    assert result['calls']<=20
    assert all(c['body']['max_completion_tokens']==(8192 if c['stage']=='triage' else 2048) for c in h.calls)
    assert result['outcomes']==(1 if failure=='cancelled' else 10)
    assert result['engineering_pass']==(failure is None or failure=='rca_truncated')
    assert (tmp_path/'ledger'/runner.CLAIM).exists()
    assert len(list((tmp_path/'ledger').glob('request-*.json')))==len(h.calls)
    assert (tmp_path/'output/comparison.json').exists()
    assert (tmp_path/'output/labels-evaluation-only.json').stat().st_mtime_ns>max(p.stat().st_mtime_ns for p in (tmp_path/'output').glob('*/prediction.json'))
    first=json.loads((tmp_path/'output'/data[0]['run_id']/'prediction.json').read_bytes())
    if failure in ('triage_invalid','timeout','cancelled'):assert len(first['attempts'])==1


def test_reject_historical_adapter_and_wrong_caps(tmp_path):
    fake=SimpleNamespace(model=MODEL)
    with pytest.raises(ValueError,match='historical'):runner.ProfileAdapter(fake,tmp_path,tmp_path)
    a=OpenAIAdapter(model=MODEL,api_key='mock-only',transport=httpx2.MockTransport(MockHTTP({})))
    w=runner.ProfileAdapter(a,tmp_path,tmp_path);w.bind('synthetic')
    req=SimpleNamespace(stage='triage',max_output_tokens=2048,repair=False,timeout_seconds=30,input_count=10)
    with pytest.raises(ValueError):asyncio.run(w.generate(req,'mock-id'))
    asyncio.run(a.close());assert w.calls==0


def test_fresh_claim_blocks_renamed_rerun(tmp_path,monkeypatch):
    monkeypatch.setattr(runner,'OUTPUT',tmp_path/'never');monkeypatch.setattr(runner,'LEDGER',tmp_path)
    exclusive(tmp_path/runner.CLAIM,{'mock':'claimed'})
    with pytest.raises(FileExistsError):runner.admission()


def test_cumulative_cap_stops_profile_before_transport(tmp_path):
    h=MockHTTP({});a=OpenAIAdapter(model=MODEL,api_key='mock-only',transport=httpx2.MockTransport(h))
    ledger=tmp_path/'ledger';ledger.mkdir()
    exclusive(ledger/'reservation-prior.json',{'client_request_id':'prior','reserved_usd':'49.8'})
    w=runner.ProfileAdapter(a,ledger,tmp_path);w.bind('synthetic')
    req=SimpleNamespace(stage='triage',max_output_tokens=8192,repair=False,timeout_seconds=30,input_count=10)
    result=asyncio.run(w.generate(req,'mock-id'));asyncio.run(a.close())
    assert result.error_code=='local_spending_cap' and w.hard_failure and not h.calls
