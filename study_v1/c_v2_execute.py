"""One-shot c-v2-8192-v2: fixed development only, no historical adapter fallback."""
import argparse,asyncio,json,os,re,hashlib
from decimal import Decimal
from time import perf_counter
from pathlib import Path
from logquant.agents.provider import MODEL,OpenAIAdapter,ConservativeCounter
from logquant.agents.prompts import preflight,_body
from logquant.agents.workflow import execute
from evaluation_suite.contracts import Outcome,Truth
from evaluation_suite.scoring import score
from . import budget as historical
from .budget_v2 import summary,amendment_hash
from .c_v2_8192 import budget,admit,PROFILE,engineering_gate
from .data import ROOT,load_data
from .live_checks import LEDGER,saved_inputs,fingerprint
from .development import evidence_for
from .option_one_freeze import development_outcomes
from .run import write

OUTPUT=ROOT/'results/research-study-c-v2-8192-v2'
CLAIM='c-v2-8192-v2-claim.json'
SDK_ADAPTER=OpenAIAdapter
SLOTS=('s007','s008','s009','s011','s012','s013','s016','s017','s018','s019')


class ProfileAdapter(historical.SpendingAdapter):
    """Atomic historical journal with explicit $50/8192 support and stage caps."""
    policy=PROFILE
    def __init__(self,adapter,ledger,output):
        if type(adapter) is not SDK_ADAPTER or adapter.model!=MODEL:raise ValueError('No historical or substitute transport adapter')
        self.adapter=adapter;self.model=MODEL;self.ledger=ledger;self.output=output
        self.cap=Decimal(50);self.input=Decimal('.75');self.output_rate=Decimal('4.50')
        # Historical journal expects self.output as the Decimal output rate.
        self.journal_output=output;self.output=self.output_rate
        self.calls=0;self.seen=set();self.stages=[];self.hard_failure=False
    def bind(self,run):
        if run in self.seen:raise ValueError('Repeated case')
        self.seen.add(run);self.run_id=run;self.stages=[]
    async def generate(self,request,cid):
        expected='triage' if not self.stages else 'rca'
        allowance=8192 if request.stage=='triage' else 2048
        if (request.stage!=expected or len(self.stages)>=2 or self.calls>=20
            or request.max_output_tokens!=allowance or request.repair or request.timeout_seconds!=30
            or request.input_count>390000 or request.input_count+allowance>400000
            or not re.fullmatch(r'[A-Za-z0-9-]+',cid)):
            self.hard_failure=True;raise ValueError('Profile attempt/request admission violated')
        self.calls+=1;self.stages.append(request.stage)
        historical.exclusive(self.journal_output/f'generation-{self.calls:03d}.json',
            {'profile':PROFILE,'run_id':self.run_id,'stage':request.stage,'client_request_id':cid,'output_limit':allowance})
        historical.exclusive(self.ledger/f'admission-{cid}.json',{'profile':PROFILE,'cap_usd':'50','amendment_sha256':amendment_hash(),'client_request_id':cid})
        # Explicitly invoke the original atomic journal, NOT budget_v2's 4096 guard.
        result=await historical.SpendingAdapter.generate(self,request,cid)
        if result.error_code=='local_spending_cap' or result.http_status in (400,401,403,404,422):self.hard_failure=True
        return result


def source_hashes():
    names=['study_v1/c_v2_execute.py','study_v1/c_v2_8192.py','study_v1/budget_v2.py','study_v1/budget.py',
        'docs/validation/2026-11-19-c-v2-8192-amendment.md','docs/validation/2026-11-19-api-budget-amendment.md']
    return {n:hashlib.sha256((ROOT/n).read_bytes()).hexdigest() for n in names}


def admission():
    if OUTPUT.exists() or (LEDGER/CLAIM).exists():raise FileExistsError('C-v2 already claimed/output exists; no implicit resume or renamed rerun')
    previous,bindings=development_outcomes()
    data=[d for d in load_data() if d['split']=='development' and d['category'] is not None]
    if tuple(d['slot'] for d in data)!=SLOTS:raise ValueError('Fixed ten faulty development roster differs')
    _,selections,hashes=saved_inputs(data);counter=ConservativeCounter(MODEL);limits=budget();requests=[]
    for d in data:
        evidence=evidence_for(d,selections[d['run_id']],'triage-rca')
        prior=next(o for o in previous if o.run_id==d['run_id'] and o.variant=='triage-rca')
        b=next(o for o in previous if o.run_id==d['run_id'] and o.variant=='evidence-only')
        if fingerprint(evidence.payload.model_dump(mode='json'))!=prior.evidence_sha256 or b.evidence_sha256!=prior.evidence_sha256:raise ValueError('Matched evidence hash differs')
        request=preflight(evidence,limits,counter)
        requests.append({'slot':d['slot'],'run_id':d['run_id'],'evidence_sha256':prior.evidence_sha256,
            'triage_input':request.input_count,'rca_reserved_input':counter.count_request(_body('rca',evidence,None))+24576})
    receipt={'profile':PROFILE,'budget':limits.model_dump(mode='json'),'budget_admission':admit(LEDGER),
        'inputs':hashes,'prior_bindings':bindings,'source_sha256':source_hashes(),'requests':requests,'maximum_calls':20}
    return receipt,data,selections,previous,counter


