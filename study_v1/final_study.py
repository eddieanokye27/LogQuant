"""Prospective final-study admission; metadata/train/dev only until an explicit seal.

No held-out loader, provider client or fixture startup is invoked by preparation.
"""
from decimal import Decimal
from pathlib import Path
import hashlib,json,platform
from importlib.metadata import version
from logquant.agents.contracts import RCAResponse
from logquant.agents.prompts import canonical
from logquant.agents.provider import MODEL,strict_schema
from logquant.evidence.contracts import EvidenceConfig,POLICY
from .data import ROOT,load_data
from .live_checks import LEDGER,saved_inputs
from .budget import exclusive
from .budget_v2 import summary
from .option_one import PARENT,require_release
from .development import evidence_for
from . import final_workflows as wf,a2_v3

PROTOCOL='final-study-v1'
PREP=ROOT/'results/final-study-preparation-v1'
DEV=ROOT/'results/final-study-development-v1'
TEST=ROOT/'results/final-study-held-out-v1'
FREEZE=ROOT/'results/final-study-v1/freeze.json'
ASSESSMENT=ROOT/'docs/validation/2026-11-21-a2-v3-initial-semantics.json'
SELECTION=PREP/'selection.json'
MAX_A_MAPS=3


def sha(path):
    p=Path(path)
    if any(a.is_symlink() for a in (p,*p.parents)):raise ValueError('Symlink provenance')
    return hashlib.sha256(p.read_bytes()).hexdigest()


def digest(x):return hashlib.sha256(canonical(x).encode()).hexdigest()


def reserve(output):
    if output not in (4096,8192):raise ValueError('Unplanned output cap')
    return (Decimal(400000)*Decimal('.75')+Decimal(output)*Decimal('4.50'))/Decimal(1000000)


def bounds(runs,dev_candidate_runs=10):
    if type(runs) is not int or runs<1 or not 0<=dev_candidate_runs<=13:raise ValueError('Invalid roster bound')
    # A: <=3 maps+1 reducer, B:1 RCA, C:1 Triage+1 RCA, per run.
    dev=dev_candidate_runs*(2*reserve(4096)+reserve(8192))
    test=runs*(6*reserve(4096)+reserve(8192))
    return {'qualification_calls':dev_candidate_runs*3,'qualification_reservation_usd':str(dev),
       'test_maximum_calls':runs*7,'test_maximum_rca_calls':runs*6,'test_maximum_triage_calls':runs,
       'test_reservation_usd':str(test),'combined_reservation_usd':str(dev+test)}


def budget_check(runs=13,dev_candidate_runs=10,*,include_development=True,ledger=LEDGER):
    value=bounds(runs,dev_candidate_runs);funds=summary(ledger)
    amount=Decimal(value['combined_reservation_usd'] if include_development else value['test_reservation_usd'])
    remaining=Decimal(funds['remaining_usd'])-amount
    return {**value,'ledger':funds,'admitted':remaining>=0,'remaining_after_maximum_usd':str(remaining),
            'maximum_task_accounted_usd':str(Decimal(funds['accounted_usd'])+amount)}


def validate_selection(parent,selection):
    if digest(parent)!=PARENT or selection.get('parent_plan_sha256')!=PARENT:raise ValueError('Parent plan changed')
    rows=[r for r in parent['runs'] if r['split']=='test'];cats={r['config']['category'] for r in rows}-{None}
    if len(rows)!=23 or len(cats)!=5:raise ValueError('Authoritative test roster differs')
    ids={r['slot_id'] for r in rows if r['config']['category'] is None}
    if len(ids)!=3:raise ValueError('Healthy roster differs')
    for c in cats:ids.update(sorted(r['slot_id'] for r in rows if r['config']['category']==c)[:2])
    chosen=[r for r in rows if r['slot_id'] in ids];deferred=[r for r in rows if r['slot_id'] not in ids]
    if (len(chosen)!=13 or len(deferred)!=10 or selection.get('protocol')!=PROTOCOL
            or selection.get('selected_slots')!=chosen or selection.get('deferred_slots')!=deferred
            or selection.get('denominators')!={'faulty':10,'healthy':3}):
        raise ValueError('Selection conflicts with recorded metadata-only rule')
    return chosen


