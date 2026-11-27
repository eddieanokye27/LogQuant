"""Future one-shot qualification/test runner. Preparation never opens test observations."""
import argparse,asyncio,hashlib,json,os,re,runpy,signal,subprocess
from decimal import Decimal
from pathlib import Path
from time import perf_counter
from logquant.agents.provider import MODEL
from logquant.ingestion import load_diagnostic_directory
from logquant.features import prepare_directory
from logquant.thresholds.contracts import DetectorIdentity
from logquant.thresholds.whole_run import load as load_threshold,apply
from logquant.evidence import EvidenceConfig,select_evidence
from logquant.training.orchestration import metadata
from evaluation_suite.contracts import Outcome,Truth,VARIANTS
from evaluation_suite.runners import full_evidence
from .data import ROOT,load_data
from .run import OUT
from .detectors import load_model,score_model,digest
from .live_checks import LEDGER,saved_inputs
from .development import evidence_for
from .option_one import sha
from .option_one_freeze import development_outcomes
from .budget import exclusive,safe_directory,SpendingAdapter as Journal
from .budget_v2 import summary,amendment_hash
from .provider_errors_v2 import SafeOpenAIAdapter
from .final_study import PREP,DEV,TEST,FREEZE,SELECTION,PROTOCOL,MAX_A_MAPS,check_proposal,require_final,sources,reserve,seal,proposal
from . import final_workflows as wf,a2_v3 as a2
from .final_scoring import paired


def write(path,value):
    safe_directory(path.parent,create=True);exclusive(path,value)


class Bound(Journal):
    """Shared atomic financial journal; exact profile and phase attempt caps."""
    def __init__(self,sdk,ledger,output,maximum):
        if type(sdk) is not SafeOpenAIAdapter or sdk.model!=MODEL:raise ValueError('Exact safe adapter required')
        self.adapter=sdk;self.model=MODEL;self.ledger=ledger
        self.cap=Decimal(50);self.input=Decimal('.75');self.output=Decimal('4.50')
        safe_directory(ledger,create=True);self.journal_output=output;self.maximum=maximum
        self.calls=0;self.gross=Decimal(0);self.seen=set();self.hard_failure=False
        self.variant=None;self.stage_index=0;self.map_requests=()
    def bind(self,rid,variant,counter,map_requests=()):
        if (rid,variant) in self.seen or variant not in VARIANTS:raise ValueError('Repeated/foreign case')
        if (variant=='full-log' and (type(counter) is not a2.Counter or not 1<=len(map_requests)<=MAX_A_MAPS)
                or variant!='full-log' and type(counter) is not wf.Counter):raise ValueError('Unqualified counter or complete-log cap')
        self.seen.add((rid,variant));self.rid=rid;self.variant=variant;self.counter=counter
        self.stage_index=0;self.map_requests=map_requests
    async def generate(self,request,cid):
        index=self.stage_index;v=self.variant
        if v=='full-log':
            expected=a2.MAP if index<len(self.map_requests) else a2.REDUCE
            maximum=len(self.map_requests)+int(len(self.map_requests)>1)
            correct=type(request) is a2.Request and request.prompt_version==expected and request.stage=='rca'
            if index<len(self.map_requests):correct=correct and request==self.map_requests[index]
            output=4096;timeout=30
        else:
            stage='triage' if v=='triage-rca' and index==0 else 'rca'
            maximum=2 if v=='triage-rca' else 1
            correct=(type(request) is wf.Request and request.stage==stage
                and request.prompt_version==('final-triage-draft-v1' if stage=='triage' else 'final-matched-rca-v1')
                and request.body.messages[0].content==(wf.c3.TRIAGE if stage=='triage' else wf.RCA_PROMPT)
                and request.body.response_schema==(wf.c3.TriageDraft if stage=='triage' else wf.RCAResponse).model_json_schema())
            output=8192 if stage=='triage' else 4096;timeout=60 if stage=='triage' else 30
        if (not correct or self.calls>=self.maximum or index>=maximum or request.repair
                or request.max_output_tokens!=output or request.timeout_seconds!=timeout
                or request.input_count!=self.counter.count_request(request.body) or request.input_count>250000
                or request.input_count+output>400000 or not re.fullmatch(r'[A-Za-z0-9-]+',cid)):
            self.hard_failure=True;raise ValueError('Final profile/input/call admission rejected')
        self.calls+=1;self.stage_index+=1;amount=reserve(output);self.gross+=amount
        write(self.journal_output/f'generation-{self.calls:03d}.json',
          {'protocol':PROTOCOL,'run_id':self.rid,'variant':v,'client_request_id':cid,
           'output_cap':output,'reserved_usd':str(amount),'cumulative_gross_usd':str(self.gross)})
        exclusive(self.ledger/f'admission-{cid}.json',{'protocol':PROTOCOL,'client_request_id':cid,
                  'task_cap_usd':'50','budget_amendment_sha256':amendment_hash()})
        value=await super().generate(request,cid)
        if (value.http_status in (400,401,403,404,422) or value.status in ('cancelled','model_mismatch')
                or value.error_code=='local_spending_cap'):
            self.hard_failure=True
        return value


