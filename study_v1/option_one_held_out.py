"""One-shot reduced paired test execution, gated before any held-out observation.

No training/calibration or sampled-log study. Collection uses the frozen image;
the mounted host orchestration never edits its sources or original parent plan.
"""
import argparse
import asyncio
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import runpy
import signal
import subprocess
from time import perf_counter

from logquant.agents.provider import MODEL,ConservativeCounter,OpenAIAdapter
from logquant.agents.workflow import execute
from logquant.agents.contracts import Category
from logquant.ingestion import load_diagnostic_directory
from logquant.features import prepare_directory
from logquant.thresholds.contracts import DetectorIdentity
from logquant.thresholds.whole_run import load as load_threshold,apply
from logquant.evidence import EvidenceConfig,select_evidence
from logquant.training.orchestration import metadata
from evaluation_suite.contracts import Outcome,Truth,VARIANTS
from evaluation_suite.runners import direct,direct_request
from logquant.agents.prompts import preflight
from evaluation_suite.scoring import score
from evaluation_suite.reporting import render
from .data import ROOT
from .run import OUT,write
from .detectors import load_model,score_model,digest
from .live_checks import LEDGER,claim_phase,fingerprint
from .development import evidence_for
from .development_bounds import Bound,RATE
from .budget import ledger_summary,SpendingAdapter,exclusive
from .option_one import load_protocol,require_release,HELD_OUT,sha
from .option_one_freeze import require,FREEZE


def preflight_gate():
    # Ordering matters: no collector, parser or test-directory loader before this.
    freeze=require();config,budget,selection=load_protocol();funds=ledger_summary(LEDGER)
    if Decimal(funds['remaining_usd'])<32*RATE:raise ValueError('Cannot reserve maximum 32 held-out calls within shared cap')
    if (LEDGER/'option-one-held-out-claim.json').exists():raise FileExistsError('Held-out phase already claimed; no automatic repeat/resume')
    if (ROOT/HELD_OUT).exists():raise FileExistsError('Held-out output exists')
    return freeze,budget,selection,funds


