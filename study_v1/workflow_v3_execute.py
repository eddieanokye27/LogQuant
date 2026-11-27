"""Single authorized C-v3/A2 development pass. No held-out loader or refitting."""
import argparse,asyncio,hashlib,json,os,re
from decimal import Decimal
from time import perf_counter
from pathlib import Path
from logquant.agents.provider import MODEL,OpenAIAdapter,ConservativeCounter
from evaluation_suite.contracts import Outcome,Truth
from evaluation_suite.scoring import score
from evaluation_suite.runners import full_evidence
from . import workflow_v3 as fix,budget as journal
from .budget_v2 import summary,amendment_hash
from .c_v2_execute import ProfileAdapter as PriorAdapter,SLOTS
from .data import ROOT,load_data
from .live_checks import LEDGER,saved_inputs,fingerprint
from .development import evidence_for
from .option_one_freeze import development_outcomes
from .run import write

PROFILE='workflow-v3-A2-development-v1'
OUTPUT=ROOT/'results/research-workflow-v3-A2-development-v1'
CLAIM=PROFILE+'-claim.json'
MAXIMUM=Decimal('12.603168')


class Adapter(PriorAdapter):
    policy=PROFILE
    def __init__(self,*args):
        super().__init__(*args);self.gross=Decimal(0);self.arm_calls={'C-v3':0,'A2':0}
    def bind_case(self,arm,rid,chunks=1):
        key=(arm,rid)
        if arm not in self.arm_calls or key in self.seen:raise ValueError('Unknown/repeated case')
        self.seen.add(key);self.arm=arm;self.run_id=rid;self.stages=[];self.chunks=chunks
    async def generate(self,request,cid):
        index=len(self.stages);c=self.arm=='C-v3'
        version=('triage-citation-timeline-v2' if index==0 else 'rca-output-v2') if c else ('full-rca-wire-v2' if index<self.chunks else 'full-rca-reduce-v1')
        stage='triage' if c and index==0 else 'rca';out=8192 if stage=='triage' else 4096;timeout=60 if stage=='triage' else 30
        amount=(Decimal(400000)*Decimal('.75')+Decimal(out)*Decimal('4.50'))/Decimal(1000000)
        if (type(request) is not fix.Request or request.prompt_version!=version or request.stage!=stage
            or index>=(2 if c else self.chunks+(self.chunks>1)) or self.calls>=39
            or self.arm_calls[self.arm]>=(20 if c else 19) or self.gross+amount>MAXIMUM
            or request.max_output_tokens!=out or request.timeout_seconds!=timeout or request.repair
            or request.input_count>390000 or request.input_count+out>400000 or not re.fullmatch(r'[A-Za-z0-9-]+',cid)):
            self.hard_failure=True;raise ValueError('Authorized profile/call/cost admission violated')
        self.calls+=1;self.arm_calls[self.arm]+=1;self.gross+=amount;self.stages.append(stage)
        journal.exclusive(self.journal_output/f'generation-{self.calls:03d}.json',{'profile':PROFILE,'arm':self.arm,'run_id':self.run_id,
            'stage':stage,'client_request_id':cid,'gross_reservation_usd':str(amount),'cumulative_gross_usd':str(self.gross)})
        journal.exclusive(self.ledger/f'admission-{cid}.json',{'profile':PROFILE,'cap_usd':'50','amendment_sha256':amendment_hash(),'client_request_id':cid})
        value=await journal.SpendingAdapter.generate(self,request,cid)
        if value.error_code=='local_spending_cap' or value.http_status in (400,401,403,404,422) or value.status=='cancelled':self.hard_failure=True
        return value


def sources():
    names=['study_v1/workflow_v3.py','study_v1/workflow_v3_execute.py','study_v1/c_v2_execute.py','study_v1/budget.py','study_v1/budget_v2.py',
        'docs/validation/2026-11-19-workflow-v3-fixes.md','docs/validation/2026-11-19-api-budget-amendment.md']
    return {n:hashlib.sha256((ROOT/n).read_bytes()).hexdigest() for n in names}