def comparison(new,previous,truths):
    ids={t.run_id for t in truths};base=[o for o in previous if o.run_id in ids]
    revised=[o for o in base if o.variant!='triage-rca']+new
    old=score(base,truths)['results'];result=score(revised,truths)['results']
    return {'denominator':10,'B':old['evidence-only'],'C-v1':old['triage-rca'],'C-v2':result['triage-rca']}


async def run(*,check_only=False):
    if not check_only and not os.environ.get('OPENAI_API_KEY'):raise ValueError('Credential missing; no phase claim or calls')
    receipt,data,selections,previous,counter=admission()
    if check_only:return receipt
    # Fresh budget/source admission above precedes exclusive one-shot claim.
    historical.safe_directory(LEDGER,create=True)
    historical.exclusive(LEDGER/CLAIM,{'output':str(OUTPUT),'provenance':receipt})
    OUTPUT.mkdir(parents=True,exist_ok=False);write(OUTPUT/'started.json',receipt)
    results=[];calls=0;stop=None;wrapper=None;adapter=None
    try:
        adapter=OpenAIAdapter(model=MODEL,api_key=os.environ['OPENAI_API_KEY'])
        wrapper=ProfileAdapter(adapter,LEDGER,OUTPUT)
        if type(wrapper) is not ProfileAdapter:raise ValueError('Profile adapter fallback forbidden')
        for d in data:
            if source_hashes()!=receipt['source_sha256']:raise ValueError('Source changed during execution')
            evidence=evidence_for(d,selections[d['run_id']],'triage-rca');wrapper.bind(d['run_id'])
            began=perf_counter();value=await execute(evidence,budget(),counter,wrapper,mode='live')
            write(OUTPUT/d['run_id']/'workflow.json',value.model_dump(mode='json'))
            candidate_ids=tuple(a.candidate.candidate_id for a in sorted(selections[d['run_id']].report.bundles,key=lambda a:(a.candidate.start,a.candidate.candidate_id)))
            o=Outcome(run_id=d['run_id'],variant='triage-rca',status='validated' if value.status=='validated' else 'processing_failure',
                response=value.rca if value.status=='validated' else None,candidate_ids=candidate_ids,selected_candidate=candidate_ids[0],
                attempts=tuple(a.model_dump(mode='json') for a in value.attempts),elapsed_seconds=perf_counter()-began,
                reason=value.terminal_reason,evidence_sha256=fingerprint(evidence.payload.model_dump(mode='json')),usage_is_mocked=False,timing_status=d['timing_status'])
            results.append(o);write(OUTPUT/d['run_id']/'prediction.json',o.model_dump(mode='json'))
            print(json.dumps({'slot':d['slot'],'status':o.status,'attempts':len(o.attempts)}),flush=True)
            if wrapper.hard_failure or value.status=='cancelled' or (value.terminal_reason or '').startswith('unexpected_graph_error'):
                raise ValueError('Hard execution/budget/integrity stop; no retry')
    except BaseException as exc:
        stop=type(exc).__name__ # Never serialize transport exception text/credentials.
    finally:
        calls=wrapper.calls if wrapper else 0
        if adapter is not None:await adapter.close()
    # Save explicit pending evaluation states separately; never invent predictions.
    done={o.run_id for o in results};pending=[d['run_id'] for d in data if d['run_id'] not in done]
    evaluated=results+[Outcome(run_id=r,variant='triage-rca',status='processing_failure',reason='not_executed_after_stop',usage_is_mocked=False) for r in pending]
    write(OUTPUT/'pending-evaluation-only.json',{'pending':pending,'stop':stop})
    mapping=json.loads((ROOT/'results/research-study-prepared-v1/component-label-policy.json').read_bytes())['mapping']
    # Strict schema enum conversion from JSON, after all attempted predictions.
    truths=[Truth.model_validate_json(json.dumps({'run_id':d['run_id'],'category':d['category'],'component':mapping.get(d['category'])})) for d in data]
    write(OUTPUT/'labels-evaluation-only.json',[t.model_dump(mode='json') for t in truths])
    metrics=comparison(evaluated,previous,truths);write(OUTPUT/'comparison.json',metrics)
    goal=engineering_gate([d['run_id'] for d in data],{o.run_id:list(o.attempts) for o in results})
    goal.update(status='completed' if len(results)==10 and stop is None else 'stopped',profile=PROFILE,calls=calls,
        outcomes=len(results),pending=pending,stop=stop,ledger_after=summary(LEDGER))
    write(OUTPUT/('completed.json' if goal['status']=='completed' else 'stopped.json'),goal)
    from .worksheets import generate
    generate(evaluated,data,selections,OUTPUT/'human-review')
    print(json.dumps(goal),flush=True)
    return goal


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check-only',action='store_true');mode.add_argument('--live',action='store_true');a=parser.parse_args()
    result=asyncio.run(run(check_only=a.check_only))
    if a.check_only:print(json.dumps(result))