def collect(output,selection):
    from scripts.research_campaign import check_frozen,power_snapshot
    check_frozen(ROOT)
    first=power_snapshot();second=power_snapshot()
    exclusive(output/'power-execution-context.json',{'first':first,'second':second})
    for reading in (first,second):
        if "'AC Power'" not in reading['power'] or reading['lid']!='open' or not reading['caffeinate_available']:raise ValueError('Execution-context AC/open-lid/awake preflight failed')
    fixture=ROOT/'logquant-fixture';environment,_=metadata(fixture/'environment.lock.json')
    for service in ('db','app','harness'):
        image=environment['images'][service]['id']
        actual=subprocess.check_output(['docker','image','inspect','--format','{{.Id}}',image],text=True,timeout=15).strip()
        if actual!=image:raise ValueError('Qualified frozen image unavailable; no rebuild/pull permitted')
    compose=['docker','compose','-f','compose.yaml','-f','compose.lock.yaml']
    configured=set(subprocess.check_output(compose+['--profile','tools','config','--images'],cwd=fixture,text=True,timeout=15).splitlines())
    if configured!={v['reference'] for v in environment['images'].values()}:raise ValueError('Compose resolved image identities differ from the qualified environment')
    command=['/usr/bin/caffeinate','-i','-s','docker','compose','-f','compose.yaml','-f','compose.lock.yaml',
        'run','--rm','--name','logquant-option-one-held-out-v1','--no-deps','--pull','never','--entrypoint','python',
        '-v',str(ROOT/'scripts/option_one_collector.py')+':/work/option-one-collector.py:ro',
        '-v',str(ROOT/'study_v1/option-one-selection.json')+':/work/option-one-selection.json:ro',
        'harness','/work/option-one-collector.py']
    exclusive(output/'collection-command.json',{'argv':command,'image_ids':{s:v['id'] for s,v in environment['images'].items()},'host_orchestration_sha256':sha(ROOT/'scripts/option_one_collector.py'),'predecessor_manifest_sha256':sha(fixture/'research-runs/1455600cfeaf494bb5cf0d4c125959db/manifest.json')})
    env={**os.environ,'HOST_SLEEP_GUARD':'caffeinate'}
    # Never pass provider credentials to fixture containers or CLI subprocesses.
    env.pop('OPENAI_API_KEY',None)
    primary_error=None;child=None
    try:
        subprocess.run(['./fixture.sh','start'],cwd=fixture,env=env,check=True,timeout=180)
        for service in ('app','db'):
            cid=subprocess.check_output(compose+['ps','-q',service],cwd=fixture,env=env,text=True,timeout=15).strip()
            if not cid:raise ValueError('Frozen service did not start')
            identity=subprocess.check_output(['docker','inspect','--format','{{.Image}}|{{.State.Status}}',cid],env=env,text=True,timeout=15).strip()
            if identity!=environment['images'][service]['id']+'|running':raise ValueError('Running service image differs from qualified identity')
        with (output/'collection-console.txt').open('x') as stream:
            child=subprocess.Popen(command,cwd=fixture,env=env,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True)
            try:
                code=child.wait(timeout=3600)
                if code:raise subprocess.CalledProcessError(code,command)
            finally:
                if child.poll() is None:
                    os.killpg(child.pid,signal.SIGTERM)
                    try:child.wait(timeout=60)
                    except subprocess.TimeoutExpired:os.killpg(child.pid,signal.SIGKILL);child.wait()
    except BaseException as exc:
        primary_error=exc
        exclusive(output/'collection-launch-failure.json',{'type':type(exc).__name__,'reason':str(exc)})
    finally:
        cleanup=[]
        if primary_error is not None:
            # Only this named ephemeral harness; preserve all exports and volumes.
            try:
                result=subprocess.run(['docker','stop','-t','30','logquant-option-one-held-out-v1'],cwd=fixture,env=env,capture_output=True,text=True,timeout=45)
                cleanup.append({'action':'stop-own-harness','exit_code':result.returncode,'stderr':result.stderr})
            except Exception as exc:cleanup.append({'action':'stop-own-harness','error':type(exc).__name__+': '+str(exc)})
        for action in ('reset','stop'):
            try:
                result=subprocess.run(['./fixture.sh',action],cwd=fixture,env=env,capture_output=True,text=True,timeout=90)
                cleanup.append({'action':action,'exit_code':result.returncode,'stdout':result.stdout,'stderr':result.stderr})
            except Exception as exc:cleanup.append({'action':action,'error':type(exc).__name__+': '+str(exc)})
        exclusive(output/'fixture-cleanup.json',cleanup)
    if primary_error is not None:raise primary_error
    if any(c.get('exit_code')!=0 for c in cleanup if c['action'] in ('reset','stop')):raise ValueError('Fixture cleanup incomplete; inspect retained exports before continuing')


