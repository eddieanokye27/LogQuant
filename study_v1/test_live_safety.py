"""Synthetic/mocked transport only; no research fit, score or calibration execution."""
import asyncio,json,runpy
from pathlib import Path
from types import SimpleNamespace
import httpx2
import pytest
from logquant.agents.contracts import ExecutionBudget
from logquant.agents.provider import MODEL,OpenAIAdapter,ProviderOutcome,ConservativeCounter,Usage
from logquant.agents.transport_mock import MockHTTP,HTTPEvent
from logquant.ingestion import load_diagnostic_directory
from logquant.evidence import EvidenceConfig,select_evidence
from logquant.evidence.cli import load_alert_export
from logquant.thresholds.contracts import AlertResult
from study_v1 import qualify,development,live_checks
from study_v1.budget import SpendingAdapter,ledger_summary,exclusive
from study_v1.review import check_response,require_semantic_review,smoke_hashes
from study_v1.live_checks import SMOKE_RUN

@pytest.fixture
def sample(tmp_path,monkeypatch):
    source=runpy.run_path('scripts/make_synthetic_evidence_example.py')['create_example'](tmp_path/'synthetic')
    original,hashes,ah=load_alert_export(source.parent/'alerts')
    alerts=AlertResult.model_validate_json(original.model_dump_json().replace('synthetic-evidence-01',SMOKE_RUN))
    ingestion=load_diagnostic_directory(source)
    selection=select_evidence(ingestion,run_id=SMOKE_RUN,alerts=alerts,diagnostic_sha256=hashes,alert_input_sha256=ah,config=EvidenceConfig(max_records=9))
    triage,rca=runpy.run_path('scripts/make_mock_agent_responses.py')['example_responses'](selection.payloads[0])
    data=[dict(split='development',slot='s007',run_id=SMOKE_RUN,ingestion=ingestion,timing_status='unassessable')]
    inputs=lambda data:('severity-fraction-v1',{SMOKE_RUN:selection},{'synthetic':'hash'})
    monkeypatch.setattr(qualify,'load_data',lambda:data);monkeypatch.setattr(qualify,'saved_inputs',inputs)
    monkeypatch.setattr(development,'load_data',lambda:data);monkeypatch.setattr(development,'saved_inputs',inputs)
    ledger=tmp_path/'ledger'
    for module in (qualify,development,live_checks):monkeypatch.setattr(module,'LEDGER',ledger)
    monkeypatch.setenv('OPENAI_API_KEY','dummy-mock-only-no-network')
    return data,selection,triage,rca,ledger


def mocked(monkeypatch,events):
    handler=MockHTTP(events)
    def adapter(**kwargs):return OpenAIAdapter(model=MODEL,api_key='mock-only',transport=httpx2.MockTransport(handler))
    monkeypatch.setattr(qualify,'OpenAIAdapter',adapter)
    return handler


def test_smoke_exact_case_journals_and_one_shot(sample,tmp_path,monkeypatch):
    data,selection,triage,rca,ledger=sample
    handler=mocked(monkeypatch,{'triage':(HTTPEvent(output=json.dumps(triage)),),'rca':tuple(HTTPEvent(output=json.dumps(rca)) for _ in range(3))})
    output=tmp_path/'smoke';asyncio.run(qualify.run(output,True))
    assert len(handler.calls)==4
    done=json.loads((output/'completed.json').read_text());assert done['attempts']==4 and done['semantic_review']=='pending'
    assert len(list(ledger.glob('request-*.json')))==len(list(ledger.glob('outcome-*.json')))==4
    assert ledger_summary(ledger)['unknown_or_pending_calls']==4
    assert 'dummy-mock-only-no-network' not in ''.join(p.read_text() for p in ledger.glob('*.json'))
    for variant in ('full-log','evidence-only','triage-rca'):
        raw=json.loads((output/f'{variant}.json').read_text())
        evidence=development.evidence_for(data[0],selection,variant)
        check_response(raw,evidence,ExecutionBudget(context_limit_tokens=400000,max_input_tokens=390000,triage_output_tokens=2048,rca_output_tokens=2048,triage_rca_reserve_tokens=4096))
    with pytest.raises(FileExistsError):asyncio.run(qualify.run(tmp_path/'another-output',True))
    assert len(handler.calls)==4


