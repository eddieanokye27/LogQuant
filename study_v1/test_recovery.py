"""Mocked recovery only. No retained research predictions are regenerated."""
import asyncio,json
from copy import deepcopy
from pathlib import Path
import httpx2
import pytest
from logquant.agents.contracts import ExecutionBudget
from logquant.agents.provider import MODEL,OpenAIAdapter,ConservativeCounter
from logquant.agents.transport_mock import MockHTTP,HTTPEvent
from logquant.agents.validation import prepare_evidence
from logquant.agents.prompts import build_request
from evaluation_suite.runners import direct_request
from study_v1 import qualify,recover
from study_v1.citation_repair import feedback,graph_builder,graph_execution,enhance
from study_v1.budget import ledger_summary
from study_v1.test_live_safety import sample


def setup_original(sample,tmp_path,monkeypatch):
    data,selection,triage,rca,ledger=sample
    handler=MockHTTP({'rca':(HTTPEvent(output=json.dumps(rca)),HTTPEvent(output='not JSON'),HTTPEvent(output='not JSON'))})
    monkeypatch.setattr(qualify,'OpenAIAdapter',lambda **kw:OpenAIAdapter(model=MODEL,api_key='mock',transport=httpx2.MockTransport(handler)))
    original=tmp_path/'original';asyncio.run(qualify.run(original,True));assert len(handler.calls)==3
    monkeypatch.setattr(recover,'ORIGINAL',original);monkeypatch.setattr(recover,'OUTPUT',tmp_path/'recovery');monkeypatch.setattr(recover,'LEDGER',ledger)
    monkeypatch.setattr(recover,'load_data',lambda:data)
    monkeypatch.setattr(recover,'saved_inputs',lambda data:('severity-fraction-v1',{data[0]['run_id']:selection},{'synthetic':'hash'}))
    return original,{str(p):p.read_bytes() for p in [*original.glob('*.json'),*ledger.glob('*.json')]}


def test_exact_feedback_and_only_repair_changed(sample):
    _,selection,triage,rca,_=sample
    evidence=prepare_evidence(selection.payloads[0],selection.report.bundles[0]);counter=ConservativeCounter(MODEL);budget=ExecutionBudget()
    bad=deepcopy(rca);bad['observations'][0]['citations'][0]['line_id']='application.jsonl:999'
    raw=json.dumps(bad);errors=('RCAResponse.observations[0].citations[0]: citation is not retained',)
    value=feedback(evidence,raw,errors)
    assert value['rejected_citations']==[dict(response_path='$.observations[0].citations[0]',run_id=evidence.payload.run_id,line_id='application.jsonl:999')]
    assert value['retained_citation_allowlist']==[e.citation.model_dump(mode='json') for e in evidence.payload.evidence]
    assert value['previous_output']==raw and value['validation_errors']==list(errors)
    malformed=json.dumps({'citations':[{'run_id':['invalid'],'line_id':{}}]})
    assert feedback(evidence,malformed,errors)['rejected_citations'][0]['response_path']=='$.citations[0]'
    original=direct_request(evidence,budget,counter)
    assert direct_request(evidence,budget,counter,repair_feedback_factory=feedback)==original
    old=direct_request(evidence,budget,counter,raw,errors);new=direct_request(evidence,budget,counter,raw,errors,repair_feedback_factory=feedback)
    assert old.body.messages[:2]==new.body.messages[:2] and old.body.response_schema==new.body.response_schema
    assert old.max_output_tokens==new.max_output_tokens and old.timeout_seconds==new.timeout_seconds
    assert new.input_count>old.input_count
    # Existing graph code/global dependencies stay unchanged.
    from logquant.agents.workflow import execute
    saved=execute.__globals__['build_request'];bound=graph_execution()
    assert bound.__code__ is execute.__code__ and execute.__globals__['build_request'] is saved
    assert graph_builder('triage',evidence,budget,counter)==build_request('triage',evidence,budget,counter)


