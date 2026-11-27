"""Explicitly discovered synthetic-only tests: no data-directory traversal."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
import runpy
import httpx2
import pytest
from logquant.ingestion import load_diagnostic_directory
from logquant.evidence import EvidenceConfig, select_evidence
from logquant.evidence.cli import load_alert_export
from logquant.agents.contracts import Category, ExecutionBudget, RCAResponse
from logquant.agents.provider import MODEL, ConservativeCounter, OpenAIAdapter, Usage
from logquant.agents.transport_mock import MockHTTP, HTTPEvent
from .contracts import Outcome, Truth, VARIANTS
from .runners import run_variant, full_evidence, direct_request
from .scoring import score, accounting
from .__main__ import demonstrate

ROOT=Path(__file__).resolve().parents[1]

@pytest.fixture
def case(tmp_path):
    source=runpy.run_path(str(ROOT/'scripts/make_synthetic_evidence_example.py'))['create_example'](tmp_path/'fixture')
    ingestion=load_diagnostic_directory(source)
    def selection(name='two-candidate-alerts',max_records=9):
        alerts,hashes,ah=load_alert_export(source.parent/name)
        return select_evidence(ingestion,run_id=alerts.coverage.run_id,alerts=alerts,
            diagnostic_sha256=hashes,config=EvidenceConfig(max_records=max_records),alert_input_sha256=ah)
    selected=selection()
    triage,rca=runpy.run_path(str(ROOT/'scripts/make_mock_agent_responses.py'))['example_responses'](selected.payloads[0])
    return ingestion,selected,triage,rca,selection


def run(case,variant='evidence-only',events=None,budget=None,selected=None,scorable=True):
    ingestion,selection,triage,rca,_=case
    handler=MockHTTP(events or {'triage':(HTTPEvent(output=json.dumps(triage)),), 'rca':(HTTPEvent(output=json.dumps(rca)),)})
    async def call():
        adapter=OpenAIAdapter(model=MODEL,api_key='mock',transport=httpx2.MockTransport(handler))
        try: return await run_variant(variant,ingestion,selected or selection,budget or ExecutionBudget(),ConservativeCounter(MODEL),adapter,scorable=scorable)
        finally: await adapter.close()
    return asyncio.run(call()),handler


@pytest.mark.parametrize('variant',VARIANTS)
def test_variants_first_candidate_and_label_free(case,variant):
    result,handler=run(case,variant)
    assert result.status=='validated'
    assert len(handler.calls)==(2 if variant=='triage-rca' else 1)
    assert result.response.status=='insufficient_evidence'
    body=handler.calls[-1]['body']['messages'][1]['content']
    data=json.loads(body)
    assert set(data)<= {'evidence','evidence_limitations','triage','coverage_note'}
    if variant=='full-log':
        assert len(data['evidence']['evidence'])==len(case[0].records)
        assert result.selected_candidate is None
    else:
        assert result.selected_candidate==case[1].payloads[0].candidate_id
        assert data['evidence']==case[1].payloads[0].model_dump(mode='json')
    assert all(a['outcome']['request_id'] for a in result.attempts)


def test_evidence_same_and_originals_unchanged(case):
    before=case[0].model_dump_json()
    a,_=run(case,'evidence-only');b,_=run(case,'triage-rca')
    assert a.evidence_sha256==b.evidence_sha256
    assert case[0].model_dump_json()==before
    assert len(full_evidence(case[0],'r').payload.evidence)==18 # includes identical PG events


@pytest.mark.parametrize('status',['refusal','truncated','timeout','cancelled','rate_limited','provider_error'])
def test_terminal_failures_no_retry(case,status):
    result,handler=run(case,events={'rca':(HTTPEvent(status=status),)})
    assert result.status=='processing_failure' and result.reason==status
    assert len(handler.calls)==1 and result.response is None
    assert accounting([result])['total_input_tokens'] is None


def test_repairs_and_exhaustion(case):
    good=json.dumps(case[3])
    result,h=run(case,events={'rca':(HTTPEvent(output='bad'),HTTPEvent(output=good))})
    assert result.status=='validated' and len(h.calls)==2
    assert result.attempts[0]['validation_errors']
    result,h=run(case,events={'rca':(HTTPEvent(output='bad'),HTTPEvent(output='bad'))})
    assert result.status=='processing_failure' and len(h.calls)==2


def test_invalid_citation_and_cap(case):
    bad=deepcopy(case[3]);bad['observations'][0]['citations'][0]['run_id']='other'
    result,h=run(case,events={'rca':(HTTPEvent(output=json.dumps(bad)),)},budget=ExecutionBudget(max_repair_attempts=0))
    assert result.status=='processing_failure' and len(h.calls)==1
    result,h=run(case,events={'rca':(HTTPEvent(output=json.dumps(case[3]),usage=Usage(input_tokens=999999,output_tokens=1,total_tokens=1000000)),)})
    assert result.reason=='Provider usage exceeds admitted budget' and len(h.calls)==1


@pytest.mark.parametrize('variant',VARIANTS)
def test_oversize_admission_zero_calls(case,variant):
    result,h=run(case,variant,budget=ExecutionBudget(max_input_tokens=1))
    assert result.status=='processing_failure' and not h.calls


def test_no_candidate_unknown_and_no_fallback(case):
    for scorable,status in [(True,'no_candidate'),(False,'unscorable')]:
        result,h=run(case,selected=case[4]('no-candidate-alerts'),scorable=scorable)
        assert result.status==status and not h.calls
    s=case[1].model_copy(update={'payloads':case[1].payloads[1:]})
    result,h=run(case,selected=s)
    assert result.status=='processing_failure' and not h.calls


def test_order_and_research_rejection(case):
    s=case[1].model_copy(update={'report':case[1].report.model_copy(update={'bundles':tuple(reversed(case[1].report.bundles))})})
    result,_=run(case,selected=s)
    assert result.selected_candidate==case[1].payloads[0].candidate_id
    s=s.model_copy(update={'report':s.report.model_copy(update={'input_usage':'research'})})
    with pytest.raises(ValueError,match='synthetic'):run(case,selected=s)


def diagnosis(case,categories):
    value=deepcopy(case[3]);value['status']='diagnosis'
    value['hypotheses']=[dict(rank=i+1,category=c.value,probable_component='postgresql',explanation='Synthetic inference',
        citations=value['observations'][0]['citations'],mitigations=['Review manually']) for i,c in enumerate(categories)]
    for obs in value['observations']:
        for citation in obs['citations']: citation['run_id']='fault'
    return RCAResponse.model_validate_json(json.dumps(value))


def predictions(case):
    labels=[Truth(run_id='fault',category=Category.LOCK_CONTENTION,component='postgresql'),
            Truth(run_id='miss',category=Category.LOCK_CONTENTION),Truth(run_id='healthy',category=None)]
    outcomes=[]
    for variant in VARIANTS:
        common={} if variant=='full-log' else dict(candidate_ids=('c',),selected_candidate='c')
        outcomes.append(Outcome(run_id='fault',variant=variant,status='validated',response=diagnosis(case,[Category.PERMISSION_DENIED,Category.LOCK_CONTENTION]),**common))
        outcomes.append(Outcome(run_id='miss',variant=variant,status='processing_failure'))
        outcomes.append(Outcome(run_id='healthy',variant=variant,status='unscorable'))
    return outcomes,labels


def test_primary_conditional_misses_components_unknown(case):
    out,labels=predictions(case);metrics=score(out,labels)['results']['evidence-only']
    assert metrics['end_to_end_top1']['value']==0
    assert metrics['end_to_end_top2']==dict(numerator=1,denominator=2,value=.5)
    assert metrics['conditional_top2']['value']==1
    assert metrics['healthy_unknown']==1
    assert metrics['component_top1']['value']==1
    assert metrics['component_labels_unknown']==1
    assert metrics['whole_run_detection']['value']==.5
    assert metrics['usage']['total_input_tokens']==0 # no attempts is a real zero
    assert metrics['timing_flags']['fault']=='unassessable'


def test_roster_duplicates_undefined(case):
    out,labels=predictions(case)
    with pytest.raises(ValueError):score(out[:-1],labels)
    with pytest.raises(ValueError):score(out+[out[0]],labels)
    with pytest.raises(ValueError):score(out,labels+[labels[0]])
    healthy=[o for o in out if o.run_id=='healthy']
    assert score(healthy,[labels[-1]])['results']['full-log']['end_to_end_top1']['value'] is None


def test_accounting_partial_unknown():
    attempt=lambda i,o:dict(outcome=dict(usage=dict(input_tokens=i,output_tokens=o)))
    result=Outcome(run_id='x',variant='full-log',status='processing_failure',attempts=(attempt(10,3),attempt(None,2)),elapsed_seconds=2.)
    value=accounting([result]);assert value['known_input_tokens']==10 and value['total_input_tokens'] is None
    assert value['total_output_tokens']==5 and value['processing_seconds']==2.
    assert value['estimated_cost_usd'] is None


def test_cli_exclusive_and_complete(tmp_path):
    path=tmp_path/'demo';out=asyncio.run(demonstrate(path))
    assert len(out)==3 and sum(len(o.attempts) for o in out)==4
    assert json.loads((path/'completed.json').read_text())['actual_calls']==4
    with pytest.raises(FileExistsError):asyncio.run(demonstrate(path))


def test_experiment_admission_complete_pairing_and_exclusive(case,tmp_path):
    from .experiment import ExperimentPlan,SyntheticCase,run_experiment
    run_id=case[1].report.run_id
    events={'triage':(HTTPEvent(output=json.dumps(case[2])),),'rca':(HTTPEvent(output=json.dumps(case[3])),)}
    cases={run_id:SyntheticCase(case[0],case[1],events)}
    plan=ExperimentPlan(purpose='synthetic-test-only',run_ids=(run_id,),max_total_attempts=8)
    results=asyncio.run(run_experiment(plan,cases,tmp_path/'paired'))
    assert {o.variant for o in results}==set(VARIANTS)
    assert sum(len(o.attempts) for o in results)==4
    with pytest.raises(FileExistsError):asyncio.run(run_experiment(plan,cases,tmp_path/'paired'))
    with pytest.raises(ValueError,match='Incomplete'):asyncio.run(run_experiment(plan,{},tmp_path/'missing'))
    with pytest.raises(ValueError,match='Research blocked'):
        asyncio.run(run_experiment(plan.model_copy(update={'purpose':'research'}),{},tmp_path/'research'))
    assert not (tmp_path/'research').exists()
    with pytest.raises(ValueError):ExperimentPlan(purpose='synthetic-test-only',run_ids=(run_id,),max_total_attempts=3)
    with pytest.raises(ValueError):ExperimentPlan(purpose='synthetic-test-only',run_ids=(run_id,run_id),max_total_attempts=16)


def test_partial_experiment_retained_on_interruption(case,tmp_path,monkeypatch):
    from . import experiment
    plan=experiment.ExperimentPlan(purpose='synthetic-test-only',run_ids=(case[1].report.run_id,),max_total_attempts=8)
    async def interrupted(*args,**kwargs): raise RuntimeError('synthetic interruption')
    monkeypatch.setattr(experiment,'run_variant',interrupted)
    path=tmp_path/'interrupted'
    with pytest.raises(RuntimeError):asyncio.run(experiment.run_experiment(plan,{plan.run_ids[0]:experiment.SyntheticCase(case[0],case[1],{})},path))
    assert (path/'plan.json').exists() and not (path/'completed.json').exists()


def test_single_correct_top1_top2_and_report_determinism(case):
    from .reporting import render
    out,labels=predictions(case)
    out=[o.model_copy(update={'response':diagnosis(case,[Category.LOCK_CONTENTION])}) if o.run_id=='fault' else o for o in out]
    value=score(out,labels)['results']['triage-rca']
    assert value['end_to_end_top1']==value['end_to_end_top2']
    assert render(out,labels)==render(list(reversed(out)),list(reversed(labels)))
    assert 'not research performance' in render(out,labels)


def test_no_incident_and_abstention_get_no_fault_credit(case):
    out,labels=predictions(case)
    for status in ('no_incident','insufficient_evidence'):
        value=deepcopy(case[3]);value['status']=status
        for obs in value['observations']:
            for citation in obs['citations']:citation['run_id']='fault'
        response=RCAResponse.model_validate_json(json.dumps(value))
        altered=[o.model_copy(update={'response':response}) if o.run_id=='fault' else o for o in out]
        metrics=score(altered,labels)['results']['full-log']
        assert metrics['end_to_end_top1']['numerator']==0
        assert metrics['conditional_top1']['denominator']==0


def test_original_source_binding(case):
    selection=case[1]
    altered=selection.model_copy(update={'report':selection.report.model_copy(update={'diagnostic_sha256':{}})})
    with pytest.raises(ValueError,match='fingerprints'):run(case,selected=altered)
    payload=selection.payloads[0]; item=payload.evidence[0]
    changed=item.model_copy(update={'record':item.record.model_copy(update={'message':'changed'})})
    altered=selection.model_copy(update={'payloads':(payload.model_copy(update={'evidence':(changed,*payload.evidence[1:])}),*selection.payloads[1:])})
    with pytest.raises(ValueError,match='original records'):run(case,selected=altered)


def test_cost_schedule_unknown_cache_and_failed_usage():
    from .scoring import estimate_cost
    out=Outcome(run_id='x',variant='full-log',status='processing_failure',attempts=(dict(outcome=dict(usage=dict(input_tokens=100,output_tokens=50,cached_input_tokens=20))),))
    rates=dict(input_usd_per_million=2.,output_usd_per_million=4.,cached_input_usd_per_million=1.,price_reference='synthetic arithmetic fixture, not real prices')
    assert estimate_cost([out],**rates)['estimated_cost_usd']==.00038
    unknown=out.model_copy(update={'attempts':(dict(outcome=dict(usage=dict(input_tokens=100,output_tokens=50))),)})
    assert estimate_cost([unknown],**rates)['estimated_cost_usd'] is None
    with pytest.raises(ValueError):estimate_cost([out],**{**rates,'input_usd_per_million':float('nan')})


def test_saved_outcome_rejects_other_run_citations(case):
    with pytest.raises(ValueError,match='another run'):
        Outcome(run_id='other-run',variant='full-log',status='validated',response=diagnosis(case,[Category.LOCK_CONTENTION]))
