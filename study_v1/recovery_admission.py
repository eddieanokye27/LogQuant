"""Read-only linked recovery admission. Never constructs a provider or opens test data."""
import hashlib,json
from decimal import Decimal
from pathlib import Path
from logquant.training.orchestration import metadata,read_bytes
from logquant.agents.contracts import RCAResponse
from logquant.agents.validation import validate_response
from .data import ROOT
from .live_checks import SMOKE_RUN,fingerprint
from .review import check_response
from .budget import ledger_summary
from .citation_repair import POLICY

ORIGINAL='results/research-study-live-smoke-v1'
RECOVERY='results/research-study-live-recovery-v2'
LEDGER='results/research-study-api-ledger-v1'
CLAIM='s007-citation-repair-v2-claim.json'


def require(condition,reason):
    if not condition:raise ValueError(reason)


def file_hash(path):return hashlib.sha256(read_bytes(path)).hexdigest()


def _evidence(d,selection,variant):
    from .development import evidence_for
    return evidence_for(d,selection,variant)


def admit(original,recovery,assessment,data,selections,hashes,budget,config,*,root=None):
    root=ROOT if root is None else root
    original,recovery,assessment=map(Path,(original,recovery,assessment))
    # Check allowed phase paths BEFORE reading files. No arbitrary/held-out roots.
    require(original.absolute()==(root/ORIGINAL).absolute() and recovery.absolute()==(root/RECOVERY).absolute(),'Unexpected original/recovery directory')
    require(assessment.parent.absolute()==(root/'docs/validation').absolute() and assessment.suffix=='.json','Semantic assessment outside documentation boundary')
    original,recovery,assessment=original.absolute(),recovery.absolute(),assessment.absolute()
    ledger=root/LEDGER
    funds=ledger_summary(ledger)
    review,assessment_hash=metadata(assessment)
    require(review.get('schema_version')==2 and review.get('kind')=='initial-semantic-check' and review.get('status')=='pass','Recovery semantic assessment missing/unqualified')
    require(bool(review.get('reviewer')) and bool(review.get('reviewed_at')) and bool(review.get('findings')),'Semantic findings/reviewer missing')
    require(review.get('blinded_human_review_completed') is False and review.get('human_ratings_completed')==0,'Initial assessment cannot substitute for human review')
    source_hashes=review.get('source_sha256',{})
    require(isinstance(source_hashes,dict) and bool(source_hashes),'Missing semantic source binding')
    allowed=(Path(ORIGINAL),Path(RECOVERY),Path(LEDGER))
    for name,h in source_hashes.items():
        p=Path(name)
        require(not p.is_absolute() and '..' not in p.parts and any(p.parent==a for a in allowed) and p.suffix=='.json','Semantic reference outside permitted phase directories')
        require(file_hash(root/p)==h,'Semantic source fingerprint mismatch: '+name)
    original_claim,_=metadata(ledger/'smoke-claim.json');recovery_claim,_=metadata(ledger/CLAIM)
    start,_=metadata(original/'started.json');stop,_=metadata(original/'stopped.json')
    rstart,_=metadata(recovery/'started.json');done,_=metadata(recovery/'completed.json')
    require(original_claim.get('output')==str(original.resolve()) and original_claim.get('provenance')==start,'Original claim mismatch')
    require(recovery_claim.get('output')==str(recovery.resolve()),'Recovery claim mismatch')
    require(stop=={'variant':'evidence-only','reason':'validation/repair allowance exhausted','attempts':3},'Original failed outcome differs')
    require(not (original/'completed.json').exists() and not (original/'triage-rca.json').exists(),'Original failure was replaced or completed')
    require(not (recovery/'stopped.json').exists() and not (recovery/'full-log.json').exists(),'Incomplete recovery or regenerated A')
    require(start.get('live') is True and start.get('selected_method')=='severity-fraction-v1' and start.get('config')==config,'Original live profile mismatch')
    require(start.get('input_fingerprint')==fingerprint(hashes) and start.get('inputs_sha256')==hashes,'Original inputs differ')
    require(rstart.get('inputs_sha256')==hashes and rstart.get('budgets')==config and rstart.get('policy')==POLICY and rstart.get('reuse_A') is True,'Recovery policy/config/input mismatch')
    require(rstart.get('predecessor')==str(original) and recovery_claim.get('predecessor_sha256')==rstart.get('predecessor_sha256'),'Recovery predecessor claim mismatch')
    links=rstart['predecessor_sha256']
    require(set(links)=={'started.json','stopped.json','full-log.json','evidence-only.json','smoke-claim.json'},'Incomplete predecessor links')
    for name,h in links.items():require(file_hash((ledger if name=='smoke-claim.json' else original)/name)==h,'Predecessor fingerprint mismatch')
    require(done.get('status')=='recovery-structurally-validated' and done.get('human_review_completed') is False,'Recovery not structurally qualified')
    require(done.get('reuse_A_sha256')==file_hash(original/'full-log.json'),'A reuse hash mismatch')
    selected=[d for d in data if d['run_id']==SMOKE_RUN and d['slot']=='s007' and d['split']=='development']
    require(len(selected)==1,'Missing/conflicting s007 development identity');d=selected[0]
    selection=selections[SMOKE_RUN]
    values={};all_attempts=[];recovery_attempts=[]
    for variant,directory,label in [('full-log',original,'A'),('evidence-only',recovery,'B'),('triage-rca',recovery,'C')]:
        path=directory/f'{variant}.json';raw,_=metadata(path)
        require(raw.get('run_id')==SMOKE_RUN and raw.get('variant')==variant,'Wrong response run/variant')
        evidence=_evidence(d,selection,variant);check_response(raw,evidence,budget)
        relative=str(path.relative_to(root));require(source_hashes.get(relative)==file_hash(path),'Response not bound by semantic assessment')
        expected=[{'stage':a['stage'],'attempt':a['number'],'sha256':hashlib.sha256(a['outcome']['raw_output'].encode()).hexdigest()} for a in raw['attempts']]
        require(review.get('response_raw_text_sha256',{}).get(label)==expected,'Raw response semantic hash mismatch')
        values[variant]=raw;all_attempts.extend(raw['attempts'])
        if variant!='full-log':recovery_attempts.extend(raw['attempts'])
    require(rstart.get('evidence_sha256')==values['evidence-only']['evidence_sha256']==values['triage-rca']['evidence_sha256'],'Recovery evidence hash mismatch')
    # Retain/revalidate original failed attempts without substituting them for new B.
    failed,_=metadata(original/'evidence-only.json')
    require(failed.get('run_id')==SMOKE_RUN and failed.get('variant')=='evidence-only' and failed.get('response') is None and len(failed.get('attempts',[]))==2,'Original failed B incomplete')
    require(len(values['full-log']['attempts'])+len(failed['attempts'])==stop['attempts'],'Original smoke attempt count mismatch')
    history=[]
    for a in failed['attempts']:
        require(not a['validated'] and bool(a['validation_errors']),'Original B outcome not failed')
        evidence=_evidence(d,selection,'evidence-only')
        require(json.loads(a['request']['body']['messages'][1]['content'])['evidence']==evidence.payload.model_dump(mode='json'),'Original failed B evidence differs')
        try:validate_response(a['outcome']['raw_output'],RCAResponse,evidence)
        except (ValueError,TypeError):pass
        else:raise ValueError('Original rejected B now validates unexpectedly')
        history.append({'client_request_id':a['client_request_id'],'source':str((original/'evidence-only.json').relative_to(root)),
                        'stage':a['stage'],'number':a['number'],'validated':False,'validation_errors':a['validation_errors'],'usage':a['outcome']['usage'],'latency_seconds':a['outcome']['latency_seconds']})
    all_attempts.extend(failed['attempts']);ids=[a['client_request_id'] for a in all_attempts]
    require(len(ids)==len(set(ids)),'Duplicate/reused provider attempt identity')
    required={str((ledger/'smoke-claim.json').relative_to(root)),str((ledger/CLAIM).relative_to(root)),
              str((original/'started.json').relative_to(root)),str((original/'stopped.json').relative_to(root)),
              str((original/'evidence-only.json').relative_to(root)),str((recovery/'started.json').relative_to(root)),str((recovery/'completed.json').relative_to(root))}
    historical_total=Decimal(0);historical_known=Decimal(0);historical_unknown=0;tokens_in=tokens_out=0
    for a in all_attempts:
        cid=a['client_request_id'];require(isinstance(cid,str) and all(c.isalnum() or c=='-' for c in cid) and bool(cid),'Invalid call identity')
        paths={kind:ledger/f'{kind}-{cid}.json' for kind in ('reservation','request','outcome')}
        reservation,_=metadata(paths['reservation']);request,_=metadata(paths['request']);outcome,_=metadata(paths['outcome'])
        require(reservation['client_request_id']==request['client_request_id']==outcome['client_request_id']==cid,'Ledger call identity mismatch')
        require(request['request']==a['request'] and {k:outcome.get(k) for k in a['outcome']}==a['outcome'],'Ledger request/outcome differs from response')
        require(Decimal(reservation['reserved_usd'])==(Decimal(400000)*Decimal('.75')+Decimal(a['request']['max_output_tokens'])*Decimal('4.50'))/Decimal(1000000),'Ledger reservation differs from call cap')
        usage=outcome['usage'];i,o=usage.get('input_tokens'),usage.get('output_tokens')
        tokens_in+=i if i is not None else 0;tokens_out+=o if o is not None else 0
        if i is not None and o is not None:
            amount=(Decimal(i)*Decimal('.75')+Decimal(o)*Decimal('4.50'))/Decimal(1000000);historical_known+=amount
        else:amount=Decimal(reservation['reserved_usd']);historical_unknown+=1
        historical_total+=amount
        required.update(str(p.relative_to(root)) for p in paths.values())
    require(1<=len(recovery_attempts)<=6 and done.get('new_attempts')==len(recovery_attempts),'Recovery count mismatch')
    calls=sorted(recovery.glob('call-*.json'))
    require([p.name for p in calls]==[f'call-{i:02d}.json' for i in range(1,len(recovery_attempts)+1)],'Recovery call sequence incomplete')
    gross=Decimal(0)
    for path,a in zip(calls,recovery_attempts):
        call,_=metadata(path);reservation,_=metadata(ledger/f"reservation-{a['client_request_id']}.json")
        require(call.get('client_request_id')==a['client_request_id'] and call.get('stage')==a['stage'] and call.get('variant')==('evidence-only' if a in values['evidence-only']['attempts'] else 'triage-rca'),'Recovery call order/identity mismatch')
        require(call.get('reserved_usd')==reservation['reserved_usd'],'Recovery reservation mismatch')
        gross+=Decimal(call['reserved_usd']);require(Decimal(call['cumulative_gross_reservation_usd'])==gross,'Recovery cumulative reservation mismatch')
        required.add(str(path.relative_to(root)))
    require(gross<=Decimal('1.855296') and Decimal(done['recovery_gross_reservation_usd'])==gross,'Recovery gross limit mismatch')
    require(start['budget_before']['reserved_or_completed_calls']==0,'Unexpected pre-study ledger history')
    for snapshot in (done.get('task_budget_after',{}),review.get('shared_ledger',{})):
        require(snapshot.get('reserved_or_completed_calls')==len(all_attempts) and snapshot.get('unknown_or_pending_calls')==historical_unknown,'Historical ledger call/unknown count mismatch')
        require(snapshot.get('known_input_tokens')==tokens_in and snapshot.get('known_output_tokens')==tokens_out,'Historical ledger token totals mismatch')
        require(Decimal(snapshot.get('accounted_usd','NaN'))==historical_total and Decimal(snapshot.get('known_undiscounted_cost_usd','NaN'))==historical_known,'Historical ledger charges mismatch')
        require(Decimal(snapshot.get('remaining_usd','NaN'))==max(Decimal(0),Decimal(20)-historical_total),'Historical budget balance mismatch')
    require(required<=set(source_hashes),'Semantic assessment omits claim/history/ledger bindings')
    history_known=Decimal(0);history_unknown=0
    for a in failed['attempts']:
        u=a['outcome']['usage']
        if u.get('input_tokens') is None or u.get('output_tokens') is None:history_unknown+=1
        else:history_known+=(Decimal(u['input_tokens'])*Decimal('.75')+Decimal(u['output_tokens'])*Decimal('4.50'))/Decimal(1000000)
    return values,{'kind':'recovery-aware-development-admission-v1','assessment':str(assessment),'assessment_sha256':assessment_hash,
        'bound_sources_sha256':source_hashes,'original':str(original),'recovery':str(recovery),'reuse_run_id':SMOKE_RUN,
        'accepted_attempts':sum(len(v['attempts']) for v in values.values()),'prior_failed_attempts':history,
        'qualification_overhead':{'attempts':len(history),'known_conservative_cost_usd':str(history_known),
            'unknown_usage_attempts':history_unknown,'total_cost_usd':None if history_unknown else str(history_known)},
        'qualification_history_note':'Original failed B is retained as development qualification overhead; paired predictions use original A plus first approved recovery B/C. Task ledger includes every call.',
        'repair_policy':POLICY,'budget_before':funds,'semantic_status':review['status'],'semantic_limitations_retained':review['findings'],
        'blinded_human_review_completed':False}
