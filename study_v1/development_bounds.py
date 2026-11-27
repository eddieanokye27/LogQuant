"""Saved-evidence admission plan and upper-bound generation allowance."""
from decimal import Decimal
from evaluation_suite.runners import full_evidence,direct_request
from logquant.agents.prompts import preflight
from .live_checks import SMOKE_RUN
from .budget import exclusive

RATE=Decimal('0.309216') # full 400k input envelope + 2048 output, fixed approved rates


def plan(data,selections,budget,counter):
    from .development import evidence_for
    rows=[]
    for d in data:
        selection=selections[d['run_id']]
        for variant in ('full-log','evidence-only','triage-rca'):
            row={'run_id':d['run_id'],'slot':d['slot'],'variant':variant,'maximum_calls':0}
            if d['run_id']==SMOKE_RUN:row['state']='reuse-reviewed-s007'
            elif variant!='full-log' and not selection.payloads:row['state']='no_candidate'
            else:
                evidence=evidence_for(d,selection,variant)
                try:
                    request=preflight(evidence,budget,counter) if variant=='triage-rca' else direct_request(evidence,budget,counter)
                except ValueError as exc:
                    if 'cannot fit' not in str(exc):raise
                    row.update(state='context_overflow',reason=str(exc))
                else:row.update(state='admitted',maximum_calls=(1+budget.max_repair_attempts)*(2 if variant=='triage-rca' else 1),input_estimate=request.input_count)
            rows.append(row)
    maximum=sum(r['maximum_calls'] for r in rows)
    return {'cost_scope':'first candidate only; original A/recovery B/C reused; no generation on context overflow/no candidate',
            'rows':rows,'maximum_additional_calls':maximum,'maximum_gross_reservation_usd':str(maximum*RATE)}


class Bound:
    def __init__(self,maximum,output):
        self.maximum=maximum;self.output=output;self.calls=0;self.gross=Decimal(0);self.adapter=None;self.model=None
    def bind(self,adapter,run_id,variant):
        self.adapter=adapter;self.model=adapter.model;self.run_id=run_id;self.variant=variant
    async def generate(self,request,cid):
        if self.calls>=self.maximum or request.max_output_tokens!=2048:raise ValueError('Development call/output bound exceeded')
        self.calls+=1;self.gross+=RATE
        exclusive(self.output/f'generation-{self.calls:03d}.json',{'client_request_id':cid,'run_id':self.run_id,
            'variant':self.variant,'stage':request.stage,'gross_reservation_usd':str(RATE),'cumulative_gross_reservation_usd':str(self.gross)})
        return await self.adapter.generate(request,cid)
