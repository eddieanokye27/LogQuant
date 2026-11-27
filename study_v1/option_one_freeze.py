"""Separate Option 1 final admission; never pretends the original review gate passed."""
import argparse
import json
from pathlib import Path
from decimal import Decimal
from logquant.training.orchestration import metadata
from evaluation_suite.contracts import Outcome,VARIANTS
from .data import ROOT,load_data
from .live_checks import LEDGER,saved_inputs
from .development import evidence_for
from .review import check_response
from .budget import ledger_summary,exclusive
from .option_one import DEVELOPMENT,HELD_OUT,require_release,load_protocol,sha

FREEZE='results/option-one-v1/final-freeze.json'


def parse_outcome(raw):
    # metadata() returns JSON lists; strict tuple fields require the JSON entrypoint.
    return Outcome.model_validate_json(json.dumps(raw))


def development_outcomes():
    directory=ROOT/DEVELOPMENT;done,_=metadata(directory/'completed.json')
    started,_=metadata(directory/'started.json')
    config,budget,_=load_protocol()
    if (done.get('status')!='completed' or done.get('outcomes')!=39
        or started.get('protocol')!='option-one-v1' or started.get('config')!=config
        or done.get('generation_requests',999)>29):raise ValueError('Option 1 development incomplete or incompatible')
    claim,_=metadata(LEDGER/'development-claim.json')
    if claim.get('output')!=str(directory.resolve()) or claim.get('provenance')!=started:raise ValueError('Development claim mismatch')
    data=[d for d in load_data() if d['split']=='development']
    _,selections,hashes=saved_inputs(data)
    if started['inputs_sha256']!=hashes or started['option_one_release_sha256']!=require_release():raise ValueError('Development inputs/release changed')
    artifacts={};outcomes=[]
    for d in data:
        for variant in VARIANTS:
            p=directory/d['run_id']/f'{variant}.json';raw,h=metadata(p)
            value=parse_outcome(raw)
            if value.run_id!=d['run_id'] or value.variant!=variant:raise ValueError('Development outcome identity differs')
            if any(a['number']!=1 for a in value.attempts):raise ValueError('Repaired prediction under no-repair protocol')
            if value.status=='validated':check_response(raw,evidence_for(d,selections[d['run_id']],variant),budget)
            if len(value.attempts)>(2 if variant=='triage-rca' else 1):raise ValueError('No-repair attempt limit exceeded')
            for a in value.attempts:
                cid=a['client_request_id']
                if not cid or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-' for c in cid):raise ValueError('Invalid ledger request identity')
                request,_=metadata(LEDGER/f'request-{cid}.json');outcome,_=metadata(LEDGER/f'outcome-{cid}.json');reservation,_=metadata(LEDGER/f'reservation-{cid}.json')
                if (request!={'client_request_id':cid,'request':a['request']} or outcome!={'client_request_id':cid,**a['outcome']}
                    or reservation.get('client_request_id')!=cid or reservation.get('output_cap')!=2048):raise ValueError('Development attempt differs from shared ledger journal')
            outcomes.append(value);artifacts[str(p.relative_to(ROOT))]=h
    for p in (directory/'completed.json',directory/'started.json',LEDGER/'development-claim.json'):
        artifacts[str(p.relative_to(ROOT))]=sha(p)
    return outcomes,artifacts


def check_assessment(path,outcome_hashes):
    path=Path(path).absolute()
    if path.parent!=ROOT/'docs/validation':raise ValueError('Assessment must be an explicit validation document')
    review,h=metadata(path)
    if (review.get('kind')!='initial-semantic-check' or review.get('status')!='pass'
        or not review.get('reviewer') or not review.get('reviewed_at') or not review.get('findings')
        or review.get('blinded_human_review_completed') is not False
        or review.get('human_ratings_completed',0)!=0):raise ValueError('Completed initial semantic assessment required; no invented human review')
    refs=review.get('source_sha256',{})
    if refs!=outcome_hashes:raise ValueError('Semantic assessment must bind exact complete development outcome set')
    return str(path.relative_to(ROOT)),h


def seal(assessment):
    release=require_release();config,_,selection=load_protocol()
    _,hashes=development_outcomes();name,h=check_assessment(assessment,hashes)
    funds=ledger_summary(LEDGER)
    if Decimal(funds['remaining_usd'])<Decimal('9.895296'):raise ValueError('Insufficient remaining shared budget for maximum 32 held-out calls')
    value={'schema_version':1,'protocol':'option-one-v1','status':'FINAL_FROZEN_OPTION_ONE',
        'release_sha256':release,'config':config,'selection':selection,
        'artifacts':{**hashes,name:h},'held_out_output':HELD_OUT,'budget_at_freeze':funds,
        'human_review':{'reviewer_count':1,'completed_ratings':0,'status':'pending-owner-review','quality_claims_allowed':False},
        'review_sequencing':'Explicit prospective Option 1 amendment; original freeze/review gate unchanged and not claimed passed.'}
    path=ROOT/FREEZE;path.parent.mkdir(parents=True,exist_ok=True);exclusive(path,value)
    return value


def template(path):
    _,hashes=development_outcomes()
    path=Path(path).absolute()
    if path.parent!=ROOT/'docs/validation':raise ValueError('Use an explicit validation report path')
    exclusive(path,{'kind':'initial-semantic-check','status':'pending','reviewer':None,'reviewed_at':None,
        'findings':[],'source_sha256':hashes,'blinded_human_review_completed':False,'human_ratings_completed':0,
        'instructions':'Inspect actual claims/citations against the exact evidence per variant; record overstated/unsupported claims, uncertainty and mitigation. This initial assessment is not blinded human review. Never set pass without inspection; do not select or rerun responses based on accuracy.'})


def require():
    value,_=metadata(ROOT/FREEZE)
    config,_,selection=load_protocol()
    if (value.get('status')!='FINAL_FROZEN_OPTION_ONE' or value.get('protocol')!='option-one-v1'
        or value.get('release_sha256')!=require_release() or value.get('config')!=config
        or value.get('selection')!=selection or value.get('held_out_output')!=HELD_OUT
        or value.get('human_review')!={'reviewer_count':1,'completed_ratings':0,'status':'pending-owner-review','quality_claims_allowed':False}):raise ValueError('Option 1 final freeze incompatible')
    _,expected=development_outcomes()
    artifacts=value.get('artifacts',{})
    if any(artifacts.get(k)!=h for k,h in expected.items()):raise ValueError('Missing development freeze bindings')
    extra=set(artifacts)-set(expected)
    if len(extra)!=1:raise ValueError('Missing initial semantic assessment')
    check_assessment(ROOT/next(iter(extra)),expected)
    for name,h in artifacts.items():
        if sha(ROOT/name)!=h:raise ValueError('Frozen artifact changed')
    return value


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);g=p.add_mutually_exclusive_group(required=True)
    g.add_argument('--development-assessment',type=Path);g.add_argument('--prepare-assessment',type=Path)
    args=p.parse_args()
    if args.prepare_assessment:template(args.prepare_assessment);print(json.dumps({'status':'pending','passing_gate_created':False}))
    else:
        v=seal(args.development_assessment)
        print(json.dumps({'status':v['status'],'held_out_slots':len(v['selection']['selected_slots']),'human_review':'pending'}))
