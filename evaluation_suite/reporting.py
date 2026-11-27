"""Deterministic reporting from explicit all-run metric denominators."""
from .scoring import score


def render(outcomes, truths, *, purpose='synthetic-test-only') -> str:
    if purpose not in ('synthetic-test-only','research'): raise ValueError('Explicit report purpose required')
    report=score(outcomes,truths)
    def cell(value):
        return 'undefined (0 denominator)' if value['value'] is None else f"{value['numerator']}/{value['denominator']} ({value['value']:.3f})"
    lines=['# '+('Synthetic implementation checks — not research performance' if purpose=='synthetic-test-only' else 'Whole-run evaluation'),'',
        '| Variant | All-faulty top-1 | All-faulty top-2 | Conditional top-1 | Whole-run detection | Healthy alert fraction |',
        '| --- | --- | --- | --- | --- | --- |']
    for variant,value in report['results'].items():
        lines.append('| '+ ' | '.join([variant,cell(value['end_to_end_top1']),cell(value['end_to_end_top2']),
            cell(value['conditional_top1']),cell(value['whole_run_detection']) if value['whole_run_detection'] else 'not applicable',
            cell(value['healthy_alert_fraction']) if value['healthy_alert_fraction'] else 'not applicable'])+' |')
    lines+=['','Misses, abstentions and processing failures remain in all-faulty denominators.',
            'Unknown/unscorable healthy cases are reported separately in metrics JSON; no-candidate does not prove health.',
            'Timing flags and full accounting are retained in metrics JSON. Processing time is not time-to-detect.',
            'Citation membership does not establish factual support. Costs remain unestimated without an explicit price schedule.','']
    return '\n'.join(lines)
