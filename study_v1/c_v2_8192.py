"""Authorized C-v2 revision 2, preflight only. No provider execution entrypoint."""
from decimal import Decimal
from .option_one import load_protocol
from .budget_v2 import summary
from .c_v2_plan import engineering_gate

PROFILE='c-v2-8192-v2'


def budget():
    _,old,_=load_protocol()
    return type(old).model_validate({**old.model_dump(),'triage_output_tokens':8192,'triage_rca_reserve_tokens':24576})


def reservation():
    triage=(Decimal(400000)*Decimal('.75')+Decimal(8192)*Decimal('4.50'))/Decimal(1000000)
    rca=(Decimal(400000)*Decimal('.75')+Decimal(2048)*Decimal('4.50'))/Decimal(1000000)
    return {'triage_usd':str(triage),'rca_usd':str(rca),'maximum_calls':20,'gross_usd':str(10*(triage+rca))}


def admit(ledger=None):
    funds=summary() if ledger is None else summary(ledger)
    bounds=reservation()
    remaining=Decimal(funds['remaining_usd'])-Decimal(bounds['gross_usd'])
    if remaining<0:raise ValueError('Insufficient cumulative $50 task budget')
    return {'profile':PROFILE,'ledger':funds,'reservation':bounds,'remaining_after_maximum_usd':str(remaining)}
