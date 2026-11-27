"""Synthetic accounting and mock transport; no provider or held-out observations."""
import asyncio,json
from decimal import Decimal
from types import SimpleNamespace
import pytest
from study_v1 import budget_v2,c_v2_plan
from study_v1.budget import exclusive,ledger_summary
from logquant.agents.provider import MODEL,ProviderOutcome,Usage


def test_cap_change_keeps_prior_and_unknown_usage(tmp_path):
    exclusive(tmp_path/'reservation-old.json',{'client_request_id':'old','reserved_usd':'0.309216'})
    old=(tmp_path/'reservation-old.json').read_bytes()
    assert ledger_summary(tmp_path)['cap_usd']=='20'
    v=budget_v2.summary(tmp_path)
    assert v['cap_usd']=='50' and v['unknown_or_pending_calls']==1
    assert Decimal(v['remaining_usd'])==Decimal('49.690784')
    assert (tmp_path/'reservation-old.json').read_bytes()==old


def test_exact_phase_and_combined_bounds(tmp_path):
    cases={'development':(20,'6.276480'),
        'development-plus-original-held-out':(52,'16.171392'),
        'development-plus-held-out-C-v2':(52,'16.245120'),
        'development-plus-held-out-both-C':(68,'21.192576')}
    for name,(calls,amount) in cases.items():
        result=c_v2_plan.admission(name,ledger=tmp_path)
        assert result['maximum_calls']==calls and Decimal(result['gross_reservation_usd'])==Decimal(amount)
    assert budget_v2.reserve(2048)==Decimal('.309216')
    assert budget_v2.reserve(4096)==Decimal('.318432')


def test_unknown_usage_can_block_combined_plan(tmp_path):
    exclusive(tmp_path/'reservation-pending.json',{'client_request_id':'pending','reserved_usd':'45'})
    with pytest.raises(ValueError,match='cumulative'):c_v2_plan.admission(ledger=tmp_path)


def test_adapter_uses_new_cap_above_historical_20_and_retains_unknown(tmp_path):
    exclusive(tmp_path/'reservation-prior.json',{'client_request_id':'prior','reserved_usd':'21'})
    class Adapter:
        model=MODEL
        calls=0
        async def generate(self,*args):self.calls+=1;return ProviderOutcome(status='timeout')
    a=Adapter();wrapper=budget_v2.SpendingAdapter(a,tmp_path)
    request=SimpleNamespace(input_count=100,max_output_tokens=4096,counter_identity='synthetic')
    asyncio.run(wrapper.generate(request,'new'))
    assert a.calls==1 and Decimal(budget_v2.summary(tmp_path)['accounted_usd'])==Decimal('21.318432')
    assert budget_v2.summary(tmp_path)['unknown_or_pending_calls']==2
    assert json.loads((tmp_path/'admission-new.json').read_bytes())['cap_usd']=='50'


def test_cap_blocks_before_transport_and_known_usage_reconciles(tmp_path):
    class Adapter:
        model=MODEL
        calls=0
        async def generate(self,*args):self.calls+=1;return ProviderOutcome(status='completed',usage=Usage(input_tokens=100,output_tokens=20))
    a=Adapter();w=budget_v2.SpendingAdapter(a,tmp_path)
    exclusive(tmp_path/'reservation-prior.json',{'client_request_id':'prior','reserved_usd':'49.8'})
    req=SimpleNamespace(input_count=100,max_output_tokens=4096,counter_identity='synthetic')
    result=asyncio.run(w.generate(req,'blocked'))
    assert result.error_code=='local_spending_cap' and a.calls==0
    assert not (tmp_path/'reservation-blocked.json').exists()