async def run_case(d,selection,variant,bound):
    started=perf_counter();rid=d['run_id']
    audits=sorted(selection.report.bundles,key=lambda a:(a.candidate.start,a.candidate.candidate_id))
    ids=tuple(a.candidate.candidate_id for a in audits)
    common={'run_id':rid,'variant':variant,'timing_status':d['timing_status'],'usage_is_mocked':False,
            'candidate_ids':ids if variant!='full-log' else (),
            'selected_candidate':ids[0] if ids and variant!='full-log' else None}
    if variant!='full-log' and not ids:
        scorable=d.get('scorable')
        if type(scorable) is not bool:raise ValueError('Explicit score coverage required; never assume healthy')
        return Outcome(**common,status='no_candidate' if scorable else 'unscorable'),None
    counter=a2.Counter(MODEL) if variant=='full-log' else wf.Counter(MODEL)
    if variant=='full-log':
        ev=full_evidence(d['ingestion'],rid)
        try:parts=a2.chunks(ev,counter)
        except ValueError:return Outcome(**common,status='processing_failure',reason='complete_log_input_overflow'),None
        if len(parts)>MAX_A_MAPS:
            return Outcome(**common,status='processing_failure',reason='capacity_overflow_more_than_three_complete_chunks'),None
        requests=tuple(a2.map_request(p,counter) for p in parts);bound.bind(rid,variant,counter,requests)
        value=await a2.execute(ev,counter,bound)
        raw={**value,'response':value['response'].model_dump(mode='json') if value['response'] else None}
        attempts=tuple(value['attempts']);response=value['response'];reason=value['reason']
    else:
        ev=evidence_for(d,selection,variant)
        common['evidence_sha256']=hashlib.sha256(wf.canonical(ev.payload.model_dump(mode='json')).encode()).hexdigest()
        try:
            if variant=='triage-rca':wf.preflight(ev,wf.limits(),counter)
            else:wf.direct_request(ev,counter)
        except ValueError:return Outcome(**common,status='processing_failure',reason='complete_selected_input_overflow'),None
        bound.bind(rid,variant,counter)
        if variant=='triage-rca':
            value=await wf.execute_graph()(ev,wf.limits(),counter,bound,mode='live')
            raw=value.model_dump(mode='json');response=value.rca if value.status=='validated' else None
            attempts=tuple(a.model_dump(mode='json') for a in value.attempts);reason=value.terminal_reason
            if (value.status=='cancelled' or (reason or '').startswith('unexpected_graph_error')
                    or 'usage exceeded' in (reason or '') or 'cap violation' in (reason or '')):bound.hard_failure=True
        else:
            value=await wf.direct(ev,counter,bound);response=value['response'];attempts=tuple(value['attempts']);reason=value['reason']
            raw={**value,'response':response.model_dump(mode='json') if response else None}
    common['evidence_sha256']=hashlib.sha256(wf.canonical(ev.payload.model_dump(mode='json')).encode()).hexdigest()
    return Outcome(**common,status='validated' if response else 'processing_failure',response=response,
        reason=reason,attempts=attempts,elapsed_seconds=perf_counter()-started),raw


def evaluate(output,data,outcomes):
    for o in outcomes:
        if not (output/o.run_id/(o.variant+'.json')).is_file():raise ValueError('Prediction must precede labels')
    mapping=json.loads((ROOT/'results/research-study-prepared-v1/component-label-policy.json').read_bytes())['mapping']
    truths=[Truth.model_validate_json(json.dumps({'run_id':d['run_id'],'category':d['category'],
        'component':mapping.get(d['category'])})) for d in data]
    write(output/'labels-evaluation-only.json',[t.model_dump(mode='json') for t in truths])
    expected={(d['run_id'],v) for d in data for v in VARIANTS};actual={(o.run_id,o.variant) for o in outcomes}
    pending=sorted(expected-actual)
    write(output/'coverage.json',{'expected':len(expected),'persisted':len(actual),'pending':pending})
    if not pending:write(output/'metrics.json',paired(outcomes,truths))
    return pending


