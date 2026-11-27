"""Retained evidence audit; no historical refitting or threshold adoption."""
import json,csv
from pathlib import Path
from .data import load_data,ROOT

def main():
    data=load_data();out=ROOT/'results/research-study-preflight-v1'
    comparison=json.loads((ROOT/'results/linear-tf-window-v2-comparison/comparison.json').read_text())
    with (out/'historical-failure-table.csv').open('x') as f:
        w=csv.DictWriter(f,fieldnames=['slot','run_id','category','baseline_max','linear_max','baseline_descriptive_frontier_detected','linear_descriptive_frontier_detected','interior_windows','error_records','baseline_scores','linear_scores','original_records']);w.writeheader()
        bcal=json.loads((ROOT/'results/research-v4-01/analysis/threshold-whole-run-v2/calibration.json').read_text())
        lcal=json.loads((ROOT/'results/linear-tf-window-v2-comparison/threshold-whole-run-v2/calibration.json').read_text())
        bt=max([t for t in bcal['trials'] if t['healthy_candidates']==0],key=lambda t:t['recall'])
        lt=max([t for t in lcal['trials'] if t['healthy_candidates']==0],key=lambda t:t['recall'])
        for d in data:
            if d['split']!='development':continue
            rid=d['run_id'];bp=ROOT/f'results/research-v4-01/analysis/scores/{rid}/scores.jsonl';lp=ROOT/f'results/linear-tf-window-v2-comparison/scores/{rid}/scores.jsonl'
            b=[json.loads(x) for x in bp.read_text().splitlines()];l=[json.loads(x) for x in lp.read_text().splitlines()]
            vals=lambda rows:[x['anomaly_score'] for x in rows if not x['coverage_unknown'] and x['anomaly_score'] is not None]
            w.writerow(dict(slot=d['slot'],run_id=rid,category=d['category'] or 'healthy',baseline_max=max(vals(b)),linear_max=max(vals(l)),
                baseline_descriptive_frontier_detected=rid in bt['detected_faulty_runs'],linear_descriptive_frontier_detected=rid in lt['detected_faulty_runs'],interior_windows=len(vals(b)),
                error_records=sum(r.severity in ('ERROR','FATAL','PANIC') or (r.status or 0)>=500 for r in d['ingestion'].records),
                baseline_scores=str(bp.relative_to(ROOT)),linear_scores=str(lp.relative_to(ROOT)),original_records=f'results/research-v4-01/analysis/ingestion/{rid}/records.jsonl'))
    print(out/'historical-failure-table.csv')
if __name__=='__main__':main()
