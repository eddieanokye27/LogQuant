"""Synthetic launch admission only. No Docker, provider or test observations."""
import asyncio,json
from pathlib import Path
import pytest
from study_v1 import final_recovery as recovery
from study_v1.budget import exclusive


@pytest.fixture
def local(tmp_path,monkeypatch):
    root=tmp_path;test=root/'prior';test.mkdir();prep=root/'prep';prep.mkdir();ledger=root/'ledger';ledger.mkdir()
    output=root/'recovery';freeze=root/'freeze.json';freeze.write_text('{}');(prep/'proposal.json').write_text('{}')
    p={'fixed':'settings'};b={'test_maximum_calls':91,'test_reservation_usd':'29.216928'}
    monkeypatch.setattr(recovery,'ROOT',root);monkeypatch.setattr(recovery,'TEST',test);monkeypatch.setattr(recovery,'PREP',prep)
    monkeypatch.setattr(recovery,'LEDGER',ledger);monkeypatch.setattr(recovery,'CLAIM',ledger/'recovery-claim.json')
    monkeypatch.setattr(recovery,'OUTPUT',output);monkeypatch.setattr(recovery,'FREEZE',freeze)
    monkeypatch.setattr(recovery,'COLLECTION',root/'never-collected');monkeypatch.setattr(recovery,'SEAL_SHA',recovery.sha(freeze))
    monkeypatch.setattr(recovery,'require_final',lambda:(p,{},b));monkeypatch.setenv('OPENAI_API_KEY','mock-only')
    h=recovery.sha(prep/'proposal.json')
    exclusive(test/'stopped.json',{'status':'stopped','protocol':recovery.PROTOCOL,'phase':'test',
      'new_calls':0,'outcomes':0,'gross_reservation_usd':'0','proposal_sha256':h})
    exclusive(ledger/'final-study-v1-test-claim.json',{'phase':'test','proposal_sha256':h})
    exclusive(test/'power-execution-context.json',{'first':{'power':"'Battery Power'"},'second':{'power':"'Battery Power'"}})
    return p,b


def test_links_predecessor_and_refuses_foreign_seal(local,monkeypatch):
    p,b,links=recovery.admit();assert len(links)==3 and not recovery.OUTPUT.exists()
    monkeypatch.setattr(recovery,'SEAL_SHA','foreign')
    with pytest.raises(ValueError,match='seal'):recovery.admit()


@pytest.mark.parametrize('change',['calls','outcomes','collected','generation','command'])
def test_any_previous_experiment_activity_rejects_recovery(local,change):
    f=recovery.TEST/'stopped.json';s=json.loads(f.read_bytes())
    if change in ('calls','outcomes'):s['new_calls' if change=='calls' else 'outcomes']=1;f.write_text(json.dumps(s))
    elif change=='collected':recovery.COLLECTION.mkdir()
    else:(recovery.TEST/('generation-001.json' if change=='generation' else 'collection-command.json')).write_text('{}')
    with pytest.raises(ValueError):recovery.admit()
    assert not recovery.OUTPUT.exists()


def test_readiness_failure_is_preserved_and_cannot_repeat(local,monkeypatch):
    before=(recovery.LEDGER/'final-study-v1-test-claim.json').read_bytes()
    def fail(output):raise ValueError('Execution-context AC/open-lid/awake preflight failed')
    monkeypatch.setattr(recovery,'preflight',fail)
    monkeypatch.setattr(recovery.original,'run',lambda *a,**k:pytest.fail('No collection/provider on failed preflight'))
    result=asyncio.run(recovery.run(authorize_live=True))
    assert result['status']=='preflight_failed' and result['new_calls']==result['collection_attempts']==0
    assert (recovery.OUTPUT/'recovery.json').exists() and not recovery.CLAIM.exists()
    assert (recovery.LEDGER/'final-study-v1-test-claim.json').read_bytes()==before
    with pytest.raises(FileExistsError):asyncio.run(recovery.run(authorize_live=True))


async def pretend_frozen_run(phase,*,authorize_live=False):
    p,b,output,claim=phase_gate(phase)
    if not authorize_live:raise ValueError('Authorization absent')
    exclusive(claim,{'fixed':p})
    return {'status':'completed','new_calls':0,'outcomes':39,'mode':'synthetic-only'}


def test_reuses_frozen_bytecode_with_only_linked_admission(local,monkeypatch):
    before=(recovery.LEDGER/'final-study-v1-test-claim.json').read_bytes()
    monkeypatch.setattr(recovery,'preflight',lambda output:None)
    monkeypatch.setattr(recovery.original,'run',pretend_frozen_run)
    result=asyncio.run(recovery.run(authorize_live=True))
    assert result['status']=='completed' and recovery.CLAIM.exists()
    assert (recovery.LEDGER/'final-study-v1-test-claim.json').read_bytes()==before
    assert json.loads((recovery.OUTPUT/'recovery.json').read_bytes())['new_experiment_allowance'] is False
    assert (recovery.OUTPUT/'recovery-result.json').exists()
    with pytest.raises(FileExistsError):recovery.admit()


def test_no_authorization_or_missing_key_never_collects(local,monkeypatch):
    with pytest.raises(ValueError,match='authorization'):asyncio.run(recovery.run())
    monkeypatch.delenv('OPENAI_API_KEY',raising=False)
    result=asyncio.run(recovery.run(authorize_live=True))
    assert result['status']=='preflight_failed' and result['reason']=='Secure process credential unavailable'
    assert not recovery.CLAIM.exists() and not recovery.COLLECTION.exists()


@pytest.mark.parametrize('bad',['battery','closed','awake',None])
def test_actual_preflight_power_and_frozen_image_checks(local,monkeypatch,bad):
    from scripts import research_campaign
    recovery.OUTPUT.mkdir()
    monkeypatch.setattr(research_campaign,'check_frozen',lambda root:None)
    state={'power':"Now drawing from 'AC Power'",'lid':'open','caffeinate_available':True}
    if bad=='battery':state['power']="Now drawing from 'Battery Power'"
    if bad=='closed':state['lid']='closed'
    if bad=='awake':state['caffeinate_available']=False
    samples=[]
    def sample():samples.append(1);return state.copy()
    monkeypatch.setattr(research_campaign,'power_snapshot',sample)
    fixture=recovery.ROOT/'logquant-fixture';fixture.mkdir()
    images={s:{'id':'sha-'+s,'reference':'ref-'+s} for s in ('db','app','harness')}
    (fixture/'environment.lock.json').write_text(json.dumps({'images':images}))
    commands=[]
    def output(command,**kw):
        commands.append(command)
        assert bad is None,'Docker should not be reached on failed power/awake'
        if command[:3]==['docker','image','inspect']:return command[-1]+'\n'
        return '\n'.join(x['reference'] for x in images.values())
    monkeypatch.setattr(recovery.subprocess,'check_output',output)
    if bad:
        with pytest.raises(ValueError,match='AC/open-lid/awake'):recovery.preflight(recovery.OUTPUT)
        assert not commands
    else:
        recovery.preflight(recovery.OUTPUT)
        assert len(commands)==4 and (recovery.OUTPUT/'frozen-image-preflight.json').exists()
    assert len(samples)==2 and (recovery.OUTPUT/'recovery-power-execution-context.json').exists()
    assert 'mock-only' not in ''.join(p.read_text() for p in recovery.OUTPUT.glob('*.json'))
