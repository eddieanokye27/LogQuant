from copy import deepcopy
import json,runpy
from pathlib import Path
import pytest
from logquant.features import prepare_directory
from study_v1.detectors import fit_state,DiagnosticEstimator,signature,score_model,seal_model,load_model
from logquant.thresholds.whole_run import select,WholeRunCase,WholeRunConfig,validate
from logquant.thresholds.contracts import DetectorIdentity

@pytest.fixture
def run(tmp_path):
    source=runpy.run_path('scripts/make_synthetic_evidence_example.py')['create_example'](tmp_path/'synthetic')
    return prepare_directory(source,run_id='synthetic-evidence-01')

@pytest.mark.parametrize('method',['severity-fraction-v1','signature-novelty-v1','token-novelty-v1'])
def test_frozen_roundtrip_and_identity(run,method,tmp_path):
    before=run.model_dump_json()
    state=fit_state(method,[run]);model=seal_model(state,[],'test')
    p=tmp_path/'model.json';p.write_text(json.dumps(model));assert load_model(p)==model
    a=score_model(model,run);b=score_model(model,run)
    assert a==b and run.model_dump_json()==before
    assert [w.line_ids for w in a.scores]==[w.line_ids for w in run.windows]
    assert all(w.anomaly_score is None or 0<=w.anomaly_score<=1 for w in a.scores)
    model['state'].append('tampered');p.write_text(json.dumps(model))
    with pytest.raises(ValueError):load_model(p)

def test_signature_excludes_ids_messages_and_preserves_diagnostics():
    a=dict(service='application',severity='INFO',status='200',request_id='x',message='x')
    b={**a,'request_id':'y','message':'other'}
    assert signature(a)==signature(b)
    assert signature(a)!=signature({**b,'severity':'ERROR','exception_type':'NewError'})

def test_unseen_information_and_training_only(run):
    state=fit_state('signature-novelty-v1',[run])
    f=run.features[4];changed=f.model_copy(update={'fields':{**f.fields,'exception_type':'UnseenError'}})
    assert signature(changed.fields) not in state['state']
    assert fit_state('token-novelty-v1',[run])==fit_state('token-novelty-v1',[run])
    with pytest.raises(ValueError):fit_state('unknown',[run])
    with pytest.raises(ValueError):fit_state('signature-novelty-v1',[run,run])

def test_policy_infeasible_and_strict_boundary(run):
    model=seal_model(fit_state('severity-fraction-v1',[run]),[],'x');scores=score_model(model,run)
    identity=DetectorIdentity(model_id=model['model_id'],usage='research',payload_sha256='test')
    result=select([WholeRunCase(scores,True)],identity,WholeRunConfig(),[],'test')
    assert result.status=='unsuccessful' and result.threshold is None
    assert validate(result)==result

def test_dollar_cap_reserves_unknown_and_blocks_calls(tmp_path):
    import asyncio
    from study_v1.budget import SpendingAdapter
    from logquant.agents.provider import MODEL,ProviderOutcome
    from types import SimpleNamespace
    class Adapter:
        model=MODEL
        def __init__(self):self.calls=0
        async def generate(self,*args):self.calls+=1;return ProviderOutcome(status='timeout')
    a=Adapter();b=SpendingAdapter(a,tmp_path/'ledger')
    request=SimpleNamespace(input_count=1000,max_output_tokens=100,counter_identity='test')
    values=[asyncio.run(b.generate(request,str(i))) for i in range(70)]
    assert a.calls==66 and values[-1].error_code=='local_spending_cap'
    assert b.spent()>19 and b.spent()<=20

def test_component_original_evidence_no_detector(tmp_path):
    import asyncio,httpx2
    from study_v1.component import run_component
    from logquant.ingestion import load_diagnostic_directory
    from logquant.agents.contracts import ExecutionBudget
    from logquant.agents.provider import MODEL,ConservativeCounter,OpenAIAdapter
    from logquant.agents.transport_mock import MockHTTP,HTTPEvent
    source=runpy.run_path('scripts/make_synthetic_evidence_example.py')['create_example'](tmp_path/'component')
    ingestion=load_diagnostic_directory(source)
    citation=dict(run_id='component',line_id=ingestion.records[0].line_id)
    triage=dict(schema_version=1,symptoms=[],affected_services=[],timeline=[],uncertainties=['Synthetic only'],evidence_limitations=['Observed records only'])
    rca=dict(schema_version=1,status='insufficient_evidence',summary='Synthetic abstention',observations=[],hypotheses=[],uncertainties=['Synthetic only'],evidence_limitations=['Observed records only'])
    h=MockHTTP({'triage':(HTTPEvent(output=json.dumps(triage)),),'rca':(HTTPEvent(output=json.dumps(rca)),HTTPEvent(output=json.dumps(rca)))})
    async def call():
        a=OpenAIAdapter(model=MODEL,api_key='mock',transport=httpx2.MockTransport(h))
        try:return await run_component(ingestion,'component',ExecutionBudget(),ConservativeCounter(MODEL),a)
        finally:await a.close()
    result=asyncio.run(call());assert result['two_agent']['status']=='validated'
    assert len(h.calls)==3
    payloads=[json.loads(c['body']['messages'][1]['content'])['evidence'] for c in h.calls]
    assert payloads[0]==payloads[1]==payloads[2]
    assert len(payloads[0]['evidence'])==len(ingestion.records)

def test_compact_full_payload_preserves_every_physical_line(tmp_path):
    from logquant.ingestion import load_diagnostic_directory
    from evaluation_suite.runners import full_evidence
    source=runpy.run_path('scripts/make_synthetic_evidence_example.py')['create_example'](tmp_path/'compact')
    ingestion=load_diagnostic_directory(source);payload=full_evidence(ingestion,'r').payload
    wire=payload.model_dump(mode='json')
    assert [e['raw_text'] for e in wire['evidence']]==[r.raw_text for r in ingestion.records]
    assert wire['encoding']=='original-physical-jsonl-once-v1'
    assert all(set(e)=={'citation','timestamp','service','raw_text'} for e in wire['evidence'])

def test_uniform_component_selection_and_uncertainty(tmp_path):
    from study_v1.component import bounded_context
    from study_v1.statistics import wilson
    from logquant.ingestion import load_diagnostic_directory
    source=runpy.run_path('scripts/make_synthetic_evidence_example.py')['create_example'](tmp_path/'uniform')
    ingestion=load_diagnostic_directory(source);a=bounded_context(ingestion,'x');b=bounded_context(ingestion,'x')
    assert a==b and len(a.payload.evidence)==18 and a.limitations.omitted_records==0
    assert a.payload.evidence[0].record==ingestion.records[0]
    assert a.payload.evidence[-1].record==ingestion.records[-1]
    assert wilson(0,0)['estimate'] is None
    assert wilson(10,10)['lower']<1 and wilson(0,3)['upper']>.5

def test_test_gate_never_invokes_loader_without_final_freeze(tmp_path):
    from study_v1.freeze import open_after_freeze
    path=tmp_path/'freeze.json';path.write_text(json.dumps({'status':'BLOCKED_NOT_FINAL_FREEZE'}))
    def forbidden():raise AssertionError('Held-out loader invoked')
    with pytest.raises(ValueError,match='No final'):open_after_freeze(path,forbidden)
    path.write_text(json.dumps({'status':'FINAL_FROZEN','gates':{}}))
    with pytest.raises(ValueError,match='Unmet'):open_after_freeze(path,forbidden)
