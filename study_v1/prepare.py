"""Tables, frozen-development provenance, blinded worksheets and pending-test gate."""
import csv,hashlib,json,math
from pathlib import Path
from .data import load_data,ROOT
from .run import OUT,write
from .component import bounded_context
from logquant.agents.provider import ConservativeCounter,MODEL
from logquant.agents.contracts import ExecutionBudget
from logquant.agents.prompts import preflight
from evaluation_suite.runners import direct_request

def main():
    destination=ROOT/'results/research-study-prepared-v1';destination.mkdir(exist_ok=False)
    data=load_data();summary=json.loads((OUT/'completed.json').read_text())
    counter=ConservativeCounter(MODEL);budget=ExecutionBudget.model_validate_json(json.dumps(json.loads((ROOT/'study_v1/live-config.json').read_text())['budget']))
    prepared=[]
    with (destination/'blinded-review.csv').open('x') as stream:
        cols=['review_id','variant','prediction_available','citation_membership','claim_support','symptom_vs_cause','unsupported_assertions','uncertainty','mitigation','reviewer','review_date','notes']
        writer=csv.DictWriter(stream,fieldnames=cols);writer.writeheader()
        for d in data:
            if d['split']!='development':continue
            evidence=bounded_context(d['ingestion'],d['run_id']);triage=preflight(evidence,budget,counter);single=direct_request(evidence,budget,counter)
            write(destination/'component-evidence'/d['run_id']/'payload.json',{'payload':evidence.payload.model_dump(mode='json'),'limitations':evidence.limitations.model_dump()})
            prepared.append(dict(run_id=d['run_id'],retained=evidence.limitations.retained_records,omitted=evidence.limitations.omitted_records,triage_input_estimate=triage.input_count,single_input_estimate=single.input_count))
            for v in ['A','B','C','component-single','component-two']:
                writer.writerow(dict(review_id=hashlib.sha256((d['run_id']+v).encode()).hexdigest()[:16],variant=v,prediction_available=False))
    write(destination/'component-admissions.json',prepared)
    with (destination/'development-methods.csv').open('x') as f:
        w=csv.DictWriter(f,fieldnames=['method','status','threshold','faulty_detected','faulty_total','healthy_candidate_runs','healthy_candidates','total_candidates','trials']);w.writeheader()
        for m in summary['methods']:
            rows=m['per_run'];w.writerow(dict(method=m['method'],status=m['status'],threshold=m['threshold'],faulty_detected=sum(r.get('candidate_count',0)>0 for r in rows if r['category']),faulty_total=10,healthy_candidate_runs=sum(r.get('candidate_count',0)>0 for r in rows if not r['category']),healthy_candidates=sum(r.get('candidate_count',0) for r in rows if not r['category']),total_candidates=sum(r.get('candidate_count',0) for r in rows),trials=m['trials']))
    # Intervention-to-component mapping fixed before any new provider prediction.
    mapping={'Database unavailable':'postgresql','Invalid database credentials':None,'Application exception':'application','Database permission denied':'postgresql','Database lock contention':'postgresql'}
    # Credential intervention changes app credentials: attribution crosses boundary.
    write(destination/'component-label-policy.json',{'mapping':mapping,'ambiguous':'Invalid credentials spans app configuration and database authentication; retain unknown component rather than infer from response.','policy':'category labels remain exact verified fixture interventions'})
    files=[*Path('study_v1').glob('*.py'),*Path('study_v1').glob('*.json'),*Path('evaluation_suite').glob('*.py')]
    write(destination/'freeze-candidate.json',{'status':'BLOCKED_NOT_FINAL_FREEZE','selected_detector':summary['selected_method'],
        'original_objective':'recall >=0.8; zero healthy development candidates','objective_amendment':None,
        'first_candidate_only':True,'spending_cap_usd':20,'test_slots':'s020-s042 pending/uninspected',
        'gates':{'detector_development':True,'secure_provider_credential':False,'live_three_variant_qualification':False,'human_review_completed':False,'held_out_collection_started':False},
        'sources':{str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
        'uncertainty':'Run-level Wilson intervals; raw per-category counts; paired discordance counts, no windows-as-independent-incidents.',
        'collection':'Existing acceptance-v4-whole-run, original parent plan/splits/seeds, stop-on-invalid, cumulative counters and unchanged attempt limits. No new campaign/collection authorized before gates pass.'})
    print(destination)
if __name__=='__main__':main()
