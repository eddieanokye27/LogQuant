"""Three predeclared diagnostic-only negative-score_samples estimators.

No labels, filenames, IDs or evaluation records are used as features.
"""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from sklearn.feature_extraction.text import TfidfVectorizer
from logquant.detection.core import validate_run, dependency_versions, implementation_sha256
from logquant.detection.contracts import ScoringResult, WindowScore
from logquant.thresholds.contracts import SCORE

METHODS=('severity-fraction-v1','signature-novelty-v1','token-novelty-v1')


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()).hexdigest()


def source_hash(): return hashlib.sha256(Path(__file__).read_bytes()).hexdigest()


def signature(fields):
    status=fields.get('status')
    status_class=str(int(status)//100) if status is not None else None
    return json.dumps([fields.get(k) for k in ('service','severity','event','method','route')]+[status_class,fields.get('exception_type'),fields.get('sqlstate')],separators=(',',':'),ensure_ascii=False)


def analyzer():
    return TfidfVectorizer(lowercase=False,ngram_range=(1,2)).build_analyzer()


def fit_state(method, training):
    """Called only after orchestration establishes healthy training eligibility."""
    if method not in METHODS:raise ValueError('Method not in predeclared finite set')
    if not training or len({r.run_id for r in training})!=len(training):raise ValueError('Missing/duplicate healthy training inputs')
    windows=[];fields=[]
    for run in sorted(training,key=lambda r:r.run_id):
        lookup={f.line_id:f for f in run.features}
        for w in validate_run(run):
            if not w.first_observed_bucket and not w.last_observed_bucket and not w.empty:
                windows.append(w)
                fields.extend(lookup[i].fields for i in w.line_ids)
    if not windows:raise ValueError('No healthy interior training windows')
    state=(sorted({signature(f) for f in fields}) if method=='signature-novelty-v1' else
           sorted({t for w in windows for t in analyzer()(w.document)}) if method=='token-novelty-v1' else [])
    return {'method':method,'state':state,'fit_windows':[w.window_id for w in windows]}


@dataclass(frozen=True)
class DiagnosticEstimator:
    method: str
    state: frozenset[str]

    def score_samples(self,run):
        """Nonpositive normality proxy; novel/erroneous fractions are more negative."""
        lookup={f.line_id:f.fields for f in run.features};values=[]
        tokenize=analyzer()
        for w in validate_run(run):
            fields=[lookup[i] for i in w.line_ids]
            if not fields:values.append(None);continue
            if self.method=='severity-fraction-v1':
                value=sum(f.get('severity','').upper() in ('ERROR','FATAL','PANIC') or int(f.get('status','0'))>=500 for f in fields)/len(fields)
            elif self.method=='signature-novelty-v1':
                value=sum(signature(f) not in self.state for f in fields)/len(fields)
            elif self.method=='token-novelty-v1':
                tokens=tokenize(w.document)
                value=sum(t not in self.state for t in tokens)/len(tokens) if tokens else None
            else:raise ValueError('Unsupported method')
            values.append(-value if value is not None else None)
        return values


def score_model(model,run):
    estimator=DiagnosticEstimator(model['method'],frozenset(model['state']))
    scores=estimator.score_samples(run)
    return ScoringResult(model_id=model['model_id'],model_usage='research',score_definition=SCORE,
        input_sha256={s.source:s.sha256 for s in run.ingestion_report.sources},scores=tuple(
        WindowScore(run_id=run.run_id,window_id=w.window_id,start=w.start,end=w.end,line_ids=w.line_ids,
                    status='scored' if v is not None else 'empty_document' if w.empty else 'zero_vector',
                    anomaly_score=-v if v is not None else None,coverage_unknown=w.first_observed_bucket or w.last_observed_bucket)
        for w,v in zip(validate_run(run),scores)))


def seal_model(state,provenance,plan_hash):
    value={**state,'schema_version':1,'usage':'research','score_definition':SCORE,
           'training_provenance':provenance,'plan_sha256':plan_hash,
           'extension_source_sha256':source_hash(),'analysis_source_sha256':implementation_sha256(),
           'dependency_versions':dependency_versions(),
           'analysis_lock_sha256':hashlib.sha256(Path('requirements-analysis.lock').read_bytes()).hexdigest()}
    return {**value,'model_id':digest(value)}


def load_model(path):
    from logquant.training.orchestration import metadata
    model,_=metadata(Path(path))
    content={k:v for k,v in model.items() if k!='model_id'}
    if digest(content)!=model['model_id']:raise ValueError('Model JSON fingerprint mismatch')
    if model['extension_source_sha256']!=source_hash() or model['analysis_source_sha256']!=implementation_sha256():raise ValueError('Model/source incompatibility')
    if model['dependency_versions']!=dependency_versions():raise ValueError('Model/environment incompatibility')
    if model['analysis_lock_sha256']!=hashlib.sha256(Path('requirements-analysis.lock').read_bytes()).hexdigest():raise ValueError('Lock mismatch')
    if model['method'] not in METHODS:raise ValueError('Unknown method')
    return model