def load_selected(selection,output):
    """Only explicit eight accepted test directories after final admission/collection."""
    from scripts.option_one_collector import COLLECTION
    from scripts.research_campaign import SOURCE,ENVIRONMENT
    collection=ROOT/'logquant-fixture'/COLLECTION
    manifest,_=metadata(collection/'manifest.json');audit,_=metadata(collection/'audit.json')
    if (manifest.get('status')!='selected_stage_complete' or manifest.get('pending_slot_ids')
        or manifest.get('protocol')!='option-one-v1' or manifest.get('parent_plan_sha256')!=selection['parent_plan_sha256']
        or manifest.get('deferred_slot_ids')!=[r['slot_id'] for r in selection['deferred_slots']]
        or manifest.get('parent_plan_complete') is not False or audit.get('status')!='passed'
        or audit.get('nonoverlap_includes_predecessor') is not True):raise ValueError('Selected held-out collection/audit incomplete')
    rows=selection['selected_slots'];attempts=manifest['attempts']
    if len(attempts)!=8 or len(audit['runs'])!=8 or [a['slot_id'] for a in attempts]!=[r['slot_id'] for r in rows]:raise ValueError('Test selection assignments mismatch')
    result=[];seen=set();ranges=[];contents=set()
    collectors=runpy.run_path(str(ROOT/'logquant-fixture/fixture/collectors.py'))
    for row,attempt,report in zip(rows,attempts,audit['runs']):
        rid=attempt.get('run_id','')
        if (len(rid)!=32 or any(c not in '0123456789abcdef' for c in rid) or rid in seen
            or attempt.get('status')!='valid' or attempt.get('invalidity_reasons')!=[] or attempt.get('attempt')!=1
            or attempt.get('cumulative_attempt')!=1 or attempt.get('split')!='test' or attempt.get('config')!=row['config']):raise ValueError('Invalid/foreign/repeated test attempt')
        seen.add(rid);directory=collection/rid;ground,gh=metadata(directory/'evaluation/ground_truth.json')
        if (report.get('run_id')!=rid or report.get('slot_id')!=row['slot_id'] or report.get('status')!='passed'
            or report.get('ground_truth_sha256')!=gh or ground.get('run_id')!=rid or ground.get('config')!=row['config']
            or ground.get('fault_category')!=row['config']['category'] or ground.get('valid') is not True
            or ground.get('collection_valid') is not True or ground.get('invalidity_reasons')
            or ground.get('collection_policy')!='acceptance-v4-whole-run' or ground.get('source_sha256')!=SOURCE
            or ground.get('environment_sha256')!=ENVIRONMENT or not ground.get('recovery_verified_at')):raise ValueError('Test verification/export identity mismatch')
        if collectors['verify_ranges'](ground['collector_ranges'],directory/'diagnostic')!=ground['log_counts']:raise ValueError('Physical export mismatch')
        ingestion=load_diagnostic_directory(directory/'diagnostic');run=prepare_directory(directory/'diagnostic',run_id=rid)
        hashes={s.source:s.sha256 for s in ingestion.report.sources};content=tuple(sorted(hashes.items()))
        if content in contents:raise ValueError('Duplicate test export content')
        contents.add(content)
        if {s:sum(r.service==s for r in ingestion.records) for s in ('application','postgresql')}!=ground['log_counts']:raise ValueError('Reparsed record counts differ')
        ranges.append(ground['collector_ranges'])
        result.append(dict(run_id=rid,slot=row['slot_id'],split='test',category=row['config']['category'],
            timing_status=ground['timing_status'],ingestion=ingestion,run=run,directory=str(directory),hashes=hashes))
    collectors['verify_nonoverlap'](ranges)
    model=load_model(OUT/'severity-fraction-v1/model.json');threshold=load_threshold(OUT/'severity-fraction-v1/threshold')
    identity=DetectorIdentity(model_id=model['model_id'],usage='research',payload_sha256=digest(model))
    selections={}
    # Frozen inference only. Labels are deliberately not passed into any function.
    for d in result:
        scores=score_model(model,d['run']);alerts=apply(scores,identity,threshold)
        evidence=select_evidence(d['ingestion'],run_id=d['run_id'],alerts=alerts,diagnostic_sha256=scores.input_sha256,
            config=EvidenceConfig(),alert_input_sha256={'threshold':threshold.artifact_id})
        if evidence.report.status=='budget_failure':raise ValueError('Unavailable bounded evidence; no silent fallback')
        selections[d['run_id']]=evidence
        write(output/'prepared'/d['run_id']/'scores.json',scores.model_dump(mode='json'))
        write(output/'prepared'/d['run_id']/'alerts.json',alerts.model_dump(mode='json'))
        write(output/'prepared'/d['run_id']/'selection.json',evidence.model_dump(mode='json'))
    return result,selections