def test_six_call_recovery_preserves_A_and_original_ledger(sample,tmp_path,monkeypatch):
    original,snapshot=setup_original(sample,tmp_path,monkeypatch)
    _,selection,triage,rca,ledger=sample
    bad=deepcopy(rca);bad['observations'][0]['citations'][0]['line_id']='application.jsonl:999'
    bad_triage=deepcopy(triage);bad_triage['symptoms'][0]['citations'][0]['line_id']='application.jsonl:999'
    h=MockHTTP({'triage':(HTTPEvent(output=json.dumps(bad_triage)),HTTPEvent(output=json.dumps(triage))),
        'rca':(HTTPEvent(output=json.dumps(bad)),HTTPEvent(output=json.dumps(rca)),HTTPEvent(output='bad JSON'),HTTPEvent(output=json.dumps(rca)))})
    monkeypatch.setattr(recover,'OpenAIAdapter',lambda **kw:OpenAIAdapter(model=MODEL,api_key='mock',transport=httpx2.MockTransport(h)))
    assert asyncio.run(recover.run())=='recovery-structurally-validated'
    assert len(h.calls)==6 and not (recover.OUTPUT/'full-log.json').exists()
    done=json.loads((recover.OUTPUT/'completed.json').read_text())
    assert done['new_attempts']==6 and done['recovery_gross_reservation_usd']=='1.855296'
    assert done['semantic_qualification']=='pending' and not done['human_review_completed']
    assert all(Path(p).read_bytes()==data for p,data in snapshot.items())
    assert ledger_summary(ledger)['reserved_or_completed_calls']==9
    for call in h.calls:
        messages=call['body']['messages']
        if len(messages)==3:
            f=json.loads(messages[2]['content'])['repair_feedback']
            assert f['retained_citation_allowlist'] and 'remove unsupported claims' in f['instruction'].lower()
    monkeypatch.setattr(recover,'OUTPUT',tmp_path/'different-name')
    with pytest.raises(FileExistsError):asyncio.run(recover.run())
    assert len(h.calls)==6


@pytest.mark.parametrize('outcomes,expected_calls',[('terminal',1),('exhausted',2)])
def test_recovery_stops_before_C(sample,tmp_path,monkeypatch,outcomes,expected_calls):
    setup_original(sample,tmp_path,monkeypatch)
    h=MockHTTP({'rca':(HTTPEvent(status='refusal'),) if outcomes=='terminal' else (HTTPEvent(output='bad'),HTTPEvent(output='bad'))})
    monkeypatch.setattr(recover,'OpenAIAdapter',lambda **kw:OpenAIAdapter(model=MODEL,api_key='mock',transport=httpx2.MockTransport(h)))
    assert asyncio.run(recover.run())=='stopped'
    assert len(h.calls)==expected_calls and not (recover.OUTPUT/'triage-rca.json').exists()
    assert not (recover.OUTPUT/'completed.json').exists()


def test_missing_credential_consumes_no_recovery_claim(tmp_path,monkeypatch):
    monkeypatch.setattr(recover,'OUTPUT',tmp_path/'out');monkeypatch.setattr(recover,'LEDGER',tmp_path/'ledger')
    monkeypatch.delenv('OPENAI_API_KEY',raising=False)
    with pytest.raises(ValueError,match='unavailable'):asyncio.run(recover.run())
    assert not recover.OUTPUT.exists() and not (recover.LEDGER/recover.CLAIM).exists()

def test_gross_reservation_and_variant_caps(tmp_path):
    from types import SimpleNamespace
    from logquant.agents.provider import ProviderOutcome
    class Adapter:
        model=MODEL
        def __init__(self):self.calls=0
        async def generate(self,*args):self.calls+=1;return ProviderOutcome(status='timeout')
    a=Adapter();wrapper=recover.RecoveryAdapter(a,tmp_path)
    req=SimpleNamespace(stage='rca',max_output_tokens=2048,repair=False)
    for i in range(2):asyncio.run(wrapper.generate(req,f'b-{i}'))
    with pytest.raises(ValueError):asyncio.run(wrapper.generate(req,'b-extra'))
    wrapper.variant='triage-rca'
    for i in range(4):asyncio.run(wrapper.generate(req,f'c-{i}'))
    with pytest.raises(ValueError):asyncio.run(wrapper.generate(req,'c-extra'))
    assert a.calls==6 and str(wrapper.gross)=='1.855296'


def test_allowlist_repair_overflow_rejected_without_truncation(sample):
    _,selection,_,rca,_=sample
    evidence=prepare_evidence(selection.payloads[0],selection.report.bundles[0]);counter=ConservativeCounter(MODEL)
    raw=json.dumps(rca);errors=('test invalid citation',)
    old=direct_request(evidence,ExecutionBudget(),counter,raw,errors)
    budget=ExecutionBudget(max_input_tokens=old.input_count)
    with pytest.raises(ValueError,match='cannot fit'):
        direct_request(evidence,budget,counter,raw,errors,repair_feedback_factory=feedback)
