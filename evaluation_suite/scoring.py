"""Amended whole-run metrics. No timing-sensitive or physical-hour claims."""
from collections import Counter
from logquant.agents.contracts import Category
from .contracts import Outcome, Truth, VARIANTS


def ratio(n: int, d: int) -> dict:
    return {'numerator': n, 'denominator': d, 'value': n/d if d else None}


def accounting(outcomes: list[Outcome]) -> dict:
    attempts = [a for o in outcomes for a in o.attempts]
    result = {'generation_attempts': len(attempts),
              'processing_seconds': sum(o.elapsed_seconds for o in outcomes),
              'usage_is_mocked': any(o.usage_is_mocked for o in outcomes),
              'estimated_cost_usd': None,
              'note': 'Processing latency is not time-to-detect; unknown usage is not zero.'}
    for name in ('input_tokens', 'output_tokens'):
        values = [a['outcome']['usage'].get(name) for a in attempts]
        if any(v is not None and (type(v) is not int or v < 0) for v in values):
            raise ValueError('Invalid token accounting')
        result['known_'+name] = sum(v for v in values if v is not None)
        result['unknown_'+name+'_attempts'] = sum(v is None for v in values)
        result['total_'+name] = None if any(v is None for v in values) else sum(values)
    return result


def score(outcomes: list[Outcome], truths: list[Truth]) -> dict:
    outcomes=[Outcome.model_validate_json(o.model_dump_json()) for o in outcomes]
    truths=[Truth.model_validate_json(t.model_dump_json()) for t in truths]
    labels = {t.run_id: t for t in truths}
    if len(labels) != len(truths) or not labels:
        raise ValueError('Ground truth must contain unique, nonempty expected run roster')
    keys = [(o.run_id, o.variant) for o in outcomes]
    if len(set(keys)) != len(keys): raise ValueError('Duplicate run/variant prediction')
    expected = {(r, v) for r in labels for v in VARIANTS}
    if set(keys) != expected: raise ValueError('Missing or unexpected run/variant; persist explicit failures')
    results = {}
    for variant in VARIANTS:
        selected = [o for o in outcomes if o.variant == variant]
        faulty = [o for o in selected if labels[o.run_id].category is not None]
        healthy = [o for o in selected if labels[o.run_id].category is None]
        diagnosed = [o for o in faulty if o.response and o.response.status == 'diagnosis']
        def correct(o, k):
            return bool(o.response and any(h.category == labels[o.run_id].category for h in o.response.hypotheses[:k]))
        top1, top2 = (sum(correct(o, k) for o in faulty) for k in (1, 2))
        component = [o for o in faulty if labels[o.run_id].component is not None]
        def comp(o):
            return bool(o.response and o.response.hypotheses and o.response.hypotheses[0].probable_component == labels[o.run_id].component)
        results[variant] = {
            'end_to_end_top1': ratio(top1, len(faulty)), 'end_to_end_top2': ratio(top2, len(faulty)),
            'conditional_top1': ratio(sum(correct(o, 1) for o in diagnosed), len(diagnosed)),
            'conditional_top2': ratio(sum(correct(o, 2) for o in diagnosed), len(diagnosed)),
            'component_top1': ratio(sum(comp(o) for o in component), len(component)),
            'joint_category_component': ratio(sum(comp(o) and correct(o, 1) for o in component), len(component)),
            'component_labels_unknown': len(faulty)-len(component),
            'whole_run_detection': None if variant == 'full-log' else ratio(sum(bool(o.candidate_ids) for o in faulty), len(faulty)),
            'healthy_alert_fraction': None if variant == 'full-log' else ratio(sum(bool(o.candidate_ids) for o in healthy), len(healthy)),
            'healthy_validated_no_incident': ratio(sum(bool(o.response and o.response.status == 'no_incident') for o in healthy), len(healthy)),
            'healthy_unknown': sum(o.status in ('no_candidate','unscorable','processing_failure') or bool(o.response and o.response.status == 'insufficient_evidence') for o in healthy),
            'candidate_count': sum(len(o.candidate_ids) for o in selected),
            'candidate_bearing_runs': sum(bool(o.candidate_ids) for o in selected),
            'terminal_counts': dict(Counter(o.status for o in selected)),
            'response_counts': dict(Counter(o.response.status for o in selected if o.response)),
            'timing_flags': {o.run_id: o.timing_status for o in selected},
            'by_category': {c.value: ratio(sum(correct(o,1) for o in faulty if labels[o.run_id].category == c), sum(labels[o.run_id].category == c for o in faulty)) for c in Category},
            'usage': accounting(selected)}
    return {'policy': 'whole-run-protocol-v1', 'results': results,
            'limits': 'Whole-run detection does not prove detection during fault. Citation validation is not semantic support.'}


def estimate_cost(outcomes: list[Outcome], *, input_usd_per_million: float,
                  output_usd_per_million: float, cached_input_usd_per_million: float,
                  price_reference: str) -> dict:
    """Optional explicit price schedule, never a provider quote or measured bill."""
    from math import isfinite
    rates=(input_usd_per_million,output_usd_per_million,cached_input_usd_per_million)
    if not price_reference or any(type(r) not in (int,float) or not isfinite(r) or r<0 for r in rates):
        raise ValueError('Explicit finite nonnegative rates and version/source required')
    amount=0.; unknown=0
    for outcome in outcomes:
        for attempt in outcome.attempts:
            usage=attempt['outcome']['usage']
            i,o,c=(usage.get(k) for k in ('input_tokens','output_tokens','cached_input_tokens'))
            if any(v is not None and (type(v) is not int or v<0) for v in (i,o,c)):
                raise ValueError('Invalid token accounting')
            if i is None or o is None or (c is None and rates[0]!=rates[2]): unknown+=1;continue
            c=0 if c is None else c
            if c>i: raise ValueError('Cached usage exceeds input usage')
            amount+=((i-c)*rates[0]+o*rates[1]+c*rates[2])/1_000_000
    return {'estimated_cost_usd':None if unknown else amount,'known_partial_estimate_usd':amount,
            'unknown_cost_attempts':unknown,'price_reference':price_reference,
            'usage_is_mocked':any(o.usage_is_mocked for o in outcomes),
            'note':'Explicit schedule estimate, not billing; failed/cancelled calls can have unknown usage.'}
