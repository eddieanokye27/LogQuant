"""Host orchestration and independent thirteen-case export audit, outside frozen image.

Mounted read-only into the qualified harness; calls its unchanged experiment()
with unchanged parent configurations. No image/source patch or plan rewriting.
One initial attempt per selected slot, no automatic replacement or counter reset.
"""
from __future__ import annotations
import asyncio
from collections import Counter
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import signal

COLLECTION='research-runs/final-study-held-out-v1'
PREDECESSOR='1455600cfeaf494bb5cf0d4c125959db'
PARENT='3505c0a4bfc87d1e69fb519d53bd54973cf8635256d0e33aaa700c61606fcd2a'


def read(path):return json.loads(Path(path).read_bytes())
def canonical(value):return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def validate_selection(parent,selection,predecessor):
    if canonical(parent)!=PARENT or selection['parent_plan_sha256']!=PARENT:raise ValueError('Parent changed')
    rows=[r for r in parent['runs'] if r['split']=='test'];ids={r['slot_id'] for r in rows if r['config']['category'] is None}
    cats={r['config']['category'] for r in rows}-{None}
    if len(ids)!=3 or len(cats)!=5:raise ValueError('Parent counts changed')
    for c in cats:ids.update(sorted(r['slot_id'] for r in rows if r['config']['category']==c)[:2])
    expected=sorted((r for r in rows if r['slot_id'] in ids),key=lambda r:r['slot_id'])
    if selection.get('protocol')!='final-study-v1' or len(expected)!=13 or selection['selected_slots']!=expected:raise ValueError('Subset conflicts with prospective rule')
    if (predecessor.get('plan_sha256')!=PARENT or predecessor.get('status')!='stage_complete'
        or predecessor.get('pending_slot_ids')!=[r['slot_id'] for r in rows]
        or any(a['split']=='test' for a in predecessor['attempts'])):raise ValueError('Predecessor test slots are not untouched/pending')
    return expected