def admission():
    if OUTPUT.exists() or (LEDGER/CLAIM).exists():raise FileExistsError('Pass already claimed/output exists; no renamed rerun or automatic resume')
    previous,bindings=development_outcomes()
    data=[d for d in load_data() if d['split']=='development']
    if tuple(d['slot'] for d in data)!=tuple(f's{i:03}' for i in range(7,20)):raise ValueError('Thirteen-case roster differs')
    if tuple(d['slot'] for d in data if d['category'] is not None)!=SLOTS:raise ValueError('Ten-case C roster differs')
    _,selections,hashes=saved_inputs(data);counter=ConservativeCounter(MODEL)
    plan=json.loads((ROOT/'results/workflow-v3-preparation-v1/plan.json').read_bytes());a_rows=[];c_rows=[];chunks={}
    for d in data:
        full=full_evidence(d['ingestion'],d['run_id']);parts=fix.full_chunks(full,counter);chunks[d['run_id']]=parts
        expected=next(r for r in plan['profiles']['A2-full-log-chunked']['cases'] if r['slot']==d['slot'])
        ids=[[e.citation.line_id for e in part.payload.evidence] for part in parts]
        if expected['run_id']!=d['run_id'] or expected['line_ids_by_chunk']!=ids:raise ValueError('Original complete-log partition changed')
        a_rows.append({'slot':d['slot'],'run_id':d['run_id'],'chunks':len(parts),'maximum_calls':len(parts)+(len(parts)>1),'line_ids_by_chunk':ids,
            'chunk_inputs':[fix.full_request(p,counter).input_count for p in parts]})
        if d['category'] is not None:
            evidence=evidence_for(d,selections[d['run_id']],'triage-rca');fix.preflight(evidence,fix.limits(),counter)
            old=next(o for o in previous if o.run_id==d['run_id'] and o.variant=='triage-rca')
            if fingerprint(evidence.payload.model_dump(mode='json'))!=old.evidence_sha256:raise ValueError('Original C evidence changed')
            c_rows.append({'slot':d['slot'],'run_id':d['run_id'],'evidence_sha256':old.evidence_sha256})
    if sum(r['maximum_calls'] for r in a_rows)!=19:raise ValueError('A2 call bound changed')
    return {'profile':PROFILE,'source_sha256':sources(),'previous_bindings':bindings,'inputs_sha256':hashes,
        'budget':fix.limits().model_dump(mode='json'),'C_triage_timeout_seconds':60,'C_cases':c_rows,'A2_cases':a_rows,
        'admission':fix.development_admission(LEDGER)},data,selections,previous,counter,chunks


def evaluated(results,data,arm):
    variant='triage-rca' if arm=='C-v3' else 'full-log';lookup={o.run_id:o for o in results}
    return [lookup.get(d['run_id']) or Outcome(run_id=d['run_id'],variant=variant,status='processing_failure',
        reason='not_executed_after_stop',usage_is_mocked=False,timing_status=d['timing_status']) for d in data]


