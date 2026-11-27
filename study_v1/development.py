"""Paired development execution; reuse reviewed s007 smoke without regeneration."""
import argparse,asyncio,json,os
from decimal import Decimal
from pathlib import Path
from time import perf_counter
from logquant.agents.contracts import Category
from logquant.agents.provider import MODEL,ConservativeCounter,OpenAIAdapter
from logquant.agents.validation import prepare_evidence
from logquant.agents.workflow import execute
from evaluation_suite.runners import full_evidence,direct
from evaluation_suite.contracts import Outcome,Truth,VARIANTS
from evaluation_suite.scoring import score
from evaluation_suite.reporting import render
from .data import load_data,ROOT
from .run import write
from .budget import SpendingAdapter,ledger_summary
from .live_checks import read_config,saved_inputs,claim_phase,fingerprint,SMOKE_RUN,LEDGER
from .review import require_semantic_review,check_response,smoke_hashes


def evidence_for(d,selection,variant):
    if variant=='full-log':return full_evidence(d['ingestion'],d['run_id'])
    audit=min(selection.report.bundles,key=lambda a:(a.candidate.start,a.candidate.candidate_id))
    payload=next(p for p in selection.payloads if p.candidate_id==audit.candidate.candidate_id)
    return prepare_evidence(payload,audit)


def reviewed_smoke(smoke,semantic_review,data,selections,hashes,budget,config):
    done=json.loads((smoke/'completed.json').read_text());started=json.loads((smoke/'started.json').read_text())
    if done.get('status')!='smoke-completed' or done.get('live') is not True:raise ValueError('Successful live smoke required')
    if done.get('input_fingerprint')!=fingerprint(hashes) or started.get('config')!=config:raise ValueError('Smoke inputs/config changed')
    require_semantic_review(semantic_review,smoke)
    d=next(d for d in data if d['run_id']==SMOKE_RUN);values={};calls=0
    for variant in VARIANTS:
        raw=json.loads((smoke/f'{variant}.json').read_text());evidence=evidence_for(d,selections[d['run_id']],variant)
        check_response(raw,evidence,budget);values[variant]=raw;calls+=len(raw['attempts'])
    if calls>8 or done['attempts']!=calls:raise ValueError('Smoke global call cap/accounting mismatch')
    return values