def audit_run(directory,row,environment):
    """Recompute physical/link/timing checks, ordinary fault and independent evidence."""
    from fixture.collectors import verify_ranges,verify_representation,verify_request_links
    from fixture.runner import audit,verify_evidence
    from scripts.verify_validation import review_timing,timestamp
    ground=read(directory/'evaluation/ground_truth.json');requests=read(directory/'evaluation/requests.json')
    cfg=row['config'];category=cfg['category']
    if (ground.get('valid') is not True or ground.get('collection_valid') is not True
        or ground.get('invalidity_reasons') or ground.get('config')!=cfg
        or ground.get('run_id')!=directory.name or ground.get('fault_category')!=category
        or ground.get('collection_policy')!='acceptance-v4-whole-run'
        or not ground.get('recovery_verified_at') or ground.get('observation_monotonic_seconds',0)<300):raise ValueError('Invalid/incomplete identity, duration or recovery')
    if (ground.get('environment')!=environment or ground.get('environment_sha256')!=hashlib.sha256(Path('environment.lock.json').read_bytes()).hexdigest()
        or ground.get('host_sleep_guard')!='caffeinate' or ground['runtime']['dependency_lock_sha256']!=environment['dependency_lock_sha256']):raise ValueError('Environment/sleep-guard mismatch')
    if review_timing(ground,requests)!='acceptance-v4-whole-run':raise ValueError('Timing policy mismatch')
    diagnostic=directory/'diagnostic'
    if set(p.name for p in diagnostic.iterdir())!={'application.jsonl','postgresql.jsonl'}:raise ValueError('Unexpected diagnostic inputs')
    if verify_ranges(ground['collector_ranges'],diagnostic)!=ground['log_counts']:raise ValueError('Physical count mismatch')
    if verify_representation(diagnostic,ground['observation_monotonic_seconds'])!=ground['representation']:raise ValueError('Representation mismatch')
    observations=ground['observations'];probes=[r for o in observations for r in o['requests']]
    if len(probes)!=120 or ground['probe_requests']!=120 or ground['log_counts']['application']!=len(requests)+120:raise ValueError('Missing request/probe records')
    if verify_request_links(diagnostic,requests+probes)!=ground['request_links']:raise ValueError('Request linkage mismatch')
    for phase in ('baseline','exposure','recovery'):
        obs=[o for o in observations if o['phase']==phase]
        if [o['scheduled_offset_seconds'] for o in obs]!=[i*10 for i in range(math.ceil(cfg[phase]/10))]:raise ValueError('Probe schedule changed')
        for o in obs:
            if o['scheduler_delay_ms']>500 or [(r['method'],r['path']) for r in o['requests']]!=[('GET','/ready'),('GET','/products'),('GET','/products/1/quote'),('POST','/orders')]:raise ValueError('Probe mix/timing mismatch')
        timing=next(p for p in ground['timing']['phases'] if p['phase']==phase)
        if (not cfg[phase]-.001<=timing['monotonic_seconds']<=cfg[phase]+6
            or timing['end_monotonic']-timing['start_monotonic']!=timing['monotonic_seconds']):raise ValueError('Phase duration mismatch')
        rs=[r for r in requests if r['phase']==phase];times=[r['request_finished_monotonic'] for r in rs]
        if not times or max(times)-min(times)<cfg[phase]-2:raise ValueError('Insufficient traffic coverage')
        errors=sum(r['status']!=200 for r in rs)
        if (phase!='exposure' or category is None) and errors:raise ValueError('Healthy traffic errors')
        if phase=='exposure' and category and not errors:raise ValueError('No ordinary failed workload')
    audit(diagnostic);verify_evidence(diagnostic,category)
    # Bounded leakage audit adds IDs, SQL fields and known credential values.
    secrets={os.environ.get(k,'') for k in ('APP_PASSWORD','ADMIN_PASSWORD')}- {''}
    secrets.update({'local-admin-only','local-app-only'})
    forbidden=['fault_category','injection_attempt_at','alter role','revoke insert','lock table orders','fixture_control',directory.name,*[f's{i:03}' for i in range(1,43)]]
    states=Counter();counts=Counter()
    from fixture.core import CATEGORIES
    forbidden.extend(c.lower() for c in CATEGORIES)
    for source in ('application','postgresql'):
        for line in (diagnostic/(source+'.jsonl')).read_text().splitlines():
            record=json.loads(line);counts[source]+=1
            if timestamp(record['timestamp']).tzinfo is None:raise ValueError('Missing diagnostic timezone')
            if any(v in line.lower() for v in forbidden) or any(v in line for v in secrets) or {'query','statement','internal_query'}&record.keys():raise ValueError('Diagnostic leakage marker')
            if source=='postgresql':states[record.get('state_code')]+=1
    if {s:counts[s] for s in ('application','postgresql')}!=ground['log_counts']:raise ValueError('Diagnostic counts mismatch')
    state={'Invalid database credentials':'28P01','Database permission denied':'42501','Database lock contention':'55P03'}.get(category)
    if state and not states[state]:raise ValueError('Missing native SQLSTATE')
    verified=[o for o in observations if o.get('verified')]
    if category:
        if not verified or any(not all(o['state'].values()) or o['request']['status']!=500 for o in verified):raise ValueError('Missing independent fault observations')
        names=('observation_started_monotonic','injection_attempt_monotonic','injection_completed_monotonic','first_observed_failure_monotonic','last_observed_failure_monotonic','recovery_attempt_monotonic','recovery_verified_monotonic','observation_finished_monotonic')
        times=[ground[n] for n in names]
        if times!=sorted(times) or times[-2]>=times[-1]:raise ValueError('Invalid monotonic fault/recovery order')
    elif ground.get('first_observed_failure') or ground.get('injection_attempt_at'):raise ValueError('Healthy run has injected failure')
    return {'slot_id':row['slot_id'],'run_id':directory.name,'status':'passed','log_counts':ground['log_counts'],
        'timing_status':ground['timing_status'],'verified_failure_samples':len(verified),'collector_ranges':ground['collector_ranges'],
        'source_sha256':ground['source_sha256'],'ground_truth_sha256':hashlib.sha256((directory/'evaluation/ground_truth.json').read_bytes()).hexdigest()}


