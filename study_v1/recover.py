"""One separately authorized s007 B→C recovery; A is linked, never regenerated."""
import argparse,asyncio,hashlib,json,os
from decimal import Decimal
from pathlib import Path
from time import perf_counter
from logquant.agents.provider import MODEL,ConservativeCounter,OpenAIAdapter,ProviderOutcome
from logquant.agents.validation import prepare_evidence
from logquant.agents.prompts import preflight
from evaluation_suite.runners import direct,direct_request,full_evidence
from .data import ROOT,load_data
from .live_checks import LEDGER,SMOKE_RUN,read_config,saved_inputs,fingerprint
from .budget import SpendingAdapter,ledger_summary,exclusive,safe_directory
from .citation_repair import POLICY,feedback,graph_execution
from .review import check_response

ORIGINAL=ROOT/'results/research-study-live-smoke-v1'
OUTPUT=ROOT/'results/research-study-live-recovery-v2'
CLAIM='s007-citation-repair-v2-claim.json'
MAX_RESERVATION=Decimal('1.855296')


def original_links():
    names=('started.json','stopped.json','full-log.json','evidence-only.json')
    hashes={n:hashlib.sha256((ORIGINAL/n).read_bytes()).hexdigest() for n in names}
    stop=json.loads((ORIGINAL/'stopped.json').read_text())
    if stop!={'variant':'evidence-only','reason':'validation/repair allowance exhausted','attempts':3}:raise ValueError('Unexpected predecessor outcome')
    if (ORIGINAL/'completed.json').exists() or (ORIGINAL/'triage-rca.json').exists():raise ValueError('Predecessor scope changed')
    original=json.loads((ORIGINAL/'evidence-only.json').read_text())
    if len(original['attempts'])!=2 or any(a['validated'] for a in original['attempts']):raise ValueError('Original B history differs')
    hashes['smoke-claim.json']=hashlib.sha256((LEDGER/'smoke-claim.json').read_bytes()).hexdigest()
    return hashes


class RecoveryAdapter:
    """Hard six-call and $1.855296 gross-reservation bound; shared ledger unchanged."""
    def __init__(self,adapter,output):
        self.adapter=adapter;self.model=adapter.model;self.output=output
        self.calls=0;self.variant='evidence-only';self.counts={'evidence-only':0,'triage-rca':0};self.gross=Decimal(0)
    async def generate(self,request,cid):
        ceiling=2 if self.variant=='evidence-only' else 4
        reserved=(Decimal(400000)*Decimal('.75')+Decimal(request.max_output_tokens)*Decimal('4.50'))/Decimal(1000000)
        if self.calls>=6 or self.counts[self.variant]>=ceiling or self.gross+reserved>MAX_RESERVATION:
            raise ValueError('Recovery allowance exhausted; no additional transport permitted')
        self.calls+=1;self.counts[self.variant]+=1;self.gross+=reserved
        exclusive(self.output/f'call-{self.calls:02d}.json',{'client_request_id':cid,'variant':self.variant,'stage':request.stage,
            'reserved_usd':str(reserved),'cumulative_gross_reservation_usd':str(self.gross),'feedback_policy':POLICY if request.repair else 'initial-request-unchanged'})
        return await self.adapter.generate(request,cid)


