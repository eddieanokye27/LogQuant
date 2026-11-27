"""Final-test admission gate; verify before invoking any held-out observation loader."""
import hashlib,json
from pathlib import Path
from .data import ROOT

REQUIRED=('detector_development','secure_provider_credential','live_three_variant_qualification','semantic_smoke_review','comparison_settings_frozen','budget_review_complete','human_review_completed')

def require_final_freeze(path):
    raw=json.loads(Path(path).read_text())
    if raw.get('status')!='FINAL_FROZEN':raise ValueError('No final research freeze; held-out observations stay inaccessible')
    if any(raw.get('gates',{}).get(k) is not True for k in REQUIRED):raise ValueError('Unmet research execution prerequisite')
    if raw.get('objective_amendment') is not None:raise ValueError('This study has no authorized objective amendment')
    if raw.get('first_candidate_only') is not True or raw.get('spending_cap_usd')!=20:raise ValueError('Frozen scope/cap mismatch')
    review=raw.get('human_review',{})
    if review.get('reviewer_count')!=1 or not isinstance(review.get('completed_ratings'),int) or review['completed_ratings']<1 or review.get('pending_reviews')!=0:
        raise ValueError('Documented single-reviewer evidence review is incomplete')
    if not raw.get('sources') or not raw.get('artifacts'):raise ValueError('Missing frozen identities')
    for name,expected in {**raw['sources'],**raw['artifacts']}.items():
        p=Path(name)
        if p.is_absolute() or '..' in p.parts or p.parts[0] not in ('study_v1','evaluation_suite','results'):raise ValueError('Unapproved freeze reference')
        p=ROOT/p
        if any(a.is_symlink() for a in (p,*p.parents)):raise ValueError('Symlink freeze reference')
        if hashlib.sha256(p.read_bytes()).hexdigest()!=expected:raise ValueError('Freeze fingerprint changed')
    return raw

def open_after_freeze(path,loader):
    require_final_freeze(path)
    return loader()