async def collect():
    from fixture.core import Config,save
    from fixture.runner import experiment
    from fixture.collectors import verify_nonoverlap
    from fixture.plans import validate_plan
    parent=read('plans/research.json');selection=read('final-selection.json')
    permit=read('final-execution-permit.json')
    if permit.get('status')!='AUTHORIZED_FINAL_TEST' or permit.get('selection_sha256')!=hashlib.sha256(Path('final-selection.json').read_bytes()).hexdigest():raise ValueError('Missing final host admission permit')
    predecessor=read(Path('research-runs')/PREDECESSOR/'manifest.json')
    validate_plan(parent);rows=validate_selection(parent,selection,predecessor)
    collection=Path(COLLECTION);collection.mkdir(exist_ok=False)
    environment=read('environment.lock.json')
    (collection/'environment.lock.json').write_bytes(Path('environment.lock.json').read_bytes())
    save(collection/'parent-plan.json',parent);save(collection/'selection.json',selection)
    manifest={'schema_version':1,'protocol':'final-study-v1','purpose':'research','stage':'reduced-held-out',
        'parent_plan_sha256':PARENT,'predecessor_collection':PREDECESSOR,'acceptance_policy':'acceptance-v4-whole-run',
        'status':'running','attempts':[],'accepted_run_ids':{},'pending_slot_ids':[r['slot_id'] for r in rows],
        'deferred_slot_ids':[r['slot_id'] for r in selection['deferred_slots']],'parent_plan_complete':False,
        'maximum_attempts_per_slot':3,'authorized_attempts_per_selected_slot':1,'automatic_retries':0}
    save(collection/'manifest.json',manifest)
    ranges=[]
    # Exact completed predecessor, never a recursive discovery or a test read.
    for attempt in predecessor['attempts']:
        if attempt['status']=='valid':ranges.append(read(Path('research-runs')/PREDECESSOR/attempt['run_id']/'evaluation/ground_truth.json')['collector_ranges'])
    reports=[]
    for row in rows:
        attempt={**row,'attempt':1,'cumulative_attempt':1,'status':'running'};manifest['attempts'].append(attempt);save(collection/'manifest.json',manifest)
        try:
            directory,ground=await experiment(Config(**row['config']),root=collection)
            attempt.update(run_id=ground['run_id'],status='auditing' if ground['valid'] else 'invalid',invalidity_reasons=ground['invalidity_reasons'])
            if not ground['valid']:raise ValueError('Fixture rejected collection: '+str(ground['invalidity_reasons']))
            report=audit_run(directory,row,environment)
            verify_nonoverlap(ranges+[report['collector_ranges']]);ranges.append(report['collector_ranges']);reports.append(report);attempt['status']='valid'
        except BaseException as exc:
            if attempt['status'] in ('running','auditing'):attempt.update(status='invalid' if attempt['status']=='auditing' else 'incomplete',invalidity_reasons=[type(exc).__name__+': '+str(exc)])
            manifest['status']='stopped';save(collection/'manifest.json',manifest)
            save(collection/'stopped.json',{'slot':row['slot_id'],'reason':type(exc).__name__+': '+str(exc),'automatic_retries':0,'reports':reports})
            raise
        manifest['accepted_run_ids'][row['slot_id']]=attempt['run_id'];manifest['pending_slot_ids'].remove(row['slot_id']);save(collection/'manifest.json',manifest)
    save(collection/'audit.json',{'status':'passed','runs':reports,'nonoverlap_includes_predecessor':True,'limitations':['Bounded leakage checks do not establish absence of every leakage channel.']})
    manifest['status']='selected_stage_complete';save(collection/'manifest.json',manifest)


if __name__=='__main__':
    async def main():
        task=asyncio.current_task();asyncio.get_running_loop().add_signal_handler(signal.SIGTERM,task.cancel)
        await collect()
    asyncio.run(main())
