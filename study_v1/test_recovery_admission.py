"""Synthetic/mocked admission fixtures; real research is never fitted or executed."""
import asyncio,hashlib,json,shutil
from pathlib import Path
import httpx2
import pytest
from logquant.agents.provider import MODEL,OpenAIAdapter
from logquant.agents.transport_mock import MockHTTP,HTTPEvent
from study_v1 import recover,development,live_checks,recovery_admission
from study_v1.budget import ledger_summary
from study_v1.live_checks import SMOKE_RUN,read_config
from study_v1.test_live_safety import sample
from study_v1.test_recovery import setup_original


def dump(p,value):p.write_text(json.dumps(value))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()

@pytest.fixture
def staged(sample,tmp_path,monkeypatch):
    original,_=setup_original(sample,tmp_path,monkeypatch)
    data,selection,triage,rca,ledger=sample
    h=MockHTTP({'triage':(HTTPEvent(output=json.dumps(triage)),),'rca':tuple(HTTPEvent(output=json.dumps(rca)) for _ in range(2))})
    monkeypatch.setattr(recover,'OpenAIAdapter',lambda **kw:OpenAIAdapter(model=MODEL,api_key='mock',transport=httpx2.MockTransport(h)))
    asyncio.run(recover.run());assert len(h.calls)==3
    root=tmp_path/'staged';s=root/recovery_admission.ORIGINAL;r=root/recovery_admission.RECOVERY;l=root/recovery_admission.LEDGER
    shutil.copytree(original,s);shutil.copytree(recover.OUTPUT,r);shutil.copytree(ledger,l)
    oc=json.loads((l/'smoke-claim.json').read_text());oc['output']=str(s.resolve());dump(l/'smoke-claim.json',oc)
    start=json.loads((r/'started.json').read_text());start['predecessor']=str(s)
    start['predecessor_sha256']={n:sha((l if n=='smoke-claim.json' else s)/n) for n in start['predecessor_sha256']}
    dump(r/'started.json',start)
    claim=json.loads((l/recover.CLAIM).read_text());claim['output']=str(r.resolve());claim['predecessor_sha256']=start['predecessor_sha256'];dump(l/recover.CLAIM,claim)
    assessment=root/'docs/validation/assessment.json';assessment.parent.mkdir(parents=True)
    raw={'A':json.loads((s/'full-log.json').read_text()),'B':json.loads((r/'evidence-only.json').read_text()),'C':json.loads((r/'triage-rca.json').read_text())}
    review={'schema_version':2,'kind':'initial-semantic-check','status':'pass','reviewer':'synthetic fixture, not real review','reviewed_at':'2026-11-18',
        'findings':['mock wiring only'],'blinded_human_review_completed':False,'human_ratings_completed':0,
        'source_sha256':{str(p.relative_to(root)):sha(p) for folder in (s,r,l) for p in folder.glob('*.json')},
        'shared_ledger':ledger_summary(l),'response_raw_text_sha256':{label:[{'stage':a['stage'],'attempt':a['number'],'sha256':hashlib.sha256(a['outcome']['raw_output'].encode()).hexdigest()} for a in v['attempts']] for label,v in raw.items()}}
    dump(assessment,review)
    data[0]['category']=None
    return dict(root=root,s=s,r=r,l=l,assessment=assessment,data=data,selections={SMOKE_RUN:selection},hashes={'synthetic':'hash'})


def admit(x):
    config,budget=read_config()
    return recovery_admission.admit(x['s'],x['r'],x['assessment'],x['data'],x['selections'],x['hashes'],budget,config,root=x['root'])


def resign(x):
    v=json.loads(x['assessment'].read_text())
    v['source_sha256']={str(p.relative_to(x['root'])):sha(p) for folder in (x['s'],x['r'],x['l']) for p in folder.glob('*.json')}
    dump(x['assessment'],v)