def sources():
    require_release()
    previous=json.loads((ROOT/'results/a2-v3-preparation-v1/plan.json').read_bytes())['source_sha256']
    for name,h in previous.items():
        if sha(ROOT/name)!=h:raise ValueError('A2-v3 frozen source changed')
    names=set(previous)|{
      'study_v1/final_workflows.py','study_v1/final_study.py','study_v1/final_scoring.py',
      'study_v1/final_execute.py','scripts/final_study_collector.py',
      'study_v1/test_final_study.py','study_v1/test_final_execution.py',
      'scripts/option_one_collector.py','scripts/research_campaign.py',
      'logquant-fixture/environment.lock.json','logquant-fixture/compose.lock.yaml'}
    return {n:sha(ROOT/n) for n in sorted(names)}


def a2_bindings():
    out=ROOT/'results/research-a2-v3-development-v1'
    done=json.loads((out/'completed.json').read_bytes())
    if done['status']!='completed' or done['attempted']!=13 or done['calls']!=30:
        raise ValueError('A2-v3 development incomplete')
    bindings=json.loads((ROOT/'results/a2-v3-execution-audit-v1/artifacts.json').read_bytes())
    for name,h in bindings.items():
        if sha(ROOT/name)!=h:raise ValueError('A2-v3 outcome or evidence changed')
    review=json.loads(ASSESSMENT.read_bytes())
    if (review.get('kind')!='initial-semantic-inspection' or review.get('status')!='completed_with_disclosed_findings'
            or review.get('human_ratings_completed')!=0 or review.get('artifact_sha256')!=bindings):
        raise ValueError('A2 semantic review missing or not bound to exact artifacts')
    return {**bindings,str(ASSESSMENT.relative_to(ROOT)):sha(ASSESSMENT)}


