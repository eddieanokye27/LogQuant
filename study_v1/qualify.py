"""One s007 live smoke. Dry mode admits saved development requests without generation."""
import argparse,asyncio,json,os
from pathlib import Path
from time import perf_counter
from logquant.agents.provider import MODEL,OpenAIAdapter,ConservativeCounter
from logquant.agents.validation import prepare_evidence
from logquant.agents.workflow import execute
from evaluation_suite.runners import full_evidence,direct,direct_request
from .budget import SpendingAdapter,ledger_summary,exclusive
from .data import load_data,ROOT
from .run import write
from .live_checks import read_config,saved_inputs,claim_phase,fingerprint,SMOKE_RUN,LEDGER

async def run(output,live):
    config,budget=read_config()
    if output.exists():raise FileExistsError('Output must be new; no automatic rerun')
    if live and not os.environ.get('OPENAI_API_KEY'):raise ValueError('Secure OPENAI_API_KEY environment variable required')
    counter=ConservativeCounter(MODEL);data=load_data();method,selections,hashes=saved_inputs(data)
    funds=ledger_summary(LEDGER)
    if live:
        data=[d for d in data if d['slot']=='s007' and d['run_id']==SMOKE_RUN]
        if len(data)!=1:raise ValueError('Exact smoke case missing')
    provenance={'config':config,'selected_method':method,'live':live,'inputs_sha256':hashes,
                'input_fingerprint':fingerprint(hashes),'budget_before':funds}
    if live:claim_phase('smoke',output,provenance)
    output.mkdir(parents=True,exist_ok=False);write(output/'started.json',provenance)
    admissions=[];total=0;completed=[]
    for d in data:
        if d['split']!='development':continue
        selection=selections[d['run_id']];full=full_evidence(d['ingestion'],d['run_id'])
        for variant in ('full-log','evidence-only','triage-rca'):
            evidence=full
            if variant!='full-log':
                if not selection.payloads:
                    admissions.append({'slot':d['slot'],'variant':variant,'state':'no_candidate','calls':0});continue
                audit=min(selection.report.bundles,key=lambda a:(a.candidate.start,a.candidate.candidate_id))
                payload=next(p for p in selection.payloads if p.candidate_id==audit.candidate.candidate_id)
                evidence=prepare_evidence(payload,audit)
            try:
                if variant=='triage-rca':
                    from logquant.agents.prompts import preflight
                    request=preflight(evidence,budget,counter)
                else:request=direct_request(evidence,budget,counter)
                admission=dict(slot=d['slot'],run_id=d['run_id'],variant=variant,state='admitted',input_estimate=request.input_count)
            except ValueError as exc:admission=dict(slot=d['slot'],variant=variant,state='oversized',reason=str(exc))
            admissions.append(admission)
            if not live:continue
            if admission['state']!='admitted':
                write(output/'stopped.json',admission);write(output/'admissions.json',admissions);return
            adapter=OpenAIAdapter(model=MODEL,api_key=os.environ['OPENAI_API_KEY'])
            wrapper=SpendingAdapter(adapter,LEDGER);started=perf_counter()
            try:
                if variant=='triage-rca':
                    value=await execute(evidence,budget,counter,wrapper,mode='live');response=value.rca if value.status=='validated' else None
                    attempts=tuple(a.model_dump(mode='json') for a in value.attempts);reason=value.terminal_reason
                else:response,attempts,reason=await direct(evidence,budget,counter,wrapper)
            finally:await adapter.close()
            total+=len(attempts)
            value={'run_id':d['run_id'],'variant':variant,'response':response.model_dump(mode='json') if response else None,
                'attempts':attempts,'terminal_reason':reason,'elapsed_seconds':perf_counter()-started,'usage_is_mocked':False,
                'evidence_sha256':fingerprint(evidence.payload.model_dump(mode='json'))}
            write(output/f'{variant}.json',value);completed.append(variant)
            if response is None or total>8:
                write(output/'stopped.json',{'variant':variant,'reason':reason or 'Attempt cap exceeded','attempts':total})
                write(output/'admissions.json',admissions);return
    write(output/'admissions.json',admissions)
    if live and (completed!=config['smoke']['variants'] or total>8):raise ValueError('Incomplete smoke; cannot qualify')
    write(output/'completed.json',{'live':live,'status':'smoke-completed' if live else 'local-admission-only',
        'research_performance':False,'attempts':total,'input_fingerprint':fingerprint(hashes),'semantic_review':'pending',
        'budget_after':ledger_summary(LEDGER)})

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output-dir',type=Path,required=True);p.add_argument('--live',action='store_true');a=p.parse_args()
    asyncio.run(run(a.output_dir,a.live))
    name='completed.json' if (a.output_dir/'completed.json').exists() else 'stopped.json'
    value=json.loads((a.output_dir/name).read_text())
    print(json.dumps({'phase':'s007-live-smoke' if a.live else 'local-admission','status':value.get('status','stopped'),'attempts':value.get('attempts'),'report':str(a.output_dir/name)}))
if __name__=='__main__':main()
