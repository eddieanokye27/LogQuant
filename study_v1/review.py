"""Revalidate saved smoke, create unfilled initial semantic and blinded-review materials."""
import argparse,json,hashlib
from pathlib import Path
from logquant.agents.contracts import RCAResponse,TriageResponse
from logquant.agents.validation import validate_response
from logquant.agents.provider import MODEL
from .live_checks import fingerprint
from .run import write


def check_response(raw,evidence,budget):
    attempts=raw['attempts']
    expected=('triage','rca') if raw['variant']=='triage-rca' else ('rca',)
    if raw['run_id']!=evidence.payload.run_id or raw['usage_is_mocked'] is not False:raise ValueError('Wrong run or mock response')
    if raw.get('terminal_reason') is not None:raise ValueError('Failed smoke response')
    if raw.get('evidence_sha256')!=fingerprint(evidence.payload.model_dump(mode='json')):raise ValueError('Saved evidence fingerprint mismatch')
    if not 1<=len(attempts)<=len(expected)*2:raise ValueError('Smoke call limits violated')
    accepted={};counts={stage:0 for stage in expected};previous=None
    for a in attempts:
        stage=a['stage']
        if stage not in expected or stage=='rca' and 'triage' in expected and 'triage' not in accepted:raise ValueError('Invalid stage order')
        if stage in accepted:raise ValueError('Generation after stage already validated')
        counts[stage]+=1
        if counts[stage]>2 or a['number']!=counts[stage]:raise ValueError('Invalid repair accounting')
        request=a['request'];outcome=a['outcome'];usage=outcome['usage']
        if not a.get('client_request_id') or outcome['status']!='completed' or outcome.get('returned_model')!=MODEL:raise ValueError('Unsupported provider outcome')
        messages=request['body']['messages'];data=json.loads(messages[1]['content'])
        if data['evidence']!=evidence.payload.model_dump(mode='json'):raise ValueError('Request changed original source evidence')
        if stage=='rca' and 'triage' in expected and data.get('triage')!=accepted['triage'].model_dump(mode='json'):raise ValueError('RCA did not receive validated Triage')
        allowance=budget.triage_output_tokens if stage=='triage' else budget.rca_output_tokens
        if request['max_output_tokens']!=allowance or request['timeout_seconds']!=budget.timeout_seconds:raise ValueError('Budget settings mismatch')
        if request['input_count']>budget.max_input_tokens or request['input_count']+allowance>budget.context_limit_tokens:raise ValueError('Admission budget mismatch')
        if usage.get('input_tokens') is not None and usage['input_tokens']>request['input_count']:raise ValueError('Usage exceeded input estimate')
        if usage.get('output_tokens') is not None and usage['output_tokens']>allowance:raise ValueError('Usage exceeded output cap')
        schema=TriageResponse if stage=='triage' else RCAResponse
        if a['validated']:
            value=validate_response(outcome['raw_output'],schema,evidence)
            if a['validation_errors']:raise ValueError('Validated attempt carries errors')
            accepted[stage]=value
        elif not a['validation_errors']:raise ValueError('Repair has no validation errors')
        if counts[stage]==2 and (not request['repair'] or previous['stage']!=stage or previous['validated']):raise ValueError('Invalid repair route')
        previous=a
    if set(accepted)!=set(expected) or accepted['rca'].model_dump(mode='json')!=raw['response']:raise ValueError('Saved response differs from validated provider output')
    return accepted


def smoke_hashes(directory):
    names=('started.json','completed.json','full-log.json','evidence-only.json','triage-rca.json')
    return {name:hashlib.sha256((directory/name).read_bytes()).hexdigest() for name in names}


def require_semantic_review(path,directory):
    review=json.loads(Path(path).read_text())
    if (review.get('kind')!='initial-semantic-check' or review.get('status')!='pass'
        or not review.get('reviewer') or not review.get('reviewed_at') or not review.get('findings')):raise ValueError('Initial semantic check missing or pending')
    if review.get('smoke_sha256')!=smoke_hashes(directory):raise ValueError('Semantic review belongs to another smoke')
    if review.get('blinded_human_review_completed') is not False:raise ValueError('Initial smoke check cannot stand in for blinded human review')
    return review


def template(directory,output):
    output.mkdir(parents=True,exist_ok=False)
    write(output/'initial-semantic-review.json',{'kind':'initial-semantic-check','status':'pending','reviewer':None,'reviewed_at':None,
        'smoke_sha256':smoke_hashes(directory),'blinded_human_review_completed':False,'findings':[],
        'instructions':'Inspect factual support in original cited records for A/B/C, Triage omissions/distortions, observations versus causal claims, uncertainty and mitigation. Record unsupported assertions. Pass only with explicit findings; never infer category accuracy from schema validity.'})

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--smoke-dir',type=Path,required=True);p.add_argument('--output-dir',type=Path,required=True);a=p.parse_args();template(a.smoke_dir,a.output_dir)
