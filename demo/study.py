"""Four pinned development JSONs only; no model loading, inference or execution."""
from pathlib import Path
from .artifacts import strict_json,digest,require

SUMMARY='results/research-development-study-v1/completed.json'
METHODS=('severity-fraction-v1','signature-novelty-v1','token-novelty-v1')

def study_summary(root:Path):
    index=strict_json((root/'demo/study-index.json').read_text())
    expected={SUMMARY,*[f'results/research-development-study-v1/{m}/threshold/calibration.json' for m in METHODS]}
    require(set(index['files'])==expected,'Unexpected study JSON allowlist')
    def read(name):
        p=root
        for part in Path(name).parts:
            p=p/part;require(not p.is_symlink(),'Symlink study artifact')
        data=p.read_bytes();require(digest(data)==index['files'][name],'Study artifact fingerprint mismatch')
        return strict_json(data.decode('utf-8'))
    saved=read(SUMMARY)
    require(saved['selected_method']=='severity-fraction-v1' and len(saved['methods'])==3,'Unexpected selected study method')
    rows=[]
    for method in METHODS:
        entries=[m for m in saved['methods'] if m['method']==method];require(len(entries)==1,'Duplicate/missing study method')
        m=entries[0];cal=read(f'results/research-development-study-v1/{method}/threshold/calibration.json')
        require(cal['schema_version']==2 and cal['status']=='selected' and cal['threshold']==m['threshold'],'Study threshold mismatch')
        require(cal['detector']['model_id']==m['model_id'] and cal['config']=={'minimum_faulty_run_recall':.8,'maximum_healthy_candidates':0},'Study model/objective mismatch')
        require(len(m['per_run'])==13 and len({r['run_id'] for r in m['per_run']})==13,'Unexpected development roster')
        faulty=[r for r in m['per_run'] if r['category']];healthy=[r for r in m['per_run'] if r['category'] is None]
        require(len(faulty)==10 and len(healthy)==3,'Study cohort mismatch')
        rows.append({'Method':method,'Faulty runs detected':f"{sum(r['candidate_count']>0 for r in faulty)}/10",
            'Healthy runs with candidates':f"{sum(r['candidate_count']>0 for r in healthy)}/3",
            'Saved candidates':sum(r['candidate_count'] for r in m['per_run'])})
    return rows
