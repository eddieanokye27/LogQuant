"""Saved evidence/configuration admission; no fitting, scoring or ground-truth prompts."""
import hashlib
import json
from pathlib import Path
from logquant.agents.contracts import ExecutionBudget
from logquant.agents.provider import MODEL
from logquant.agents.validation import prepare_evidence
from logquant.evidence.contracts import EvidenceResult
from logquant.thresholds.contracts import DetectorIdentity, AlertResult
from logquant.thresholds.whole_run import load as load_threshold
from logquant.agents.prompts import canonical
from .data import ROOT
from .run import OUT
from .detectors import load_model, digest
from .budget import exclusive, safe_directory

SMOKE_RUN='889762d27e5c4407867d4a4436d3cff5'
LEDGER=ROOT/'results/research-study-api-ledger-v1'

def fingerprint(value):return hashlib.sha256(canonical(value).encode()).hexdigest()

def read_config():
    config=json.loads((ROOT/'study_v1/live-config.json').read_text())
    if config['model']!=MODEL or config['spending_cap_usd']!=20:raise ValueError('Unexpected live profile')
    if config['smoke']!={'slot':'s007','variants':['full-log','evidence-only','triage-rca'],'maximum_attempts':8,'stop_on_first_execution_failure':True}:raise ValueError('Smoke scope mismatch')
    budget=ExecutionBudget.model_validate_json(json.dumps(config['budget']))
    expected=ExecutionBudget(context_limit_tokens=400000,max_input_tokens=390000,triage_output_tokens=2048,rca_output_tokens=2048,triage_rca_reserve_tokens=4096,timeout_seconds=30.,max_repair_attempts=1)
    if budget!=expected:raise ValueError('Live limits changed')
    return config,budget


def saved_inputs(data):
    summary=json.loads((OUT/'completed.json').read_text());method=summary['selected_method']
    if method!='severity-fraction-v1':raise ValueError('Predeclared selected method differs')
    base=OUT/method;model=load_model(base/'model.json');threshold=load_threshold(base/'threshold')
    identity=DetectorIdentity(model_id=model['model_id'],usage='research',payload_sha256=digest(model))
    if threshold.status!='selected' or threshold.detector!=identity:raise ValueError('Threshold/model incompatibility')
    selections={};hashes={}
    for path in [base/'model.json',base/'threshold/calibration.json',ROOT/'study_v1/live-config.json']:
        hashes[str(path.relative_to(ROOT))]=hashlib.sha256(path.read_bytes()).hexdigest()
    for d in data:
        if d['split']!='development':continue
        p=base/'evidence'/d['run_id']/'selection.json';value=EvidenceResult.model_validate_json(p.read_bytes())
        a=base/'alerts'/d['run_id']/'alerts.json';alerts=AlertResult.model_validate_json(a.read_bytes())
        source={s.source:s.sha256 for s in d['ingestion'].report.sources}
        if value.report.run_id!=d['run_id'] or value.report.input_usage!='research' or value.report.diagnostic_sha256!=source:raise ValueError('Evidence source fingerprint/run mismatch')
        if value.report.status=='budget_failure' or alerts.detector!=identity or alerts.threshold!=threshold.threshold:raise ValueError('Unavailable or incompatible alerts/evidence')
        audits=sorted(value.report.bundles,key=lambda a:(a.candidate.start,a.candidate.candidate_id))
        if tuple(a.candidate for a in audits)!=tuple(sorted(alerts.candidates,key=lambda c:(c.start,c.candidate_id))):raise ValueError('Candidate/evidence mismatch')
        if value.report.status=='no_candidates' and (value.payloads or audits):raise ValueError('No-candidate inconsistency')
        if len(value.payloads)!=len(audits):raise ValueError('Missing candidate payload')
        lookup={r.line_id:r for r in d['ingestion'].records}
        for audit in audits:
            matches=[v for v in value.payloads if v.candidate_id==audit.candidate.candidate_id]
            if len(matches)!=1:raise ValueError('Duplicate/missing payload')
            payload=matches[0];prepare_evidence(payload,audit)
            if any(lookup.get(e.record.line_id)!=e.record for e in payload.evidence):raise ValueError('Retained record differs from original ingestion')
        selections[d['run_id']]=value
        for path in (p,a):hashes[str(path.relative_to(ROOT))]=hashlib.sha256(path.read_bytes()).hexdigest()
    return method,selections,hashes


def claim_phase(name,output,provenance):
    safe_directory(LEDGER,create=True)
    exclusive(LEDGER/f'{name}-claim.json',{'output':str(output.resolve()),'provenance':provenance})
