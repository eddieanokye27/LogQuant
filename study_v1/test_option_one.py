"""Prospective Option 1 tests; no held-out observations or real provider calls."""
import asyncio
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
from types import SimpleNamespace
import httpx2
import pytest

from study_v1 import option_one,option_one_held_out,option_one_freeze,development,development_bounds,live_checks,recovery_admission
from study_v1.test_live_safety import sample
from study_v1.test_recovery_admission import staged
from logquant.agents.provider import MODEL,ConservativeCounter,OpenAIAdapter
from logquant.agents.transport_mock import MockHTTP,HTTPEvent
from logquant.agents.workflow import execute
from evaluation_suite.runners import direct
from study_v1.budget import ledger_summary
from scripts.option_one_collector import validate_selection


def test_exact_prospective_manifest_only_subset():
    config,budget,selection=option_one.load_protocol()
    assert budget.max_repair_attempts==0 and config['phase_limits']=={'development':29,'test':32}
    assert [r['slot_id'] for r in selection['selected_slots']]==['s020','s021','s024','s025','s026','s031','s034','s036']
    assert len(selection['deferred_slots'])==15 and all(r['config']['category'] is not None for r in selection['deferred_slots'])
    assert {r['config']['category'] for r in selection['selected_slots'] if r['config']['category']}=={
        'Database unavailable','Database lock contention','Application exception','Invalid database credentials','Database permission denied'}


@pytest.mark.parametrize('mutate',['budget','model','subset','deferred','parent','denominators'])
def test_protocol_rejects_conflicts(tmp_path,monkeypatch,mutate):
    root=option_one.ROOT
    for name in (option_one.CONFIG,option_one.SELECTION,'logquant-fixture/plans/research.json'):
        target=tmp_path/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes((root/name).read_bytes())
    p=tmp_path/(option_one.CONFIG if mutate in ('budget','model') else option_one.SELECTION)
    v=json.loads(p.read_bytes())
    if mutate=='budget':v['budget']['max_repair_attempts']=1
    elif mutate=='model':v['model']='substitute'
    elif mutate=='subset':v['selected_slots'][0]['slot_id']='s022'
    elif mutate=='deferred':v['deferred_slots'].pop()
    elif mutate=='parent':v['parent_plan_sha256']='wrong'
    else:v['denominators']['test']['faulty']=20
    p.write_text(json.dumps(v));monkeypatch.setattr(option_one,'ROOT',tmp_path)
    with pytest.raises(ValueError):option_one.load_protocol()


def test_combined_budget_preserves_all_previous_charges_and_unknowns():
    funds={'accounted_usd':'0.51498450','remaining_usd':'19.48501550'}
    value=option_one.budget_admission(funds)
    assert value['maximum_additional_calls']==61
    assert Decimal(value['maximum_additional_reservation_usd'])==Decimal('18.862176')
    assert Decimal(value['maximum_total_usd'])==Decimal('19.37716050')
    with pytest.raises(ValueError,match='AND reduced held-out'):
        option_one.budget_admission({'accounted_usd':'1.44263250','remaining_usd':'18.55736750','unknown_or_pending_calls':3})


def test_bounds_follow_zero_repair_budget(sample,monkeypatch):
    data,selection,*_=sample
    monkeypatch.setattr(development_bounds,'SMOKE_RUN','not-this-run')
    counter=ConservativeCounter(MODEL);_,budget,_=option_one.load_protocol()
    p=development_bounds.plan(data,{data[0]['run_id']:selection},budget,counter)
    assert p['maximum_additional_calls']==4
    old=budget.model_copy(update={'max_repair_attempts':1})
    assert development_bounds.plan(data,{data[0]['run_id']:selection},old,counter)['maximum_additional_calls']==8


