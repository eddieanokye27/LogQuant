"""One bounded C-v2 proposal. Local admission only; no execution CLI."""
from .budget_v2 import admit
from .option_one import load_protocol


def proposed_budget():
    _,old,_=load_protocol()
    return old.model_copy(update={'triage_output_tokens':4096,'triage_rca_reserve_tokens':8192})


def outputs(scope):
    development=[4096,2048]*10
    if scope=='development':return development
    if scope=='development-plus-original-held-out':return development+[2048]*32
    if scope=='development-plus-held-out-C-v2':return development+[2048,2048,4096,2048]*8
    if scope=='development-plus-held-out-both-C':return development+[2048,2048,2048,2048,4096,2048]*8
    raise ValueError('Unplanned scope')


def admission(scope='development',**kwargs):return admit(outputs(scope),**kwargs)


def engineering_gate(expected_runs,attempts_by_run):
    """No vacuous success from skipped/failed Triage. No RCA superiority claim."""
    if len(expected_runs)!=10 or len(set(expected_runs))!=10:raise ValueError('Expected ten unique faulty development runs')
    if set(attempts_by_run)-set(expected_runs):raise ValueError('Foreign run')
    valid=truncated=0
    for run in expected_runs:
        triage=[a for a in attempts_by_run.get(run,()) if a['stage']=='triage']
        if len(triage)>1:raise ValueError('Repair/repeated Triage is not planned')
        if triage:
            a=triage[0];truncated+=a['outcome']['status']=='truncated' or a['outcome'].get('finish_reason')=='length'
            valid+=bool(a.get('validated') and not a.get('validation_errors') and a['outcome']['status']=='completed' and a['outcome'].get('finish_reason')=='stop')
    return {'triage_truncations':truncated,'validated_triages':valid,'denominator':10,
        'engineering_pass':valid==10 and truncated==0,'end_to_end_improvement_established':False}