async def run():
    if OUTPUT.exists() or (LEDGER/CLAIM).exists():raise FileExistsError('Recovery already claimed; no rerun or alternate output')
    if not os.environ.get('OPENAI_API_KEY'):raise ValueError('Secure OPENAI_API_KEY unavailable; recovery remains unexecuted')
    config,budget=read_config();counter=ConservativeCounter(MODEL);links=original_links()
    data=load_data();method,selections,hashes=saved_inputs(data)
    predecessor=json.loads((ORIGINAL/'started.json').read_text())
    if predecessor['input_fingerprint']!=fingerprint(hashes) or predecessor['config']!=config:raise ValueError('Original inputs/config changed')
    d=next(x for x in data if x['slot']=='s007' and x['run_id']==SMOKE_RUN);selection=selections[SMOKE_RUN]
    audit=min(selection.report.bundles,key=lambda a:(a.candidate.start,a.candidate.candidate_id))
    payload=next(p for p in selection.payloads if p.candidate_id==audit.candidate.candidate_id);evidence=prepare_evidence(payload,audit)
    b_original=json.loads((ORIGINAL/'evidence-only.json').read_text())
    for a in b_original['attempts']:
        if json.loads(a['request']['body']['messages'][1]['content'])['evidence']!=payload.model_dump(mode='json'):raise ValueError('B evidence changed')
    # Revalidate A locally but never call its provider again.
    check_response(json.loads((ORIGINAL/'full-log.json').read_text()),full_evidence(d['ingestion'],SMOKE_RUN),budget)
    initial=direct_request(evidence,budget,counter)
    if initial.body.model_dump(mode='json')!=b_original['attempts'][0]['request']['body']:raise ValueError('Initial B prompt/schema changed')
    preflight(evidence,budget,counter)
    funds=ledger_summary(LEDGER)
    if Decimal(funds['remaining_usd'])<MAX_RESERVATION:raise ValueError('Insufficient task headroom for bounded recovery')
    sources=[Path(__file__),Path(__file__).with_name('citation_repair.py'),ROOT/'evaluation_suite/runners.py',ROOT/'src/logquant/agents/workflow.py',ROOT/'src/logquant/agents/validation.py']
    record={'authorization':'Owner-authorized separately versioned recovery; <=6 calls; <=$1.855296 gross additional reservations',
        'policy':POLICY,'predecessor':str(ORIGINAL),'predecessor_sha256':links,'reuse_A':True,
        'inputs_sha256':hashes,'evidence_sha256':fingerprint(payload.model_dump(mode='json')),
        'budgets':config,'task_budget_before':funds,'source_sha256':{str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sources},
        'semantic_qualification':'pending','human_review_completed':False,'causal_feedback_effect':'not established'}
    safe_directory(LEDGER,create=False)
    exclusive(LEDGER/CLAIM,{'output':str(OUTPUT),'authorization':record['authorization'],'predecessor_sha256':links})
    OUTPUT.mkdir(exist_ok=False);exclusive(OUTPUT/'started.json',record)
    actual=OpenAIAdapter(model=MODEL,api_key=os.environ['OPENAI_API_KEY'])
    wrapper=RecoveryAdapter(SpendingAdapter(actual,LEDGER),OUTPUT)
    try:
        for variant in ('evidence-only','triage-rca'):
            wrapper.variant=variant;start=perf_counter()
            if variant=='evidence-only':response,attempts,reason=await direct(evidence,budget,counter,wrapper,repair_feedback_factory=feedback)
            else:
                result=await graph_execution()(evidence,budget,counter,wrapper,mode='live')
                response=result.rca if result.status=='validated' else None
                attempts=tuple(a.model_dump(mode='json') for a in result.attempts);reason=result.terminal_reason
            exclusive(OUTPUT/f'{variant}.json',{'run_id':SMOKE_RUN,'variant':variant,'response':response.model_dump(mode='json') if response else None,
                'attempts':attempts,'terminal_reason':reason,'elapsed_seconds':perf_counter()-start,'usage_is_mocked':False,
                'evidence_sha256':record['evidence_sha256'],'repair_feedback_policy':POLICY})
            if response is None:
                exclusive(OUTPUT/'stopped.json',{'variant':variant,'reason':reason,'new_attempts':wrapper.calls,
                    'recovery_gross_reservation_usd':str(wrapper.gross),'task_budget_after':ledger_summary(LEDGER)})
                return 'stopped'
        exclusive(OUTPUT/'completed.json',{'status':'recovery-structurally-validated','new_attempts':wrapper.calls,
            'recovery_gross_reservation_usd':str(wrapper.gross),'task_budget_after':ledger_summary(LEDGER),
            'reuse_A_sha256':links['full-log.json'],'semantic_qualification':'pending','human_review_completed':False})
        return 'recovery-structurally-validated'
    finally:await actual.close()


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--live',action='store_true',required=True);p.parse_args()
    result=asyncio.run(run());print(json.dumps({'phase':POLICY,'status':result,'output':str(OUTPUT)}))
if __name__=='__main__':main()