@pytest.mark.parametrize('invalid_stage',['direct','triage','rca'])
def test_invalid_outputs_are_failures_without_repairs(sample,invalid_stage):
    data,selection,triage,rca,_=sample;_,budget,_=option_one.load_protocol()
    evidence=development.evidence_for(data[0],selection,'evidence-only')
    events={'triage':(HTTPEvent(output=json.dumps(triage) if invalid_stage=='rca' else '{}'),),
        'rca':(HTTPEvent(output='{}'),)}
    h=MockHTTP(events);adapter=OpenAIAdapter(model=MODEL,api_key='mock-only',transport=httpx2.MockTransport(h))
    async def call():
        try:
            if invalid_stage=='direct':return await direct(evidence,budget,ConservativeCounter(MODEL),adapter)
            return await execute(evidence,budget,ConservativeCounter(MODEL),adapter,mode='live')
        finally:await adapter.close()
    result=asyncio.run(call())
    if invalid_stage=='direct':assert result[0] is None and len(result[1])==1
    else:assert result.status=='processing_failure' and result.rca is None and len(result.attempts)==(2 if invalid_stage=='rca' else 1)
    assert len(h.calls)==(2 if invalid_stage=='rca' else 1)
    for call in h.calls:
        body=call['body']
        assert len(body['messages'])==2
        assert 'repair_feedback' not in json.loads(body['messages'][1]['content'])


def test_reuse_rejects_second_attempts():
    values={v:{'attempts':[{'number':1,'validation_errors':[],'outcome':{'status':'completed'}} for _ in range(2 if v=='triage-rca' else 1)]} for v in ('full-log','evidence-only','triage-rca')}
    option_one.require_first_attempt_reuse(values)
    values['evidence-only']['attempts'][0]['number']=2
    with pytest.raises(ValueError,match='first-attempt'):option_one.require_first_attempt_reuse(values)


@pytest.mark.parametrize('status',['rate_limited','timeout','truncated','refusal','cancelled'])
def test_zero_repair_transport_failures_make_one_call(sample,status):
    data,selection,*_=sample;_,budget,_=option_one.load_protocol()
    evidence=development.evidence_for(data[0],selection,'evidence-only')
    h=MockHTTP({'rca':(HTTPEvent(status=status),)})
    adapter=OpenAIAdapter(model=MODEL,api_key='mock-only',transport=httpx2.MockTransport(h))
    async def call():
        try:return await direct(evidence,budget,ConservativeCounter(MODEL),adapter)
        finally:await adapter.close()
    response,attempts,_=asyncio.run(call())
    assert response is None and len(attempts)==len(h.calls)==1


def test_option_one_reuses_s007_with_zero_new_calls(staged,tmp_path,monkeypatch):
    x=staged;config,budget,selection=option_one.load_protocol()
    config=deepcopy(config);config['phase_limits']['development']=0 # synthetic single-run roster, not a research release
    monkeypatch.setattr(option_one,'load_protocol',lambda:(config,budget,selection));monkeypatch.setattr(option_one,'require_release',lambda:'mock-release')
    monkeypatch.setattr(recovery_admission,'ROOT',x['root'])
    monkeypatch.setattr(development,'load_data',lambda:x['data'])
    monkeypatch.setattr(development,'saved_inputs',lambda data:('severity-fraction-v1',x['selections'],x['hashes']))
    for module in (development,live_checks):monkeypatch.setattr(module,'LEDGER',x['l'])
    monkeypatch.setattr(development,'OpenAIAdapter',lambda **kw:pytest.fail('Zero new s007 calls'))
    out=tmp_path/'option-one-development'
    asyncio.run(development.run(out,x['s'],x['assessment'],recovery=x['r'],protocol='option-one-v1'))
    done=json.loads((out/'completed.json').read_bytes())
    assert done['new_generation_attempts']==0 and done['reused_smoke_attempts']==4
    assert ledger_summary(x['l'])['reserved_or_completed_calls']==6
    assert json.loads((out/'started.json').read_bytes())['config']['budget']['max_repair_attempts']==0


