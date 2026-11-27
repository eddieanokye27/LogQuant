"""Evaluation-only selection gate. Never discovers data by directory traversal."""
from pathlib import Path
import hashlib,json
from datetime import datetime
from logquant.training.orchestration import metadata, CollectionMetadata, VerificationMetadata, Selection
from logquant.training.collections import require_completed_collection
from logquant.thresholds.orchestration import DevelopmentSelection,CATEGORIES
from logquant.features import prepare_directory
from logquant.ingestion import load_diagnostic_directory

ROOT=Path(__file__).resolve().parents[1]
INVENTORY=ROOT/'results/linear-tf-window-v2-comparison/demo-artifacts.json'
SELECTION=ROOT/'results/research-v4-01/analysis/selection'


def load_data():
    index=json.loads((ROOT/'demo/artifact-index.json').read_text())
    # Exact manifest fingerprint is already pinned by the saved-artifact demo.
    expected=index['manifest']['sha256']
    if hashlib.sha256(INVENTORY.read_bytes()).hexdigest()!=expected:raise ValueError('Approved inventory changed')
    inventory=json.loads(INVENTORY.read_text())
    allowed={r['run_id']:r for r in inventory['runs'] if r['split'] in ('train','development')}
    selections={}
    for split,filename,schema in [('train','training.json',Selection),('development','development.json',DevelopmentSelection)]:
        raw,h=metadata(SELECTION/filename);value=schema.model_validate(raw)
        if value.purpose!='research':raise ValueError('Not research selection')
        if len(value.runs)!=(6 if split=='train' else 13):raise ValueError('Unexpected selected count')
        if len({e.run_id for e in value.runs})!=len(value.runs):raise ValueError('Duplicate selection')
        if {e.run_id for e in value.runs}!={r for r,a in allowed.items() if a['split']==split}:raise ValueError('Selection differs from approved train/development inventory')
        selections[split]=(value,h)
    result=[];fingerprints=set();slots=set()
    campaign=ROOT/'logquant-fixture/research-runs/1455600cfeaf494bb5cf0d4c125959db'
    assignments,ah=metadata(campaign/'manifest.json')
    require_completed_collection(assignments,campaign,'research',metadata)
    collection=CollectionMetadata.model_validate(assignments)
    accepted=[a for a in collection.attempts if a.status=='valid']
    if len({a.run_id for a in accepted})!=len(accepted) or len({a.slot_id for a in accepted})!=len(accepted):raise ValueError('Duplicate accepted assignment')
    for split,(selection,selection_hash) in selections.items():
        for entry in selection.runs:
            directory=Path(entry.directory)
            if directory!=campaign/entry.run_id:raise ValueError('Directory outside approved campaign/run')
            assigned=[a for a in collection.attempts if a.run_id==entry.run_id]
            if len(assigned)!=1:raise ValueError('Conflicting/missing assignment')
            a=assigned[0]
            if a.split!=split or a.status!='valid' or a.invalidity_reasons!=[]:raise ValueError('Run not valid in required split')
            if a.slot_id in slots:raise ValueError('Duplicate slot')
            slots.add(a.slot_id)
            if int(a.slot_id[1:]) not in (range(1,7) if split=='train' else range(7,20)):raise ValueError('Slot not in permitted partition')
            ground,gh=metadata(directory/'evaluation/ground_truth.json');g=VerificationMetadata.model_validate(ground)
            category=g.fault_category
            if (g.run_id!=entry.run_id or not g.valid or g.invalidity_reasons or g.simulation
                or ground.get('collection_valid') is not True or ground.get('collection_policy')!='acceptance-v4-whole-run'
                or category!=a.config.get('category') or category!=g.config.get('category')):raise ValueError('Verification mismatch')
            if split=='train' and category is not None:raise ValueError('Faulty training forbidden')
            if category is not None and category not in CATEGORIES:raise ValueError('Unsupported category')
            if g.designation!=('healthy' if category is None else 'faulty'):raise ValueError('Conflicting designation')
            if datetime.fromisoformat(g.recovery_verified_at.replace('Z','+00:00')).tzinfo is None:raise ValueError('Recovery timezone missing')
            run=prepare_directory(directory/'diagnostic',run_id=entry.run_id)
            ingestion=load_diagnostic_directory(directory/'diagnostic')
            hashes={s.source:s.sha256 for s in run.ingestion_report.sources}
            content=tuple(sorted(hashes.items()))
            if content in fingerprints:raise ValueError('Duplicate/overlapping input content')
            fingerprints.add(content)
            if g.log_counts!={service:sum(r.service==service for r in ingestion.records) for service in ('application','postgresql')}:raise ValueError('Verified counts differ')
            for item in allowed[entry.run_id]['files']:
                data=(ROOT/item['path']).read_bytes()
                if hashlib.sha256(data).hexdigest()!=item['sha256']:raise ValueError('Saved parsed/window artifact changed')
                if item['path'].endswith('windows.jsonl'):
                    if [json.loads(l) for l in data.splitlines()]!=[w.model_dump(mode='json') for w in run.windows]:raise ValueError('Window reconstruction differs')
            result.append(dict(run_id=entry.run_id,split=split,slot=a.slot_id,category=category,
                timing_status=ground['timing_status'],directory=str(directory),run=run,ingestion=ingestion,
                hashes={**hashes,'verification':gh,'assignments':ah,'selection':selection_hash}))
    return sorted(result,key=lambda x:x['slot'])