async def run(output,smoke,semantic_review,*,recovery=None,check_only=False,protocol=None):
    if output.exists():raise FileExistsError('Output already exists; no implicit resume')
    if not check_only and not os.environ.get('OPENAI_API_KEY'):raise ValueError('Secure environment credential required')
    config,budget=read_config();counter=ConservativeCounter(MODEL)
    data=[d for d in load_data() if d['split']=='development'];method,selections,hashes=saved_inputs(data)
    if (LEDGER/'development-claim.json').exists():raise FileExistsError('Development already claimed; no repeat or alternative output')
    if recovery is not None:
        from .recovery_admission import admit
        reuse,handoff=admit(smoke,recovery,semantic_review,data,selections,hashes,budget,config)
        binding={'recovery_handoff':handoff};policy=handoff['repair_policy']
    else:
        reuse=reviewed_smoke(smoke,semantic_review,data,selections,hashes,budget,config)
        binding={'smoke_sha256':smoke_hashes(smoke)};policy='original-repair-v1'
    amendment=None
    if protocol is not None:
        if protocol!='option-one-v1' or recovery is None:raise ValueError('Option 1 requires exact recovery-aware admission')
        from .option_one import load_protocol,require_release,require_first_attempt_reuse
        config,budget,amendment=load_protocol()
        release=require_release()
        require_first_attempt_reuse(reuse)
        binding['option_one_release_sha256']=release
        policy='no-structured-repairs-option-one-v1'
    from .development_bounds import plan,Bound
    admission=plan(data,selections,budget,counter)
    funds=ledger_summary(LEDGER)
    if Decimal(funds['remaining_usd'])<Decimal(admission['maximum_gross_reservation_usd']):
        raise ValueError('Insufficient task budget for complete bounded development admission')
    if amendment is not None:
        if admission['maximum_additional_calls']!=config['phase_limits']['development']:raise ValueError('Frozen development admission differs')
        from .option_one import budget_admission
        admission['combined_budget']=budget_admission(funds,admission['maximum_additional_calls'])
    provenance={'config':config,'method':method,'scope':'development-only',**binding,
                'inputs_sha256':hashes,'reuse_smoke_run':SMOKE_RUN,'budget_before':funds,
                'protocol':protocol,
                'repair_policy':policy,'admission':admission}
    if check_only:
        return {'eligible':True,'provider_execution':False,'maximum_additional_calls':admission['maximum_additional_calls'],
                'maximum_gross_reservation_usd':admission['maximum_gross_reservation_usd'],
                'remaining_after_maximum_reservation_usd':str(Decimal(funds['remaining_usd'])-Decimal(admission['maximum_gross_reservation_usd'])),
                'budget':funds,'s007_generation_calls':0,'repair_policy':policy,
                'combined_budget':admission.get('combined_budget')}
    claim_phase('development',output,provenance)
    output.mkdir(parents=True,exist_ok=False);write(output/'started.json',provenance)
    outcomes=[];reused=0;new_attempts=0
    bound=Bound(admission['maximum_additional_calls'],output)
    planned={(r['run_id'],r['variant']):r for r in admission['rows']}
    from .citation_repair import feedback,graph_execution
    execute_graph=graph_execution() if recovery is not None else execute
    for d in data:
        selection=selections[d['run_id']];audits=sorted(selection.report.bundles,key=lambda a:(a.candidate.start,a.candidate.candidate_id))
        ids=tuple(a.candidate.candidate_id for a in audits)
        for variant in VARIANTS:
            started=perf_counter();common=dict(run_id=d['run_id'],variant=variant,usage_is_mocked=False,
                timing_status=d['timing_status'],candidate_ids=ids if variant!='full-log' else (),selected_candidate=ids[0] if ids and variant!='full-log' else None)
            origin='development-execution'
            if d['run_id']==SMOKE_RUN:
                raw=reuse[variant]
                result=Outcome.model_validate_json(json.dumps({**common,'status':'validated','response':raw['response'],
                    'attempts':raw['attempts'],'elapsed_seconds':raw['elapsed_seconds'],'evidence_sha256':raw['evidence_sha256']}))
                reused+=len(result.attempts);origin='original-A-recovery-BC-reuse' if recovery is not None else 'reviewed-smoke-reuse'
            elif variant!='full-log' and not ids:result=Outcome(**common,status='no_candidate')
            elif planned[(d['run_id'],variant)]['state']=='context_overflow':
                result=Outcome(**common,status='processing_failure',reason=planned[(d['run_id'],variant)]['reason'])
            else:
                adapter=OpenAIAdapter(model=MODEL,api_key=os.environ['OPENAI_API_KEY']);wrapper=SpendingAdapter(adapter,LEDGER)
                bound.bind(wrapper,d['run_id'],variant)
                try:
                    evidence=evidence_for(d,selection,variant)
                    if variant=='triage-rca':
                        value=await execute_graph(evidence,budget,counter,bound,mode='live');response=value.rca if value.status=='validated' else None
                        attempts=tuple(a.model_dump(mode='json') for a in value.attempts);reason=value.terminal_reason
                    else:response,attempts,reason=await direct(evidence,budget,counter,bound,repair_feedback_factory=feedback if recovery is not None else None)
                    new_attempts+=len(attempts)
                    result=Outcome(**common,status='validated' if response else 'processing_failure',response=response,
                        attempts=attempts,reason=reason,evidence_sha256=fingerprint(evidence.payload.model_dump(mode='json')),elapsed_seconds=perf_counter()-started)
                except (ValueError,StopIteration) as exc:result=Outcome(**common,status='processing_failure',reason=str(exc),elapsed_seconds=perf_counter()-started)
                finally:await adapter.close()
            outcomes.append(result);write(output/d['run_id']/f'{variant}.json',result.model_dump(mode='json'))
            write(output/d['run_id']/f'{variant}-provenance.json',{'origin':origin,'smoke_sha256':provenance.get('smoke_sha256') if origin=='reviewed-smoke-reuse' else None,
                'recovery_handoff_assessment_sha256':binding['recovery_handoff']['assessment_sha256'] if origin=='original-A-recovery-BC-reuse' else None})
    # Evaluation-only join happens after ALL predictions were saved.
    mapping=json.loads((ROOT/'results/research-study-prepared-v1/component-label-policy.json').read_text())['mapping']
    truths=[Truth(run_id=d['run_id'],category=Category(d['category']) if d['category'] else None,component=mapping.get(d['category'])) for d in data]
    write(output/'labels-evaluation-only.json',[t.model_dump(mode='json') for t in truths])
    write(output/'metrics-development.json',score(outcomes,truths))
    if recovery is not None:
        write(output/'qualification-history-evaluation-only.json',handoff)
    write(output/'campaign-usage-accounting.json',{'scope':'paired prediction attempts plus separately retained qualification overhead; no independent-incident inflation',
        'paired_prediction_attempts':sum(len(o.attempts) for o in outcomes),'reused_prediction_attempts':reused,
        'qualification_failed_B_attempts':handoff['prior_failed_attempts'] if recovery is not None else [],
        'qualification_overhead':handoff['qualification_overhead'] if recovery is not None else None,
        'task_ledger_before':funds,'task_ledger_after':ledger_summary(LEDGER)})
    with (output/'report-development.md').open('x') as f:f.write(render(outcomes,truths,purpose='research'))
    from .worksheets import generate
    generate(outcomes,data,selections,output/'human-review')
    write(output/'completed.json',{'status':'completed','scope':'development-not-held-out','outcomes':len(outcomes),
        'reused_smoke_attempts':reused,'new_generation_attempts':new_attempts,'generation_requests':bound.calls,'maximum_additional_calls':bound.maximum,
        'gross_additional_reservation_usd':str(bound.gross),'budget_after':ledger_summary(LEDGER)})

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--smoke-dir',type=Path,required=True);p.add_argument('--output-dir',type=Path,required=True);p.add_argument('--semantic-review',type=Path,required=True);p.add_argument('--recovery-dir',type=Path);p.add_argument('--check-only',action='store_true');p.add_argument('--protocol',choices=['option-one-v1']);a=p.parse_args()
    result=asyncio.run(run(a.output_dir,a.smoke_dir,a.semantic_review,recovery=a.recovery_dir,check_only=a.check_only,protocol=a.protocol))
    if a.check_only:print(json.dumps(result))
