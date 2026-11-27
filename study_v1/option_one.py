"""Prospective no-repair/subset protocol; manifest-only until final admission.

Original smoke and freeze contracts remain separate and unchanged. No fixture,
model, calibration, held-out log or outcome discovery occurs in these helpers.
"""
from decimal import Decimal
import hashlib
import json
from pathlib import Path

from logquant.agents.contracts import ExecutionBudget
from logquant.training.orchestration import metadata
from .data import ROOT
from .development_bounds import RATE
from .live_checks import read_config

PARENT='3505c0a4bfc87d1e69fb519d53bd54973cf8635256d0e33aaa700c61606fcd2a'
CONFIG='study_v1/option-one-config.json'
SELECTION='study_v1/option-one-selection.json'
RELEASE='study_v1/option-one-release-v2.json'
DEVELOPMENT='results/research-study-live-development-option-one-v1'
HELD_OUT='results/research-study-held-out-option-one-v1'


def sha(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def selected_from_parent(parent):
    canonical=json.dumps(parent,sort_keys=True,separators=(',',':')).encode()
    if hashlib.sha256(canonical).hexdigest()!=PARENT:raise ValueError('Authoritative parent plan changed')
    rows=[r for r in parent['runs'] if r['split']=='test']
    if len(rows)!=23 or len({r['slot_id'] for r in rows})!=23:raise ValueError('Invalid parent test assignments')
    categories={r['config']['category'] for r in rows}-{None}
    if len(categories)!=5:raise ValueError('Expected exact five parent categories')
    ids={r['slot_id'] for r in rows if r['config']['category'] is None}
    if len(ids)!=3:raise ValueError('Expected all three healthy test slots')
    ids.update(min(r['slot_id'] for r in rows if r['config']['category']==c) for c in categories)
    return sorted((r for r in rows if r['slot_id'] in ids),key=lambda r:r['slot_id'])


def load_protocol():
    original,_=read_config()
    config,_=metadata(ROOT/CONFIG);selection,selection_hash=metadata(ROOT/SELECTION)
    parent,parent_hash=metadata(ROOT/'logquant-fixture/plans/research.json')
    expected=selected_from_parent(parent)
    ids={r['slot_id'] for r in expected}
    deferred=[r for r in parent['runs'] if r['split']=='test' and r['slot_id'] not in ids]
    if (selection.get('protocol')!='option-one-v1' or selection.get('parent_plan_sha256')!=PARENT
        or selection.get('parent_file_sha256')!=parent_hash or selection.get('selected_slots')!=expected
        or selection.get('deferred_slots')!=deferred or len(deferred)!=15):raise ValueError('Subset differs from prospective manifest-only rule')
    if selection.get('denominators')!={'development':{'faulty':10,'healthy':3},'test':{'faulty':5,'healthy':3},'deferred_faulty':15}:raise ValueError('Amended denominators changed')
    old_budget={**original['budget'],'max_repair_attempts':0}
    if (config.get('protocol')!='option-one-v1' or config.get('selection_sha256')!=selection_hash
        or config.get('budget')!=old_budget or config.get('phase_limits')!={'development':29,'test':32}
        or config.get('sampled_log')!='deferred'):raise ValueError('Option 1 limits/policy changed')
    for key in ('model','spending_cap_usd','input_usd_per_million','output_usd_per_million','overflow','usage_unknown'):
        if config.get(key)!=original[key]:raise ValueError('Unapproved model/price/cap/coverage change')
    return config,ExecutionBudget.model_validate(config['budget']),selection


def require_first_attempt_reuse(values):
    if set(values)!={'full-log','evidence-only','triage-rca'}:raise ValueError('Incomplete three-way reuse')
    for variant,value in values.items():
        attempts=value['attempts'];expected=2 if variant=='triage-rca' else 1
        if len(attempts)!=expected or any(a['number']!=1 for a in attempts):raise ValueError('Only eligible first-attempt results can be reused')
        if any(a['validation_errors'] or a['outcome']['status']!='completed' for a in attempts):raise ValueError('Cannot reuse failed attempts')


def budget_admission(funds,development_calls=29):
    if not 0<=development_calls<=29:raise ValueError('Development call bound differs')
    maximum=development_calls+32;gross=maximum*RATE
    if Decimal(funds['remaining_usd'])<gross:raise ValueError('Insufficient shared budget for development AND reduced held-out maximum reservations')
    return {'development_maximum_calls':development_calls,'held_out_maximum_calls':32,
        'maximum_additional_calls':maximum,'maximum_additional_reservation_usd':str(gross),
        'prior_accounted_usd':funds['accounted_usd'],'maximum_total_usd':str(Decimal(funds['accounted_usd'])+gross),
        'remaining_at_maximum_usd':str(Decimal(funds['remaining_usd'])-gross)}


def require_release():
    load_protocol()
    release,release_hash=metadata(ROOT/RELEASE)
    if release.get('status')!='IMPLEMENTATION_FROZEN' or release.get('protocol')!='option-one-v1':raise ValueError('Option 1 release not frozen')
    hashes=release.get('sha256',{})
    if not {CONFIG,SELECTION,'study_v1/development.py','study_v1/option_one.py'}<=hashes.keys():raise ValueError('Incomplete release')
    for name,value in hashes.items():
        path=Path(name)
        if (path.is_absolute() or '..' in path.parts or (path.parts[0] not in ('study_v1','evaluation_suite','configs','docs','scripts') and name not in ('requirements-analysis.lock','pyproject.toml'))
            or 'status-history' in path.parts):raise ValueError('Unapproved release reference')
        _,actual=metadata(ROOT/path) if path.suffix=='.json' else (None, _safe_hash(ROOT/path))
        if actual!=value:raise ValueError('Option 1 release/source changed: '+name)
    return release_hash


def _safe_hash(path):
    if any(p.is_symlink() for p in (path,*path.parents)):raise ValueError('Symlink release reference')
    return sha(path)