def test_stop_first_failure_without_rca_or_rerun(sample,tmp_path,monkeypatch):
    h=mocked(monkeypatch,{'rca':(HTTPEvent(status='refusal'),)})
    out=tmp_path/'failed';asyncio.run(qualify.run(out,True))
    assert len(h.calls)==1 and (out/'stopped.json').exists() and not (out/'completed.json').exists()
    with pytest.raises(FileExistsError):asyncio.run(qualify.run(tmp_path/'repeat',True))
    assert len(h.calls)==1


def test_missing_key_never_constructs_provider_or_creates_ledger(tmp_path,monkeypatch):
    monkeypatch.delenv('OPENAI_API_KEY',raising=False)
    monkeypatch.setattr(qualify,'load_data',lambda:pytest.fail('No data needed when key missing'))
    with pytest.raises(ValueError,match='environment'):asyncio.run(qualify.run(tmp_path/'none',True))
    assert not (tmp_path/'none').exists()


def test_interruption_preserves_pending_reservation_and_original_request(tmp_path):
    class Adapter:
        model=MODEL
        async def generate(self,request,identity):
            assert (tmp_path/'ledger'/f'request-{identity}.json').exists()
            raise RuntimeError('synthetic interruption')
    request=SimpleNamespace(input_count=10,max_output_tokens=2048,counter_identity='test',model_dump=lambda **kw:{'original':'exact evidence'})
    wrapper=SpendingAdapter(Adapter(),tmp_path/'ledger')
    with pytest.raises(RuntimeError):asyncio.run(wrapper.generate(request,'interrupted'))
    value=ledger_summary(tmp_path/'ledger')
    assert value['unknown_or_pending_calls']==1 and value['accounted_usd']=='0.309216'
    assert not (tmp_path/'ledger/active.lock').exists()


def test_known_usage_reconciles_unknown_usage_stays_reserved(tmp_path):
    class Adapter:
        model=MODEL
        async def generate(self,*args):return ProviderOutcome(status='timeout',usage=Usage(input_tokens=100,output_tokens=50))
    wrapper=SpendingAdapter(Adapter(),tmp_path/'ledger')
    asyncio.run(wrapper.generate(SimpleNamespace(input_count=1000,max_output_tokens=2048,counter_identity='test'),'known'))
    assert ledger_summary(tmp_path/'ledger')['accounted_usd']=='0.0003'
    exclusive(tmp_path/'ledger/reservation-unknown.json',{'client_request_id':'unknown','reserved_usd':'0.309216'})
    assert ledger_summary(tmp_path/'ledger')['accounted_usd']=='0.309516'
    (tmp_path/'ledger/active.lock').write_text('interrupted')
    with pytest.raises(ValueError,match='interrupted'):ledger_summary(tmp_path/'ledger')