def test_admission_and_zero_new_s007_calls(staged,tmp_path,monkeypatch):
    x=staged;reuse,receipt=admit(x)
    assert set(reuse)=={'full-log','evidence-only','triage-rca'}
    assert receipt['accepted_attempts']==4 and len(receipt['prior_failed_attempts'])==2
    before={str(p):p.read_bytes() for folder in (x['s'],x['r'],x['l']) for p in folder.glob('*.json')}
    monkeypatch.setattr(recovery_admission,'ROOT',x['root'])
    monkeypatch.setattr(development,'load_data',lambda:x['data'])
    monkeypatch.setattr(development,'saved_inputs',lambda data:('severity-fraction-v1',x['selections'],x['hashes']))
    for module in (development,live_checks):monkeypatch.setattr(module,'LEDGER',x['l'])
    monkeypatch.setattr(development,'OpenAIAdapter',lambda **kw:pytest.fail('Reused s007 must construct no provider'))
    output=tmp_path/'development'
    dry=asyncio.run(development.run(output,x['s'],x['assessment'],recovery=x['r'],check_only=True))
    assert dry['eligible'] and dry['s007_generation_calls']==dry['maximum_additional_calls']==0
    assert not output.exists() and not (x['l']/'development-claim.json').exists()
    asyncio.run(development.run(output,x['s'],x['assessment'],recovery=x['r']))
    done=json.loads((output/'completed.json').read_text());assert done['new_generation_attempts']==0 and done['reused_smoke_attempts']==4
    for variant in reuse:
        saved=json.loads((output/SMOKE_RUN/f'{variant}.json').read_text())
        assert saved['response']==reuse[variant]['response'] and saved['attempts']==reuse[variant]['attempts']
    history=json.loads((output/'qualification-history-evaluation-only.json').read_text());assert len(history['prior_failed_attempts'])==2
    assert ledger_summary(x['l'])['reserved_or_completed_calls']==6
    assert all(Path(p).read_bytes()==b for p,b in before.items())
    assert not (x['s']/'completed.json').exists()
    with pytest.raises(FileExistsError):asyncio.run(development.run(tmp_path/'alternative',x['s'],x['assessment'],recovery=x['r']))


@pytest.mark.parametrize('field,value',[('status','pending'),('findings',[]),('blinded_human_review_completed',True),('human_ratings_completed',1)])
def test_unqualified_semantic_assessment_rejected(staged,field,value):
    x=staged;v=json.loads(x['assessment'].read_text());v[field]=value;dump(x['assessment'],v)
    with pytest.raises(ValueError):admit(x)


@pytest.mark.parametrize('mutation',['Ahash','responsehash','evidence','run','original-claim','recovery-claim','incomplete','callcount','ledger','missing-history-binding','fake-original-completion'])
def test_mismatches_rejected(staged,mutation):
    x=staged
    if mutation=='Ahash':
        p=x['r']/'completed.json';v=json.loads(p.read_text());v['reuse_A_sha256']='wrong';dump(p,v);resign(x)
    elif mutation=='responsehash':
        v=json.loads(x['assessment'].read_text());v['response_raw_text_sha256']['B'][0]['sha256']='wrong';dump(x['assessment'],v)
    elif mutation in ('evidence','run'):
        p=x['r']/'evidence-only.json';v=json.loads(p.read_text());v['evidence_sha256' if mutation=='evidence' else 'run_id']='wrong';dump(p,v);resign(x)
    elif mutation in ('original-claim','recovery-claim'):
        p=x['l']/('smoke-claim.json' if mutation=='original-claim' else recover.CLAIM);v=json.loads(p.read_text());v['output']='wrong';dump(p,v);resign(x)
    elif mutation=='incomplete':(x['r']/'completed.json').unlink()
    elif mutation=='callcount':
        p=x['r']/'completed.json';v=json.loads(p.read_text());v['new_attempts']=4;dump(p,v);resign(x)
    elif mutation=='ledger':
        p=next(x['l'].glob('outcome-*.json'));v=json.loads(p.read_text());v['usage']['input_tokens']=10;dump(p,v);resign(x)
    elif mutation=='missing-history-binding':
        v=json.loads(x['assessment'].read_text());v['source_sha256'].pop(str((x['s']/'evidence-only.json').relative_to(x['root'])));dump(x['assessment'],v)
    else:dump(x['s']/'completed.json',{'status':'smoke-completed'})
    with pytest.raises((ValueError,OSError)):admit(x)


def test_held_out_reference_rejected_before_read(staged):
    x=staged;v=json.loads(x['assessment'].read_text());v['source_sha256']['results/held-out/never-open.json']='unknown';dump(x['assessment'],v)
    with pytest.raises(ValueError,match='outside permitted'):admit(x)

def test_unknown_later_usage_counts_before_new_admission(staged,tmp_path,monkeypatch):
    from study_v1.budget import exclusive
    import study_v1.development_bounds as bounds
    x=staged
    exclusive(x['l']/'reservation-later.json',{'client_request_id':'later','reserved_usd':'17'})
    monkeypatch.setattr(recovery_admission,'ROOT',x['root'])
    monkeypatch.setattr(development,'load_data',lambda:x['data'])
    monkeypatch.setattr(development,'saved_inputs',lambda data:('severity-fraction-v1',x['selections'],x['hashes']))
    for module in (development,live_checks):monkeypatch.setattr(module,'LEDGER',x['l'])
    monkeypatch.setattr(bounds,'plan',lambda *args:{'rows':[],'maximum_additional_calls':58,'maximum_gross_reservation_usd':'17.934528'})
    monkeypatch.setattr(development,'OpenAIAdapter',lambda **kw:pytest.fail('No provider allowed'))
    with pytest.raises(ValueError,match='Insufficient task budget'):
        asyncio.run(development.run(tmp_path/'never',x['s'],x['assessment'],recovery=x['r'],check_only=True))
    assert not (tmp_path/'never').exists() and not (x['l']/'development-claim.json').exists()