def test_held_out_is_inaccessible_before_freeze(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY','mock-only')
    def blocked():raise ValueError('Development incomplete')
    monkeypatch.setattr(option_one_held_out,'require',blocked)
    monkeypatch.setattr(option_one_held_out,'collect',lambda *a:pytest.fail('No collection before freeze'))
    monkeypatch.setattr(option_one_held_out,'load_selected',lambda *a:pytest.fail('No held-out load before freeze'))
    with pytest.raises(ValueError,match='Development incomplete'):asyncio.run(option_one_held_out.run(live=True))


def test_missing_credential_prevents_freeze_collection_or_provider(monkeypatch):
    monkeypatch.delenv('OPENAI_API_KEY',raising=False)
    monkeypatch.setattr(option_one_held_out,'preflight_gate',lambda:pytest.fail('No further preflight without credential'))
    with pytest.raises(ValueError,match='secure environment'):asyncio.run(option_one_held_out.run(live=True))


def test_collection_manifest_cannot_reset_test_history():
    root=option_one.ROOT;parent=json.loads((root/'logquant-fixture/plans/research.json').read_bytes());_,_,selection=option_one.load_protocol()
    predecessor={'plan_sha256':option_one.PARENT,'status':'stage_complete','pending_slot_ids':[r['slot_id'] for r in parent['runs'] if r['split']=='test'],'attempts':[{'split':'train'}]}
    assert len(validate_selection(parent,selection,predecessor))==8
    predecessor['attempts'].append({'split':'test'})
    with pytest.raises(ValueError,match='untouched'):validate_selection(parent,selection,predecessor)


@pytest.mark.parametrize('status',['pending','fail'])
def test_final_freeze_needs_hash_bound_initial_semantics(tmp_path,monkeypatch,status):
    monkeypatch.setattr(option_one_freeze,'ROOT',tmp_path)
    p=tmp_path/'docs/validation/review.json';p.parent.mkdir(parents=True)
    p.write_text(json.dumps({'kind':'initial-semantic-check','status':status,'reviewer':'mock','reviewed_at':'2026-11-18','findings':['mock'],'blinded_human_review_completed':False,'source_sha256':{}}))
    with pytest.raises(ValueError,match='initial semantic'):option_one_freeze.check_assessment(p,{})


def test_human_review_is_not_fabricated_by_amended_gate(tmp_path,monkeypatch):
    monkeypatch.setattr(option_one_freeze,'ROOT',tmp_path);p=tmp_path/'docs/validation/review.json';p.parent.mkdir(parents=True)
    value={'kind':'initial-semantic-check','status':'pass','reviewer':'AI initial inspection only','reviewed_at':'2026-11-18','findings':['limits retained'],'blinded_human_review_completed':False,'source_sha256':{'outcome':'exact'}}
    p.write_text(json.dumps(value));option_one_freeze.check_assessment(p,{'outcome':'exact'})
    with pytest.raises(ValueError,match='bind exact'):option_one_freeze.check_assessment(p,{'outcome':'different'})


def test_release_detects_source_change_and_forbidden_references(tmp_path,monkeypatch):
    import hashlib
    names=[option_one.CONFIG,option_one.SELECTION,'study_v1/development.py','study_v1/option_one.py']
    hashes={}
    for name in names:
        p=tmp_path/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text('{}' if name.endswith('.json') else '# mock source\n')
        hashes[name]=hashlib.sha256(p.read_bytes()).hexdigest()
    release=tmp_path/option_one.RELEASE;value={'status':'IMPLEMENTATION_FROZEN','protocol':'option-one-v1','sha256':hashes}
    release.write_text(json.dumps(value));monkeypatch.setattr(option_one,'ROOT',tmp_path);monkeypatch.setattr(option_one,'load_protocol',lambda:None)
    assert option_one.require_release()==hashlib.sha256(release.read_bytes()).hexdigest()
    (tmp_path/'study_v1/development.py').write_text('# changed\n')
    with pytest.raises(ValueError,match='source changed'):option_one.require_release()
    hashes['study_v1/development.py']=hashlib.sha256((tmp_path/'study_v1/development.py').read_bytes()).hexdigest()
    hashes['results/never-open-held-out.json']='wrong';release.write_text(json.dumps(value))
    with pytest.raises(ValueError,match='Unapproved release'):option_one.require_release()


def test_freeze_reads_strict_tuple_contracts_from_saved_json():
    raw={'run_id':'synthetic','variant':'full-log','status':'validated',
        'response':{'schema_version':1,'status':'insufficient_evidence','summary':'Synthetic only',
            'observations':[],'hypotheses':[],'uncertainties':['No support'],'evidence_limitations':['Mock']},
        'candidate_ids':[],'attempts':[]}
    value=option_one_freeze.parse_outcome(raw)
    assert value.response.hypotheses==() and value.candidate_ids==() and value.attempts==()


@pytest.mark.parametrize('collection_failure',[False,True])
def test_complete_synthetic_held_out_path_and_collection_stop(sample,tmp_path,monkeypatch,collection_failure):
    """Real adapter/graph/journal/scorer/blank worksheets; only logs are synthetic."""
    from logquant.evidence.contracts import EvidenceResult
    from logquant.agents.provider import Usage
    data,selected,*_=sample;_,budget,selection=option_one.load_protocol()
    selections={};runs=[]
    for row in selection['selected_slots']:
        rid='synthetic-option-one-'+row['slot_id']
        evidence=EvidenceResult.model_validate_json(selected.model_dump_json().replace(data[0]['run_id'],rid))
        from logquant.evidence import payload_bytes
        import hashlib
        audits=[]
        for payload,audit in zip(evidence.payloads,evidence.report.bundles):
            encoded=payload_bytes(payload)
            audits.append(audit.model_copy(update={'payload_bytes':len(encoded),'payload_sha256':hashlib.sha256(encoded).hexdigest()}))
        evidence=evidence.model_copy(update={'report':evidence.report.model_copy(update={'bundles':tuple(audits)})})
        if row['config']['category'] is None:
            # Preserve the no-candidate shape, rather than executing healthy B/C.
            # The selection object is used only by worksheets for full-log cases.
            evidence=SimpleNamespace(payloads=(),report=SimpleNamespace(bundles=()))
        selections[rid]=evidence
        runs.append({**data[0],'run_id':rid,'slot':row['slot_id'],'split':'test','category':row['config']['category']})
    rca={'schema_version':1,'status':'insufficient_evidence','summary':'Synthetic abstention only','observations':[],
        'hypotheses':[],'uncertainties':['Mock only'],'evidence_limitations':['Synthetic fixture']}
    triage={'schema_version':1,'symptoms':[],'affected_services':[],'timeline':[],'uncertainties':['Mock only'],'evidence_limitations':['Synthetic fixture']}
    usage=Usage(input_tokens=100,output_tokens=10,total_tokens=110)
    events=[HTTPEvent(output=json.dumps(rca),usage=usage) for _ in range(18)]
    events[1]=HTTPEvent(output='{}',usage=usage) # B invalid once; continue, no repair.
    h=MockHTTP({'rca':tuple(events),'triage':tuple(HTTPEvent(output=json.dumps(triage),usage=usage) for _ in range(5))})
    monkeypatch.setattr(option_one_held_out,'ROOT',tmp_path)
    ledger=tmp_path/'ledger';monkeypatch.setattr(option_one_held_out,'LEDGER',ledger)
    monkeypatch.setattr(live_checks,'LEDGER',ledger)
    monkeypatch.setattr(option_one_held_out,'preflight_gate',lambda:({},budget,selection,{'accounted_usd':'0','remaining_usd':'20'}))
    monkeypatch.setattr(option_one_held_out,'require_release',lambda:'mock-release')
    monkeypatch.setattr(option_one_held_out,'sha',lambda p:'mock-sha')
    def collect(*a):
        if collection_failure:raise ValueError('Synthetic invalid export: stop without replacements')
    monkeypatch.setattr(option_one_held_out,'collect',collect)
    monkeypatch.setattr(option_one_held_out,'load_selected',lambda *a:(runs,selections))
    monkeypatch.setattr(option_one_held_out,'OpenAIAdapter',lambda **kw:OpenAIAdapter(model=MODEL,api_key='mock-only',transport=httpx2.MockTransport(h)))
    label=tmp_path/'results/research-study-prepared-v1/component-label-policy.json';label.parent.mkdir(parents=True)
    label.write_text(json.dumps({'mapping':{r['config']['category']:'application' for r in selection['selected_slots'] if r['config']['category']}}))
    out=tmp_path/option_one.HELD_OUT
    if collection_failure:
        with pytest.raises(ValueError,match='Synthetic invalid'):asyncio.run(option_one_held_out.run(live=True))
        assert (out/'stopped.json').exists() and not (out/'completed.json').exists() and not h.calls
    else:
        asyncio.run(option_one_held_out.run(live=True))
        done=json.loads((out/'completed.json').read_bytes())
        assert done['outcomes']==24 and done['generation_requests']==23 and done['human_review_completed'] is False
        assert len(h.calls)==23 and ledger_summary(ledger)['reserved_or_completed_calls']==23
        failed=json.loads((out/runs[0]['run_id']/'evidence-only.json').read_bytes())
        assert failed['status']=='processing_failure' and len(failed['attempts'])==1
        assert done['denominators']['test']=={'faulty':5,'healthy':3}
        import csv
        rows=list(csv.DictReader((out/'human-review/worksheet.csv').open()))
        assert len(rows)==24 and all(not r['claim_support'] and not r['reviewer'] for r in rows)
        assert len(list((out/'human-review/packets').glob('*.json')))==24