def test_development_requires_review_and_reuses_all_smoke_calls(sample,tmp_path,monkeypatch):
    data,selection,triage,rca,ledger=sample
    h=mocked(monkeypatch,{'triage':(HTTPEvent(output=json.dumps(triage)),),'rca':tuple(HTTPEvent(output=json.dumps(rca)) for _ in range(3))})
    smoke=tmp_path/'smoke';asyncio.run(qualify.run(smoke,True))
    review=tmp_path/'review.json';review.write_text(json.dumps({'kind':'initial-semantic-check','status':'pending'}))
    with pytest.raises(ValueError,match='pending'):asyncio.run(development.run(tmp_path/'blocked',smoke,review))
    review.write_text(json.dumps({'kind':'initial-semantic-check','status':'pass','reviewer':'synthetic-test','reviewed_at':'2026-11-18',
        'findings':['Mock-only wiring assertion, not real semantic review'],'smoke_sha256':smoke_hashes(smoke),'blinded_human_review_completed':False}))
    monkeypatch.setattr(development,'OpenAIAdapter',lambda **kw:pytest.fail('s007 must never generate again'))
    # Truth remains absent until all three saved outputs exist.
    from evaluation_suite.contracts import Truth
    original=development.Truth
    def labels(*args,**kw):
        assert len(list((tmp_path/'dev'/SMOKE_RUN).glob('*-provenance.json')))==3
        return original(*args,**kw)
    monkeypatch.setattr(development,'Truth',labels)
    data[0]['category']=None
    asyncio.run(development.run(tmp_path/'dev',smoke,review))
    done=json.loads((tmp_path/'dev/completed.json').read_text())
    assert done['reused_smoke_attempts']==4 and done['new_generation_attempts']==0
    assert len(h.calls)==4
    worksheet=(tmp_path/'dev/human-review/worksheet.csv').read_text()
    assert 'Mock-only wiring' not in worksheet and 'claim_support' in worksheet
    values=json.loads(review.read_text());values['smoke_sha256']['full-log.json']='wrong';review.write_text(json.dumps(values))
    with pytest.raises(ValueError,match='another smoke'):require_semantic_review(review,smoke)

def test_repair_maximum_is_eight_without_hidden_retries(sample,tmp_path,monkeypatch):
    data,selection,triage,rca,ledger=sample
    bad=HTTPEvent(output='not JSON')
    h=mocked(monkeypatch,{'triage':(bad,HTTPEvent(output=json.dumps(triage))),
        'rca':(bad,HTTPEvent(output=json.dumps(rca)),bad,HTTPEvent(output=json.dumps(rca)),bad,HTTPEvent(output=json.dumps(rca)))})
    out=tmp_path/'eight';asyncio.run(qualify.run(out,True))
    assert len(h.calls)==8
    assert json.loads((out/'completed.json').read_text())['attempts']==8
    assert ledger_summary(ledger)['reserved_or_completed_calls']==8


def test_prior_unknown_reservation_counts_against_cap(sample,tmp_path,monkeypatch):
    _,_,_,_,ledger=sample
    ledger.mkdir()
    exclusive(ledger/'reservation-previous.json',{'client_request_id':'previous','reserved_usd':'19.99'})
    h=mocked(monkeypatch,{'rca':(HTTPEvent(output='must not be consumed'),)})
    out=tmp_path/'budget-blocked';asyncio.run(qualify.run(out,True))
    assert not h.calls and (out/'stopped.json').exists()
    assert ledger_summary(ledger)['accounted_usd']=='19.99'
    assert json.loads((ledger/'reservation-previous.json').read_text())['reserved_usd']=='19.99'

def test_sampled_log_limits_go_to_single_and_two_agent(tmp_path):
    from study_v1.component import bounded_context,run_component
    from evaluation_suite.runners import direct_request
    from logquant.agents.prompts import preflight
    source=runpy.run_path('scripts/make_synthetic_evidence_example.py')['create_example'](tmp_path/'sampled')
    evidence=bounded_context(load_diagnostic_directory(source),'sampled-test')
    counter=ConservativeCounter(MODEL);budget=ExecutionBudget()
    single=direct_request(evidence,budget,counter);triage=preflight(evidence,budget,counter)
    a=json.loads(single.body.messages[1].content);b=json.loads(triage.body.messages[1].content)
    assert a['evidence']==b['evidence'] and a['evidence_limitations']==b['evidence_limitations']
    assert a['evidence_limitations']['retained_records']==18


def test_freeze_requires_human_and_budget_review_flags(tmp_path):
    from study_v1.freeze import REQUIRED,open_after_freeze
    assert 'human_review_completed' in REQUIRED and 'budget_review_complete' in REQUIRED
    base={'status':'FINAL_FROZEN','gates':{key:True for key in REQUIRED}}
    base['gates']['human_review_completed']=False
    p=tmp_path/'freeze.json';p.write_text(json.dumps(base))
    with pytest.raises(ValueError,match='Unmet'):
        open_after_freeze(p,lambda:pytest.fail('No held-out loader may run'))