def test_known_usage_and_interruption_preserved(tmp_path):
    class Adapter:
        model=MODEL
        async def generate(self,*args):return ProviderOutcome(status='completed',usage=Usage(input_tokens=100,output_tokens=20))
    req=SimpleNamespace(input_count=100,max_output_tokens=4096,counter_identity='synthetic',model_dump=lambda **kw:{'mock':'request'})
    asyncio.run(budget_v2.SpendingAdapter(Adapter(),tmp_path).generate(req,'known'))
    assert Decimal(budget_v2.summary(tmp_path)['accounted_usd'])==Decimal('.000165')
    class Interrupted:
        model=MODEL
        async def generate(self,*args):raise RuntimeError('mock interruption')
    with pytest.raises(RuntimeError):asyncio.run(budget_v2.SpendingAdapter(Interrupted(),tmp_path).generate(req,'interrupted'))
    assert (tmp_path/'request-interrupted.json').exists()
    assert budget_v2.summary(tmp_path)['unknown_or_pending_calls']==1


@pytest.mark.parametrize('output',[0,8192,True,-1])
def test_unplanned_caps_rejected(output):
    with pytest.raises(ValueError):budget_v2.reserve(output)


def test_one_proposed_configuration_no_schema_or_evidence_change():
    from study_v1.option_one import load_protocol
    _,old,_=load_protocol();new=c_v2_plan.proposed_budget()
    diff={k:(old.model_dump()[k],new.model_dump()[k]) for k in old.model_dump() if old.model_dump()[k]!=new.model_dump()[k]}
    assert diff=={'triage_output_tokens':(2048,4096),'triage_rca_reserve_tokens':(4096,8192)}
    assert new.max_repair_attempts==0 and new.rca_output_tokens==2048 and new.timeout_seconds==30


def test_engineering_goal_requires_ten_validated_not_just_no_truncation():
    runs=[str(i) for i in range(10)]
    assert not c_v2_plan.engineering_gate(runs,{})['engineering_pass']
    a={'stage':'triage','validated':True,'validation_errors':[],'outcome':{'status':'completed','finish_reason':'stop'}}
    result=c_v2_plan.engineering_gate(runs,{r:[a] for r in runs})
    assert result['engineering_pass'] and not result['end_to_end_improvement_established']
    bad={r:[a] for r in runs};bad['0']=[{**a,'validated':False,'outcome':{'status':'truncated','finish_reason':'length'}}]
    assert c_v2_plan.engineering_gate(runs,bad)['triage_truncations']==1
    assert not c_v2_plan.engineering_gate(runs,bad)['engineering_pass']


def test_real_graph_with_proposed_budget_uses_4096_then_2048(tmp_path,monkeypatch):
    import runpy,httpx2
    from logquant.agents.transport_mock import MockHTTP,HTTPEvent
    from logquant.agents.provider import OpenAIAdapter,ConservativeCounter
    from logquant.agents.workflow import execute
    from logquant.agents.validation import prepare_evidence
    from logquant.ingestion import load_diagnostic_directory
    from logquant.evidence import select_evidence,EvidenceConfig
    from logquant.evidence.cli import load_alert_export
    source=runpy.run_path('scripts/make_synthetic_evidence_example.py')['create_example'](tmp_path/'logs')
    alerts,hashes,ah=load_alert_export(source.parent/'alerts')
    selected=select_evidence(load_diagnostic_directory(source),run_id='synthetic-evidence-01',alerts=alerts,diagnostic_sha256=hashes,alert_input_sha256=ah,config=EvidenceConfig(max_records=9))
    evidence=prepare_evidence(selected.payloads[0],selected.report.bundles[0])
    triage,rca=runpy.run_path('scripts/make_mock_agent_responses.py')['example_responses'](selected.payloads[0])
    h=MockHTTP({'triage':(HTTPEvent(output=json.dumps(triage)),),'rca':(HTTPEvent(output=json.dumps(rca)),)})
    async def call():
        adapter=OpenAIAdapter(model=MODEL,api_key='mock-only',transport=httpx2.MockTransport(h))
        try:return await execute(evidence,c_v2_plan.proposed_budget(),ConservativeCounter(MODEL),adapter,mode='live')
        finally:await adapter.close()
    result=asyncio.run(call());assert result.status=='validated' and len(h.calls)==2
    assert [x['body']['max_completion_tokens'] for x in h.calls]==[4096,2048]
    user=[json.loads(x['body']['messages'][1]['content']) for x in h.calls]
    assert user[0]['evidence']==user[1]['evidence']==evidence.payload.model_dump(mode='json')