def collect(output,selection):
    require_final()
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
        'run','--rm','--name','logquant-final-study-held-out-v1','--no-deps','--pull','never','--entrypoint','python',
        '-v',str(ROOT/'scripts/final_study_collector.py')+':/work/final-study-collector.py:ro',
        '-v',str(SELECTION)+':/work/final-selection.json:ro',
        '-v',str((output/'final-execution-permit.json').resolve())+':/work/final-execution-permit.json:ro',
        'harness','/work/final-study-collector.py']
    exclusive(output/'collection-command.json',{'argv':command,'image_ids':{s:v['id'] for s,v in environment['images'].items()},'host_orchestration_sha256':sha(ROOT/'scripts/final_study_collector.py'),'predecessor_manifest_sha256':sha(fixture/'research-runs/1455600cfeaf494bb5cf0d4c125959db/manifest.json')})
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
                code=child.wait(timeout=len(selection['selected_slots'])*420+300)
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
                result=subprocess.run(['docker','stop','-t','30','logquant-final-study-held-out-v1'],cwd=fixture,env=env,capture_output=True,text=True,timeout=45)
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
    """Only explicit thirteen accepted test directories after final admission/collection."""
    require_final()
    from scripts.final_study_collector import COLLECTION
    from scripts.research_campaign import SOURCE,ENVIRONMENT
    collection=ROOT/'logquant-fixture'/COLLECTION
    manifest,_=metadata(collection/'manifest.json');audit,_=metadata(collection/'audit.json')
    if (manifest.get('status')!='selected_stage_complete' or manifest.get('pending_slot_ids')
        or manifest.get('protocol')!='final-study-v1' or manifest.get('parent_plan_sha256')!=selection['parent_plan_sha256']
        or manifest.get('deferred_slot_ids')!=[r['slot_id'] for r in selection['deferred_slots']]
        or manifest.get('parent_plan_complete') is not False or audit.get('status')!='passed'
        or audit.get('nonoverlap_includes_predecessor') is not True):raise ValueError('Selected held-out collection/audit incomplete')
    rows=selection['selected_slots'];attempts=manifest['attempts']
    if len(attempts)!=13 or len(audit['runs'])!=13 or [a['slot_id'] for a in attempts]!=[r['slot_id'] for r in rows]:raise ValueError('Test selection assignments mismatch')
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
        d['scorable']=any(s.anomaly_score is not None and not s.coverage_unknown for s in scores.scores)
        evidence=select_evidence(d['ingestion'],run_id=d['run_id'],alerts=alerts,diagnostic_sha256=scores.input_sha256,
            config=EvidenceConfig(),alert_input_sha256={'threshold':threshold.artifact_id})
        if evidence.report.status=='budget_failure':raise ValueError('Unavailable bounded evidence; no silent fallback')
        selections[d['run_id']]=evidence
        write(output/'prepared'/d['run_id']/'scores.json',scores.model_dump(mode='json'))
        write(output/'prepared'/d['run_id']/'alerts.json',alerts.model_dump(mode='json'))
        write(output/'prepared'/d['run_id']/'selection.json',evidence.model_dump(mode='json'))
    return result,selections


def phase_gate(phase):
    if phase not in ('development','test'):raise ValueError('Unknown phase')
    if phase=='test':p,_,funds=require_final()
    else:p,funds=check_proposal()
    output=DEV if phase=='development' else TEST
    claim=LEDGER/(PROTOCOL+'-'+phase+'-claim.json')
    if output.exists() or claim.exists():raise FileExistsError('Phase consumed; no resume or renamed rerun')
    if phase=='test' and (LEDGER/'option-one-held-out-claim.json').exists():
        raise ValueError('Another held-out phase already claimed; inspect without restarting')
    return p,funds,output,claim