def proposal(*,include_development=True):
    selection=json.loads(SELECTION.read_bytes());parent=json.loads((ROOT/'logquant-fixture/plans/research.json').read_bytes())
    validate_selection(parent,selection)
    data=[d for d in load_data() if d['split']=='development']
    if [d['slot'] for d in data]!=[f's{i:03d}' for i in range(7,20)]:raise ValueError('Development roster changed')
    _,selected,inputs=saved_inputs(data);counter=wf.Counter(MODEL);rows=[];active=0
    for d in data:
        s=selected[d['run_id']]
        if s.report.bundles:
            ev=evidence_for(d,s,'triage-rca');b=wf.direct_request(ev,counter);c=wf.preflight(ev,wf.limits(),counter)
            active+=1
            rows.append({'slot':d['slot'],'run_id':d['run_id'],'maximum_new_calls':3,
             'candidate_id':ev.payload.candidate_id,'evidence_sha256':digest(ev.payload.model_dump(mode='json')),
             'B_request_sha256':digest(b.model_dump(mode='json')),'C_first_request_sha256':digest(c.model_dump(mode='json')),
             'B_input':b.input_count,'C_triage_input':c.input_count})
        else:rows.append({'slot':d['slot'],'run_id':d['run_id'],'maximum_new_calls':0,'candidate_id':None})
    if active!=10:raise ValueError('Predeclared development candidate roster differs')
    funds=budget_check(13,active,include_development=include_development)
    if not funds['admitted']:raise ValueError('Combined qualification/test budget exceeds cumulative cap')
    full=budget_check(23,active)
    detector_path=ROOT/'results/research-development-study-v1/severity-fraction-v1/model.json'
    threshold_path=ROOT/'results/research-development-study-v1/severity-fraction-v1/threshold/calibration.json'
    bindings={**inputs,**a2_bindings(),str(SELECTION.relative_to(ROOT)):sha(SELECTION)}
    return {'status':'PROPOSED_NOT_FINAL','protocol':PROTOCOL,'source_sha256':sources(),'artifact_sha256':bindings,
      'model':MODEL,'runtime_versions':{'python':platform.python_version(),**{n:version(n) for n in ('openai','pydantic','httpx2','langgraph','tiktoken')}},
      'workflows':{'A':{'version':wf.A,'design':'complete-log chunks then cited-source reducer','maximum_maps':3,'maximum_calls_per_run':4,
                       'overflow_policy':'If partition needs>3 maps, fail A before any A call; do not sample, partly process or exclude the run.',
                       'output':4096,'timeout':30,'counter':'unchanged A2-v3 complete-wire estimator'},
                   'B':{'version':wf.B,'design':'direct RCA on selected evidence','maximum_calls_per_run':1,'output':4096,'timeout':30},
                   'C':{'version':wf.C,'design':'C-v3 Triage draft -> original strict canonical validation -> matched RCA','maximum_calls_per_run':2,
                       'triage_output':8192,'triage_timeout':60,'rca_output':4096,'rca_timeout':30,'handoff_wire_tokens_reserved':24576}},
      'prompts':{'matched_rca_sha256':digest(wf.RCA_PROMPT),'triage_C_v3_sha256':digest(wf.c3.TRIAGE),
                 'A_map_reduce_source_sha256':sha(ROOT/'study_v1/a2_v3.py')},
      'schemas':{'RCA_original':digest(RCAResponse.model_json_schema()),'RCA_wire':digest(strict_schema(RCAResponse.model_json_schema())),
                 'TriageDraft_C_v3':digest(wf.c3.TriageDraft.model_json_schema()),'Triage_wire':digest(strict_schema(wf.c3.TriageDraft.model_json_schema()))},
      'detector':{'model':str(detector_path.relative_to(ROOT)),'model_sha256':sha(detector_path),
                  'threshold':str(threshold_path.relative_to(ROOT)),'threshold_sha256':sha(threshold_path),
                  'method':'severity-fraction-v1','training':'unchanged six healthy runs/54 interiors; no new fit',
                  'threshold_value':0.061068702290076333,'comparison':'>','policy':'whole-run-v2'},
      'evidence':{'policy':POLICY,'config':EvidenceConfig().model_dump(mode='json'),
                  'selection':'first(start,candidate_id) before labels; B/C exact same original evidence and omissions',
                  'coverage':'unknown edges/unscorable explicit; no-candidate is not certified healthy'},
      'common_limits':{'input_padded_cap':250000,'observed_provider_input_limit':272000,'input_margin':22000,
        'context':400000,'input_estimator':'complete wire ceil(tokens*1.25)+1024; pinned o200k',
        'repairs':0,'sdk_retries':0,'http_retries':0,'reruns':0,'task_cap_usd':'50'},
      'selection':selection,'qualification_cases':rows,'budget':funds,'original23_budget':full,
      'scoring':'final-paired-whole-run-v1: all faulty top1/top2, completion, healthy states, all attempts/usage/cost/latency and paired cases; pending is not a fabricated outcome',
      'failure_policy':'ordinary invalid output/refusal/truncation/timeout/transient error -> case failure; terminal request/auth/config/source/input/integrity/budget failure -> stop; collection invalid/incomplete -> stop, no replacement',
      'review_policy':'initial semantic inspection is hash-bound disclosed findings, not blanket factual pass; owner acknowledges findings before seal; human ratings pending before human-reviewed quality claims per approved sequencing',
      'gates':{'A2_development':'completed, reuse0newcalls','A2_initial_semantics':'completed_with_disclosed_findings',
               'BC_final_development':'pending separate30-call authorization','BC_final_initial_semantics':'pending actual responses',
               'owner_protocol_and_findings_approval':'pending','final_freeze':'NOT_SEALED','human_ratings':'pending quality claims; not auto execution gate'},
      'no_heldout_observations_accessed':True,'sampled_log':'deferred','new_research_training':False}