async def run(*,live=False,check_only=False):
    if not check_only and (not live or not os.environ.get('OPENAI_API_KEY')):raise ValueError('Explicit --live and secure environment credential required')
    freeze,budget,selection,funds=preflight_gate()
    if check_only:return {'eligible':True,'provider_execution':False,'maximum_additional_calls':32,'maximum_gross_reservation_usd':str(32*RATE),'budget':funds,'held_out_observations_opened':False}
    output=ROOT/HELD_OUT;provenance={'protocol':'option-one-v1','release_sha256':require_release(),'freeze_sha256':sha(ROOT/FREEZE),
        'budget_before':funds,'selected_slots':[r['slot_id'] for r in selection['selected_slots']],'maximum_calls':32,'maximum_reservation_usd':str(32*RATE)}
    claim_phase('option-one-held-out',output,provenance);output.mkdir(parents=True,exist_ok=False);write(output/'started.json',provenance)
    try:
        collect(output,selection)
        data,selections=load_selected(selection,output);counter=ConservativeCounter(MODEL);bound=Bound(32,output);outcomes=[]
        for d in data:
            selected=selections[d['run_id']];audits=sorted(selected.report.bundles,key=lambda a:(a.candidate.start,a.candidate.candidate_id));ids=tuple(a.candidate.candidate_id for a in audits)
            for variant in VARIANTS:
                started=perf_counter();common=dict(run_id=d['run_id'],variant=variant,usage_is_mocked=False,timing_status=d['timing_status'],
                    candidate_ids=ids if variant!='full-log' else (),selected_candidate=ids[0] if ids and variant!='full-log' else None)
                if variant!='full-log' and not ids:outcome=Outcome(**common,status='no_candidate')
                else:
                    evidence=evidence_for(d,selected,variant)
                    try:
                        if variant=='triage-rca':preflight(evidence,budget,counter)
                        else:direct_request(evidence,budget,counter)
                    except ValueError as exc:
                        if 'cannot fit' not in str(exc):raise
                        outcome=Outcome(**common,status='processing_failure',reason='context_overflow: '+str(exc))
                    else:
                        adapter=OpenAIAdapter(model=MODEL,api_key=os.environ['OPENAI_API_KEY']);bound.bind(SpendingAdapter(adapter,LEDGER),d['run_id'],variant)
                        try:
                            if variant=='triage-rca':
                                value=await execute(evidence,budget,counter,bound,mode='live');response=value.rca if value.status=='validated' else None
                                attempts=tuple(a.model_dump(mode='json') for a in value.attempts);reason=value.terminal_reason
                            else:response,attempts,reason=await direct(evidence,budget,counter,bound)
                            outcome=Outcome(**common,status='validated' if response else 'processing_failure',response=response,attempts=attempts,reason=reason,
                                elapsed_seconds=perf_counter()-started,evidence_sha256=fingerprint(evidence.payload.model_dump(mode='json')))
                        finally:await adapter.close()
                outcomes.append(outcome);write(output/d['run_id']/f'{variant}.json',outcome.model_dump(mode='json'))
        # No predictions chosen by ground truth. Join only after all 24 are saved.
        mapping=json.loads((ROOT/'results/research-study-prepared-v1/component-label-policy.json').read_bytes())['mapping']
        truths=[Truth(run_id=d['run_id'],category=Category(d['category']) if d['category'] else None,component=mapping.get(d['category'])) for d in data]
        write(output/'labels-evaluation-only.json',[t.model_dump(mode='json') for t in truths]);write(output/'metrics-held-out.json',score(outcomes,truths))
        with (output/'report-held-out.md').open('x') as stream:stream.write(render(outcomes,truths,purpose='research'))
        from .worksheets import generate
        generate(outcomes,data,selections,output/'human-review')
        write(output/'completed.json',{'status':'completed','protocol':'option-one-v1','outcomes':len(outcomes),'generation_requests':bound.calls,
            'gross_reservations_usd':str(bound.gross),'denominators':selection['denominators'],
            'deferred_faulty_slots':[r['slot_id'] for r in selection['deferred_slots']],'human_review_completed':False,'budget_after':ledger_summary(LEDGER)})
    except BaseException as exc:
        write(output/'stopped.json',{'reason':type(exc).__name__+': '+str(exc),'budget_after':ledger_summary(LEDGER),'automatic_reruns':False});raise


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--live',action='store_true');p.add_argument('--check-only',action='store_true');a=p.parse_args()
    result=asyncio.run(run(live=a.live,check_only=a.check_only))
    if result is not None:print(json.dumps(result))