async def run(phase,*,authorize_live=False):
    if not authorize_live:raise ValueError('Explicit separately authorized live execution required')
    p,funds,output,claim=phase_gate(phase)
    key=os.environ.get('OPENAI_API_KEY')
    if not key:raise ValueError('Secure process credential unavailable')
    # Nothing loads held-out observations before phase_gate/require_final.
    exclusive(claim,{'protocol':PROTOCOL,'phase':phase,'proposal_sha256':sha(PREP/'proposal.json'),
                    'output':str(output),'budget':funds})
    safe_directory(output,create=True);write(output/'started.json',{'phase':phase,'proposal':p,'budget_before':summary(LEDGER)})
    outcomes=[];stop=None;active=None;sdk=None;bound=None;data=[];selections={}
    maximum=p['budget']['qualification_calls'] if phase=='development' else p['budget']['test_maximum_calls']
    try:
        if phase=='test':
            write(output/'final-execution-permit.json',{'status':'AUTHORIZED_FINAL_TEST',
                'freeze_sha256':sha(FREEZE),'selection_sha256':sha(SELECTION)})
            collect(output,p['selection']);data,selections=load_selected(p['selection'],output)
        else:
            data=[d for d in load_data() if d['split']=='development']
            _,selections,_=saved_inputs(data)
            for d in data:
                s=json.loads((OUT/'severity-fraction-v1/scores'/d['run_id']/'scores.json').read_bytes())
                d['scorable']=any(v['anomaly_score'] is not None and not v['coverage_unknown'] for v in s['scores'])
                path=ROOT/'results/research-a2-v3-development-v1'/d['run_id']/'prediction.json'
                reused=Outcome.model_validate_json(path.read_bytes());outcomes.append(reused)
                write(output/d['run_id']/'full-log.json',reused.model_dump(mode='json'))
            write(output/'reuse.json',{'profile':'A2-v3','new_calls':0,'runs':[d['run_id'] for d in data],
                'note':'Previously paid calls remain in shared ledger; no regeneration or new A2 charge.'})
        sdk=SafeOpenAIAdapter(model=MODEL,api_key=key,diagnostic_directory=output/'provider-errors')
        bound=Bound(sdk,LEDGER,output,maximum)
        for d in data:
            for variant in (('evidence-only','triage-rca') if phase=='development' else VARIANTS):
                active={'run_id':d['run_id'],'slot':d['slot'],'variant':variant}
                if sources()!=p['source_sha256']:raise ValueError('Source changed during phase')
                o,raw=await run_case(d,selections[d['run_id']],variant,bound)
                if raw is not None:write(output/d['run_id']/(variant+'.workflow.json'),raw)
                outcomes.append(o);write(output/d['run_id']/(variant+'.json'),o.model_dump(mode='json'))
                if bound.hard_failure:raise ValueError('Terminal execution/budget gate')
    except BaseException as exc:
        stop=type(exc).__name__;write(output/'stop-reason.json',{'exception_type':stop,'active_case':active,
            'reason':'Retain all journals and pending cases; no automatic rerun'})
    finally:
        if sdk is not None:await sdk.close()
    pending=evaluate(output,data,outcomes) if data else [(r.get('run_id',r.get('slot_id')),v)
        for r in (p['qualification_cases'] if phase=='development' else p['selection']['selected_slots']) for v in VARIANTS]
    if data:
        from .worksheets import generate
        generate(outcomes,data,selections,output/'human-review')
        write(output/'stage-evidence-review.json',{'human_ratings_completed':0,
              'note':'Packets provide run/candidate context. Check each claim against the exact retained input of its stage in saved requests; no ratings inferred.'})
    expected=(13 if phase=='development' else len(p['selection']['selected_slots']))*3
    result={'status':'completed' if stop is None and len(outcomes)==expected else 'stopped',
       'protocol':PROTOCOL,'phase':phase,'proposal_sha256':sha(PREP/'proposal.json'),
       'outcomes':len(outcomes),'new_calls':bound.calls if bound else 0,
       'gross_reservation_usd':str(bound.gross) if bound else '0','pending':pending,
       'stop':stop,'budget_after':summary(LEDGER),'human_review_completed':False}
    write(output/('completed.json' if result['status']=='completed' else 'stopped.json'),result)
    return result


def main():
    parser=argparse.ArgumentParser(description=__doc__);g=parser.add_mutually_exclusive_group(required=True)
    g.add_argument('--prepare-proposal',action='store_true');g.add_argument('--check-only',action='store_true')
    g.add_argument('--live-development',action='store_true');g.add_argument('--live-test',action='store_true')
    g.add_argument('--seal',type=Path);g.add_argument('--prepare-semantic-template',action='store_true')
    parser.add_argument('--authorize-live',action='store_true');a=parser.parse_args()
    if a.prepare_proposal:
        p=proposal();write(PREP/'proposal.json',p);print(json.dumps({'status':p['status'],'budget':p['budget']}))
    elif a.check_only:
        p,funds=check_proposal();print(json.dumps({'status':'preparation-checks-passed','execution_eligible':False,
            'open_gates':p['gates'],'budget':funds,'held_out_observations_accessed':False}))
    elif a.prepare_semantic_template:
        completed=json.loads((DEV/'completed.json').read_bytes())
        if completed.get('status')!='completed':raise ValueError('Actual complete development required')
        bindings={str(f.relative_to(ROOT)):sha(f) for f in DEV.glob('*/*.json')}
        write(DEV/'initial-semantic-assessment.json',{'kind':'initial-semantic-inspection','status':'pending',
             'human_ratings_completed':0,'prediction_sha256':bindings,'findings':[],
             'instructions':'Inspect every actual response against exact per-stage evidence; record unsupported claims and mitigations with hashes. Not human review or an automatic pass.'})
    elif a.seal:seal(a.seal)
    else:print(json.dumps(asyncio.run(run('development' if a.live_development else 'test',authorize_live=a.authorize_live))))


if __name__=='__main__':main()

