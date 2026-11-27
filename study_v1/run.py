"""One-shot bounded study: explicit approved train/development data only."""
from pathlib import Path
import json,hashlib
from .data import load_data,ROOT
from .detectors import METHODS,fit_state,seal_model,score_model,load_model,digest
from logquant.thresholds.whole_run import WholeRunCase,WholeRunConfig,select,save,apply
from logquant.thresholds.contracts import DetectorIdentity,CalibrationInput
from logquant.evidence import select_evidence,EvidenceConfig

OUT=ROOT/'results/research-development-study-v1'

def write(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('x') as f:json.dump(value,f,indent=2,ensure_ascii=False,allow_nan=False)

def main():
    OUT.mkdir(exist_ok=False)
    plan=ROOT/'study_v1/experiment-plan.json'
    write(OUT/'started.json',{'plan_sha256':hashlib.sha256(plan.read_bytes()).hexdigest(),'plan':json.loads(plan.read_text())})
    data=load_data();training=[d for d in data if d['split']=='train'];development=[d for d in data if d['split']=='development']
    provenance=[{k:v for k,v in d.items() if k not in ('run','ingestion')} for d in training]
    summary=[]
    for method in METHODS:
        directory=OUT/method
        model=seal_model(fit_state(method,[d['run'] for d in training]),provenance,hashlib.sha256(plan.read_bytes()).hexdigest())
        if len(model['fit_windows'])!=54:raise ValueError('Unexpected training coverage')
        write(directory/'model.json',model);assert load_model(directory/'model.json')==model
        identity=DetectorIdentity(model_id=model['model_id'],usage='research',payload_sha256=digest(model))
        cases=[];inputs=[];scored=[]
        for d in development:
            result=score_model(model,d['run']);scored.append((d,result))
            score_dir=directory/'scores'/d['run_id']
            write(score_dir/'scores.json',result.model_dump(mode='json'))
            cases.append(WholeRunCase(result,d['category'] is not None,d['timing_status']))
            inputs.append(CalibrationInput(run_id=d['run_id'],directory=d['directory'],score_directory=str(score_dir),hashes=d['hashes']))
        artifact=select(cases,identity,WholeRunConfig(),inputs,hashlib.sha256((ROOT/'results/research-v4-01/analysis/selection/development.json').read_bytes()).hexdigest())
        save(artifact,directory/'threshold')
        frontier=max((t for t in artifact.trials if t.healthy_candidates==0),key=lambda t:(t.recall,t.threshold))
        per_run=[]
        for d,result in scored:
            vals=[w.anomaly_score for w in result.scores if not w.coverage_unknown and w.anomaly_score is not None]
            row=dict(slot=d['slot'],run_id=d['run_id'],category=d['category'],minimum=min(vals),maximum=max(vals),eligible=len(vals),excluded_edges=sum(w.coverage_unknown for w in result.scores))
            if artifact.status=='selected':
                alerts=apply(result,identity,artifact)
                write(directory/'alerts'/d['run_id']/'alerts.json',alerts.model_dump(mode='json'))
                evidence=select_evidence(d['ingestion'],run_id=d['run_id'],alerts=alerts,diagnostic_sha256=result.input_sha256,config=EvidenceConfig(),alert_input_sha256={'threshold':artifact.artifact_id})
                write(directory/'evidence'/d['run_id']/'selection.json',evidence.model_dump(mode='json'))
                row['candidate_count']=len(alerts.candidates)
                row['first_candidate']=min((c.candidate_id for c in alerts.candidates),default=None)
                row['evidence_status']=evidence.report.status
            per_run.append(row)
        summary.append(dict(method=method,status=artifact.status,threshold=artifact.threshold,trials=len(artifact.trials),best_zero_healthy_recall=frontier.recall,per_run=per_run,model_id=model['model_id']))
    qualified=[s for s in summary if s['status']=='selected']
    ranks={'severity-fraction-v1':0,'signature-novelty-v1':1,'token-novelty-v1':2}
    selected=min(qualified,key=lambda s:(-s['best_zero_healthy_recall'],ranks[s['method']])) if qualified else None
    write(OUT/'completed.json',dict(purpose='development-not-held-out',methods=summary,selected_method=selected['method'] if selected else None,spending_cap_usd=20,live_calls=0))
    print(json.dumps({'selected_method':selected['method'] if selected else None,'outcomes':[(s['method'],s['status'],s['best_zero_healthy_recall']) for s in summary]}))

if __name__=='__main__':main()
