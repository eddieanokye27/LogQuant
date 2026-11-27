"""All-case scoring and paired results; labels join only persisted predictions."""
from collections import Counter
from decimal import Decimal
from evaluation_suite.contracts import VARIANTS
from evaluation_suite.scoring import score,ratio

NAMES={'full-log':'A2-v3','evidence-only':'B-final-v1','triage-rca':'C-final-v1'}


def cost(attempts):
    known=Decimal(0);reserved=Decimal(0);unknown=0
    for a in attempts:
        u=a['outcome']['usage'];i=u['input_tokens'];o=u['output_tokens']
        if i is None or o is None:
            reserved+=(Decimal(400000)*Decimal('.75')+Decimal(a['request']['max_output_tokens'])*Decimal('4.50'))/Decimal(1000000)
            unknown+=1
        else:known+=(Decimal(i)*Decimal('.75')+Decimal(o)*Decimal('4.50'))/Decimal(1000000)
    return {'known_token_price_usd':str(known),'unknown_reserved_usd':str(reserved),
            'accounted_usd':str(known+reserved),'unknown_calls':unknown,
            'total_cost_usd':None if unknown else str(known)}


def paired(outcomes,truths):
    # Existing scorer rejects missing, repeated or foreign run/variant identities.
    original=score(outcomes,truths);labels={t.run_id:t for t in truths}
    by={(o.run_id,o.variant):o for o in outcomes};results={};cases=[]
    for rid in labels:
        b=by[rid,'evidence-only'];c=by[rid,'triage-rca']
        if (b.candidate_ids!=c.candidate_ids or b.selected_candidate!=c.selected_candidate
                or b.evidence_sha256!=c.evidence_sha256):raise ValueError('B/C evidence/candidate mismatch')
    for variant,name in NAMES.items():
        selected=[o for o in outcomes if o.variant==variant]
        healthy=[o for o in selected if labels[o.run_id].category is None]
        attempts=[a for o in selected for a in o.attempts]
        results[name]={**original['results'][variant],
          'completion':{'persisted_outcomes':len(selected),'validated':sum(o.status=='validated' for o in selected),
                        'expected':len(labels)},
          'healthy_response_states':dict(Counter(o.response.status if o.response else o.status for o in healthy)),
          'failure_reasons':dict(Counter(o.reason or 'unspecified' for o in selected if o.status=='processing_failure')),
          'healthy_fault_diagnoses':ratio(sum(o.response is not None and o.response.status=='diagnosis' for o in healthy),len(healthy)),
          'accounting':cost(attempts)}
    def correct(o,k,truth):
        return bool(truth.category is not None and o.response and any(h.category==truth.category for h in o.response.hypotheses[:k]))
    for rid in sorted(labels):
        truth=labels[rid]
        row={'run_id':rid,'fault_category_evaluation_only':truth.category.value if truth.category else None,'workflows':{}}
        for v,name in NAMES.items():
            o=by[rid,v]
            row['workflows'][name]={'status':o.status,'response_status':o.response.status if o.response else None,
                'top1':correct(o,1,truth),'top2':correct(o,2,truth),'candidate_id':o.selected_candidate,
                'failure_reason':o.reason,'ranked_categories':[h.category.value for h in o.response.hypotheses] if o.response else [],
                'known_input_tokens':sum(a['outcome']['usage']['input_tokens'] or 0 for a in o.attempts),
                'known_output_tokens':sum(a['outcome']['usage']['output_tokens'] or 0 for a in o.attempts),
                'unknown_usage_calls':sum(any(a['outcome']['usage'][k] is None for k in ('input_tokens','output_tokens')) for a in o.attempts),
                'calls':len(o.attempts),'processing_seconds':o.elapsed_seconds,'timing_status':o.timing_status,
                'accounting':cost(o.attempts)}
        cases.append(row)
    pairs={}
    for left,right in [('A2-v3','C-final-v1'),('B-final-v1','C-final-v1')]:
        faulty=[r for r in cases if r['fault_category_evaluation_only'] is not None]
        pairs[left+' vs '+right]={
          'faulty_denominator':len(faulty),
          'top1_both':sum(r['workflows'][left]['top1'] and r['workflows'][right]['top1'] for r in faulty),
          'top1_left_only':sum(r['workflows'][left]['top1'] and not r['workflows'][right]['top1'] for r in faulty),
          'top1_right_only':sum(not r['workflows'][left]['top1'] and r['workflows'][right]['top1'] for r in faulty),
          'top1_neither':sum(not r['workflows'][left]['top1'] and not r['workflows'][right]['top1'] for r in faulty),
          'top2_both':sum(r['workflows'][left]['top2'] and r['workflows'][right]['top2'] for r in faulty),
          'top2_left_only':sum(r['workflows'][left]['top2'] and not r['workflows'][right]['top2'] for r in faulty),
          'top2_right_only':sum(not r['workflows'][left]['top2'] and r['workflows'][right]['top2'] for r in faulty),
          'top2_neither':sum(not r['workflows'][left]['top2'] and not r['workflows'][right]['top2'] for r in faulty)}
    return {'policy':'final-paired-whole-run-v1','results':results,'paired_cases':cases,'comparisons':pairs,
            'limits':original['limits'],'human_evidence_quality':'pending; no ratings inferred'}