async def run(*,check_only=False):
    if not check_only and not os.environ.get('OPENAI_API_KEY'):raise ValueError('Credential absent; no claim or provider calls')
    receipt,data,selections,previous,counter,chunks=admission()
    if check_only:return receipt
    journal.safe_directory(LEDGER,create=True);journal.exclusive(LEDGER/CLAIM,{'output':str(OUTPUT),'provenance':receipt})
    OUTPUT.mkdir(parents=True,exist_ok=False);write(OUTPUT/'started.json',receipt)
    results={'C-v3':[],'A2':[]};stop=None;sdk=None;adapter=None;triages={};active=None
    try:
        sdk=OpenAIAdapter(model=MODEL,api_key=os.environ['OPENAI_API_KEY']);adapter=Adapter(sdk,LEDGER,OUTPUT)
        if type(adapter) is not Adapter:raise ValueError('Adapter fallback forbidden')
        for arm in ('C-v3','A2'):
            for d in data:
                if arm=='C-v3' and d['category'] is None:continue
                if sources()!=receipt['source_sha256']:raise ValueError('Source changed during pass')
                parts=chunks[d['run_id']];adapter.bind_case(arm,d['run_id'],len(parts));began=perf_counter()
                active={'arm':arm,'run_id':d['run_id'],'slot':d['slot']}
                if arm=='C-v3':
                    evidence=evidence_for(d,selections[d['run_id']],'triage-rca')
                    value=await fix.graph_execution()(evidence,fix.limits(),counter,adapter,mode='live')
                    write(OUTPUT/arm/d['run_id']/'workflow.json',value.model_dump(mode='json'))
                    attempts=tuple(a.model_dump(mode='json') for a in value.attempts);response=value.rca if value.status=='validated' else None
                    triages[d['run_id']]=value.triage is not None;reason=value.terminal_reason
                    ids=tuple(a.candidate.candidate_id for a in sorted(selections[d['run_id']].report.bundles,key=lambda a:(a.candidate.start,a.candidate.candidate_id)))
                    o=Outcome(run_id=d['run_id'],variant='triage-rca',status='validated' if response else 'processing_failure',response=response,attempts=attempts,
                        candidate_ids=ids,selected_candidate=ids[0],reason=reason,elapsed_seconds=perf_counter()-began,
                        evidence_sha256=fingerprint(evidence.payload.model_dump(mode='json')),usage_is_mocked=False,timing_status=d['timing_status'])
                    if value.status=='cancelled' or (reason or '').startswith('unexpected_graph_error'):adapter.hard_failure=True
                else:
                    # The helper deterministically recomputes/verifies exactly the admitted partition.
                    value=await fix.execute_full(full_evidence(d['ingestion'],d['run_id']),counter,adapter)
                    raw={**value,'response':value['response'].model_dump(mode='json') if value['response'] else None}
                    write(OUTPUT/arm/d['run_id']/'workflow.json',raw)
                    attempts=tuple({**a,'stage':'rca','number':i+1} for i,a in enumerate(value['attempts']))
                    reason=value.get('reason') or (None if value['status']=='validated' else 'chunk_or_reducer_failed')
                    o=Outcome(run_id=d['run_id'],variant='full-log',status=value['status'],response=value['response'],attempts=attempts,
                        reason=reason,elapsed_seconds=perf_counter()-began,usage_is_mocked=False,timing_status=d['timing_status'])
                results[arm].append(o);write(OUTPUT/arm/d['run_id']/'prediction.json',o.model_dump(mode='json'))
                print(json.dumps({'arm':arm,'slot':d['slot'],'status':o.status,'calls':len(o.attempts)}),flush=True)
                if adapter.hard_failure:raise ValueError('Hard execution/integrity/budget failure')
    except BaseException as exc:
        stop=type(exc).__name__
        write(OUTPUT/'hard-stop.json',{'error_type':stop,'active_case':active,
            'reason':'Source changed' if isinstance(exc,ValueError) and str(exc)=='Source changed during pass' else 'Execution/budget/integrity interruption; retain journals, do not retry',
            'attempts_dispatched':adapter.calls if adapter else 0})
    finally:
        if sdk is not None:await sdk.close()
    # Evaluate only after every attempted prediction is persisted; pending states are not fake predictions.
    mapping=json.loads((ROOT/'results/research-study-prepared-v1/component-label-policy.json').read_bytes())['mapping']
    truths=[Truth.model_validate_json(json.dumps({'run_id':d['run_id'],'category':d['category'],'component':mapping.get(d['category'])})) for d in data]
    write(OUTPUT/'labels-evaluation-only.json',[t.model_dump(mode='json') for t in truths])
    a=evaluated(results['A2'],data,'A2');faulty=[d for d in data if d['category'] is not None];c=evaluated(results['C-v3'],faulty,'C-v3')
    # Healthy C cases retain explicit no-candidate states, with no new agent claim.
    c+= [o for o in previous if o.variant=='triage-rca' and o.run_id not in {d['run_id'] for d in faulty}]
    b=[o for o in previous if o.variant=='evidence-only'];metrics=score(a+b+c,truths)
    write(OUTPUT/'metrics.json',metrics);write(OUTPUT/'pending-evaluation-only.json',{'stop':stop,'C_missing':[d['run_id'] for d in faulty if d['run_id'] not in {o.run_id for o in results['C-v3']}],
        'A_missing':[d['run_id'] for d in data if d['run_id'] not in {o.run_id for o in results['A2']}]})
    complete=len(results['C-v3'])==10 and len(results['A2'])==13 and stop is None
    summary_result={'status':'completed' if complete else 'stopped','profile':PROFILE,'stop':stop,
        'attempted_cases':{arm:len(v) for arm,v in results.items()},'calls':adapter.calls if adapter else 0,'gross_reservation_usd':str(adapter.gross) if adapter else '0',
        'C_triage_valid':sum(triages.values()),'C_final_valid':sum(o.status=='validated' for o in results['C-v3']),
        'A_final_valid':sum(o.status=='validated' for o in results['A2']),'ledger_after':summary(LEDGER)}
    write(OUTPUT/('completed.json' if complete else 'stopped.json'),summary_result)
    from .worksheets import generate
    generate(a,data,selections,OUTPUT/'A2'/'human-review');generate(c,data,selections,OUTPUT/'C-v3'/'human-review')
    print(json.dumps(summary_result),flush=True);return summary_result


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);g=p.add_mutually_exclusive_group(required=True);g.add_argument('--check-only',action='store_true');g.add_argument('--live',action='store_true');args=p.parse_args()
    result=asyncio.run(run(check_only=args.check_only))
    if args.check_only:print(json.dumps(result))