def check_proposal(*,include_development=True):
    path=PREP/'proposal.json';saved=json.loads(path.read_bytes());fresh=proposal(include_development=include_development)
    for key in saved:
        if key not in ('budget','original23_budget') and saved[key]!=fresh[key]:raise ValueError('Proposal source/input mismatch: '+key)
    for name,h in saved['artifact_sha256'].items():
        if sha(ROOT/name)!=h:raise ValueError('Artifact changed')
    if not fresh['budget']['admitted']:raise ValueError('Budget no longer admits the whole plan')
    return saved,fresh['budget']


def qualification_bindings(p):
    """Reconcile the actual complete phase, reused A and shared call journals."""
    from evaluation_suite.contracts import Outcome,VARIANTS
    qpath=DEV/'completed.json';q=json.loads(qpath.read_bytes())
    if (q.get('status')!='completed' or q.get('outcomes')!=39 or q.get('pending')!=[]
            or q.get('protocol')!=PROTOCOL or q.get('phase')!='development'
            or q.get('proposal_sha256')!=sha(PREP/'proposal.json')):
        raise ValueError('Incomplete/foreign qualification')
    rows=p['qualification_cases'];expected=set();calls=set();bindings={}
    claim=LEDGER/(PROTOCOL+'-development-claim.json')
    claimed=json.loads(claim.read_bytes())
    if claimed.get('proposal_sha256')!=sha(PREP/'proposal.json') or claimed.get('phase')!='development':
        raise ValueError('Qualification claim mismatch')
    for row in rows:
        rid=row['run_id']
        for variant in VARIANTS:
            path=DEV/rid/(variant+'.json');expected.add(path)
            value=Outcome.model_validate_json(path.read_bytes())
            if value.run_id!=rid or value.variant!=variant or value.usage_is_mocked:
                raise ValueError('Foreign or mocked qualification prediction')
            if variant=='full-log':
                original=ROOT/'results/research-a2-v3-development-v1'/rid/'prediction.json'
                if value!=Outcome.model_validate_json(original.read_bytes()):raise ValueError('Reused A2-v3 changed')
                continue
            if (value.selected_candidate!=row['candidate_id']
                    or value.evidence_sha256!=row.get('evidence_sha256')):
                raise ValueError('Qualification evidence/candidate mismatch')
            if len(value.attempts)>(2 if variant=='triage-rca' else 1):raise ValueError('Unplanned qualification repairs')
            for attempt in value.attempts:
                cid=attempt['client_request_id']
                if cid in calls:raise ValueError('Duplicate qualification call')
                calls.add(cid)
                for kind in ('request','outcome','reservation','admission'):
                    j=LEDGER/f'{kind}-{cid}.json';bindings[str(j.relative_to(ROOT))]=sha(j)
                request=json.loads((LEDGER/f'request-{cid}.json').read_bytes())
                outcome=json.loads((LEDGER/f'outcome-{cid}.json').read_bytes())
                if (request['request']!=attempt['request']
                        or {k:v for k,v in outcome.items() if k!='client_request_id'}!=attempt['outcome']):
                    raise ValueError('Qualification journal/response mismatch')
    actual={f for variant in VARIANTS for f in DEV.glob('*/'+variant+'.json')}
    if len(rows)!=13 or len(expected)!=39 or actual!=expected or q.get('new_calls')!=len(calls) or len(calls)>30:
        raise ValueError('Qualification roster/call accounting mismatch')
    for f in DEV.glob('*/*.json'):bindings[str(f.relative_to(ROOT))]=sha(f)
    bindings[str(qpath.relative_to(ROOT))]=sha(qpath)
    bindings[str(claim.relative_to(ROOT))]=sha(claim)
    return bindings


