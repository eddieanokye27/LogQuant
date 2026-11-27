"""Host/mounted orchestration tests with synthetic engine and power readings."""
import asyncio
import json
from pathlib import Path
import sys
from types import ModuleType
import pytest
from scripts import option_one_collector as collector
from study_v1 import option_one,option_one_held_out


@pytest.mark.parametrize('failure',[None,'invalid','incomplete','export'])
def test_collection_stop_preserves_counter_and_never_reads_deferred(tmp_path,monkeypatch,failure):
    parent=json.loads((option_one.ROOT/'logquant-fixture/plans/research.json').read_bytes())
    _,_,selection=option_one.load_protocol();monkeypatch.chdir(tmp_path)
    for name,value in [('plans/research.json',parent),('option-one-selection.json',selection),('environment.lock.json',{'synthetic':True}),
        ('research-runs/'+collector.PREDECESSOR+'/manifest.json',{'plan_sha256':collector.PARENT,'status':'stage_complete','pending_slot_ids':[r['slot_id'] for r in parent['runs'] if r['split']=='test'],'attempts':[]})]:
        p=tmp_path/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(value))
    calls=[]
    async def experiment(config,root):
        calls.append(config)
        if len(calls)==2 and failure=='incomplete':raise asyncio.CancelledError()
        rid=f'{len(calls):032x}';directory=root/rid;directory.mkdir()
        return directory,{'run_id':rid,'valid':not (len(calls)==2 and failure=='invalid'),'invalidity_reasons':['synthetic invalid'] if len(calls)==2 and failure=='invalid' else []}
    def save(path,value):Path(path).write_text(json.dumps(value))
    def audit(directory,row,environment):
        if len(calls)==2 and failure=='export':raise ValueError('synthetic export mismatch')
        return {'collector_ranges':{'synthetic':len(calls)},'slot_id':row['slot_id']}
    for name,attrs in {'fixture.core':{'Config':lambda **v:v,'save':save},'fixture.runner':{'experiment':experiment},
        'fixture.collectors':{'verify_nonoverlap':lambda ranges:None},'fixture.plans':{'validate_plan':lambda p:None}}.items():
        module=ModuleType(name);module.__dict__.update(attrs);monkeypatch.setitem(sys.modules,name,module)
    monkeypatch.setattr(collector,'audit_run',audit)
    if failure:
        with pytest.raises(BaseException):asyncio.run(collector.collect())
    else:asyncio.run(collector.collect())
    manifest=json.loads((tmp_path/collector.COLLECTION/'manifest.json').read_bytes())
    assert len(calls)==(2 if failure else 8)
    assert all(a['attempt']==a['cumulative_attempt']==1 for a in manifest['attempts'])
    assert [a['slot_id'] for a in manifest['attempts']]==[r['slot_id'] for r in selection['selected_slots']][:len(calls)]
    assert manifest['deferred_slot_ids']==[r['slot_id'] for r in selection['deferred_slots']]
    assert manifest['status']==('stopped' if failure else 'selected_stage_complete')
    if failure:
        assert (tmp_path/collector.COLLECTION/'stopped.json').exists()
        assert len(manifest['accepted_run_ids'])==1
    else:assert len(manifest['accepted_run_ids'])==8 and not manifest['pending_slot_ids']
    with pytest.raises(FileExistsError):asyncio.run(collector.collect())
    assert len(calls)==(2 if failure else 8)


def test_execution_context_power_disagreement_prevents_docker(tmp_path,monkeypatch):
    from scripts import research_campaign
    monkeypatch.setattr(research_campaign,'check_frozen',lambda root:None)
    values=iter([{'power':"'AC Power'",'lid':'open','caffeinate_available':True},
        {'power':"'Battery Power'",'lid':'open','caffeinate_available':True}])
    monkeypatch.setattr(research_campaign,'power_snapshot',lambda:next(values))
    monkeypatch.setattr(option_one_held_out.subprocess,'check_output',lambda *a,**kw:pytest.fail('No Docker when power conflicts'))
    with pytest.raises(ValueError,match='execution-context|Execution-context'):
        option_one_held_out.collect(tmp_path,{})
    saved=json.loads((tmp_path/'power-execution-context.json').read_bytes())
    assert saved['first']['power']!=saved['second']['power']


def test_export_audit_on_existing_authorized_development_only(monkeypatch):
    """Read-only audit, no workload execution. Host lacks the fixture DB driver.

    Load only two pure frozen diagnostic-check definitions for this test, avoiding
    the runner's database imports. Production imports them normally in the frozen
    harness, where its pinned driver exists. No test observation is opened.
    """
    import ast,hashlib
    from scripts.research_campaign import check_frozen
    root=option_one.ROOT;fixture=root/'logquant-fixture';check_frozen(root)
    monkeypatch.syspath_prepend(str(fixture));monkeypatch.chdir(fixture)
    from fixture.core import CATEGORIES
    tree=ast.parse((fixture/'fixture/runner.py').read_bytes())
    definitions=ast.Module(body=[n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in ('audit','verify_evidence')],type_ignores=[])
    assert len(definitions.body)==2
    namespace={'json':json,'CATEGORIES':CATEGORIES};exec(compile(definitions,'frozen-pure-checks','exec'),namespace)
    pure=ModuleType('fixture.runner');pure.audit=namespace['audit'];pure.verify_evidence=namespace['verify_evidence']
    monkeypatch.setitem(sys.modules,'fixture.runner',pure)
    plan=json.loads((fixture/'plans/research.json').read_bytes())
    collection=fixture/'research-runs'/collector.PREDECESSOR
    # Exact approved manifest, no glob or access to pending test assignments.
    manifest=json.loads((collection/'manifest.json').read_bytes())
    slots={r['slot_id']:r for r in plan['runs']}
    ids=['s007','s008','s009','s010','s013','s018'];before={};reports=[]
    env=json.loads((fixture/'environment.lock.json').read_bytes())
    for slot in ids:
        attempt=next(a for a in manifest['attempts'] if a['slot_id']==slot and a['status']=='valid')
        directory=collection/attempt['run_id']
        for filename in ('application.jsonl','postgresql.jsonl'):
            p=directory/'diagnostic'/filename;before[p]=hashlib.sha256(p.read_bytes()).hexdigest()
        reports.append(collector.audit_run(directory,slots[slot],env))
    assert len(reports)==6 and all(r['status']=='passed' for r in reports)
    assert all(hashlib.sha256(p.read_bytes()).hexdigest()==h for p,h in before.items())