def require_final():
    # This gate must run before collector invocation or any held-out loader.
    proposal_value,_=check_proposal(include_development=False)
    frozen=json.loads(FREEZE.read_bytes())
    if (frozen.get('status')!='FINAL_FROZEN' or frozen.get('protocol')!=PROTOCOL
            or frozen.get('proposal_sha256')!=sha(PREP/'proposal.json')):raise ValueError('No compatible final seal')
    qualification=DEV/'completed.json'
    if (not qualification.is_file() or frozen.get('qualification_sha256')!=sha(qualification)):
        raise ValueError('Missing exact B/C qualification')
    q=json.loads(qualification.read_bytes())
    if (q.get('status')!='completed' or q.get('outcomes')!=39 or q.get('new_calls',999)>30
            or q.get('protocol')!=PROTOCOL or q.get('phase')!='development'
            or q.get('proposal_sha256')!=sha(PREP/'proposal.json')):
        raise ValueError('Incomplete/foreign qualification')
    fresh_bindings=qualification_bindings(proposal_value)
    saved_bindings=frozen.get('qualified_artifact_sha256',{})
    if any(saved_bindings.get(name)!=h for name,h in fresh_bindings.items()):
        raise ValueError('Qualified evidence/journal binding changed')
    for name,h in saved_bindings.items():
        if sha(ROOT/name)!=h:raise ValueError('Qualified response/assessment changed')
    if not frozen.get('qualified_artifact_sha256') or not frozen.get('owner_approval'):
        raise ValueError('Missing owner disposition of hash-bound semantic findings')
    budget=budget_check(13,include_development=False)
    if not budget['admitted']:raise ValueError('Final held-out budget unavailable')
    return proposal_value,frozen,budget


def seal(approval_path):
    """Future explicit owner action only; never invoked during preparation."""
    p,_=check_proposal(include_development=False);approval=json.loads(Path(approval_path).read_bytes())
    qpath=DEV/'completed.json';q=json.loads(qpath.read_bytes())
    assessment_path=DEV/'initial-semantic-assessment.json';assessment=json.loads(assessment_path.read_bytes())
    if (q.get('status')!='completed' or q.get('outcomes')!=39 or q.get('new_calls',999)>30
            or q.get('protocol')!=PROTOCOL or q.get('phase')!='development'
            or q.get('proposal_sha256')!=sha(PREP/'proposal.json')
            or approval.get('protocol')!=PROTOCOL or approval.get('approved') is not True
            or not approval.get('reviewer') or not approval.get('reviewed_at')
            or approval.get('proposal_sha256')!=sha(PREP/'proposal.json')
            or approval.get('qualification_sha256')!=sha(qpath)
            or approval.get('assessment_sha256')!=sha(assessment_path)):
        raise ValueError('Owner approval must bind actual complete qualification/proposal/assessment')
    bindings=qualification_bindings(p)
    responses={str(f.relative_to(ROOT)):sha(f) for f in DEV.glob('*/*.json')}
    if (assessment.get('kind')!='initial-semantic-inspection'
            or assessment.get('status')!='completed_with_disclosed_findings'
            or assessment.get('human_ratings_completed')!=0
            or assessment.get('prediction_sha256')!=responses):raise ValueError('Semantic assessment not bound to actual saved responses')
    oldreview=json.loads(ASSESSMENT.read_bytes())
    ids={f['id'] for f in assessment.get('findings',[])}|{f['id'] for f in oldreview['findings']}
    if set(approval.get('acknowledged_finding_ids',[]))!=ids:
        raise ValueError('Every disclosed finding needs explicit disposition; no invented pass')
    budget=budget_check(13,include_development=False)
    if not budget['admitted']:raise ValueError('Budget unavailable')
    FREEZE.parent.mkdir(exist_ok=True)
    exclusive(FREEZE,{'status':'FINAL_FROZEN','protocol':PROTOCOL,'proposal_sha256':sha(PREP/'proposal.json'),
      'qualification_sha256':sha(qpath),'owner_approval':approval,
      'qualified_artifact_sha256':{**bindings,str(assessment_path.relative_to(ROOT)):sha(assessment_path)},
      'budget':budget,'human_ratings_completed':0,'human_reviewed_quality_claims_allowed':False})
