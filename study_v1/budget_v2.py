"""Prospective $50 admission over the unchanged shared task ledger.

The frozen $20 module remains historical. No provider SDK is created here.
"""
from decimal import Decimal
from pathlib import Path
import hashlib
import re
import argparse,json
from . import budget as historical
from .data import ROOT
from .live_checks import LEDGER
from logquant.agents.provider import MODEL

AMENDMENT='docs/validation/2026-11-19-api-budget-amendment.md'
CAP=Decimal('50')


def amendment_hash():
    path=ROOT/AMENDMENT
    if any(p.is_symlink() for p in (path,*path.parents)):raise ValueError('Symlink amendment')
    return hashlib.sha256(path.read_bytes()).hexdigest()


def summary(ledger=LEDGER,*,_own_lock=False):
    old=historical.ledger_summary(ledger,_own_lock=_own_lock)
    return {**old,'historical_cap_usd':'20','cap_usd':'50',
        'remaining_usd':str(max(Decimal(0),CAP-Decimal(old['accounted_usd']))),
        'budget_policy':'task-cap-50-v2','amendment_sha256':amendment_hash()}


def reserve(output_tokens):
    if type(output_tokens) is not int or output_tokens not in (2048,4096):raise ValueError('Unplanned output allowance')
    return (Decimal(400000)*Decimal('.75')+Decimal(output_tokens)*Decimal('4.50'))/Decimal(1000000)


def admit(outputs,*,ledger=LEDGER):
    limits=tuple(outputs)
    if not limits or len(limits)>68:raise ValueError('Missing or excessive bounded plan')
    required=sum((reserve(n) for n in limits),Decimal(0));funds=summary(ledger)
    if Decimal(funds['accounted_usd'])+required>CAP:raise ValueError('Combined gross reservation exceeds cumulative $50 cap')
    return {'status':'budget-admitted-plan-only','maximum_calls':len(limits),'gross_reservation_usd':str(required),
        'ledger':funds,'remaining_after_maximum_usd':str(CAP-Decimal(funds['accounted_usd'])-required)}


class SpendingAdapter(historical.SpendingAdapter):
    """Same atomic journal/unknown-use behavior; different approved cap only."""
    def __init__(self,adapter,ledger=LEDGER):
        amendment_hash()
        if adapter.model!=MODEL:raise ValueError('Unapproved model')
        self.adapter=adapter;self.model=adapter.model;self.ledger=Path(ledger)
        self.cap=CAP;self.input=Decimal('.75');self.output=Decimal('4.50')
        historical.safe_directory(self.ledger,create=True)

    async def generate(self,request,client_request_id):
        if not re.fullmatch(r'[A-Za-z0-9-]+',client_request_id):raise ValueError('Invalid call identity')
        reserve(request.max_output_tokens)
        if request.input_count>390000:raise ValueError('Input admission exceeded')
        historical.exclusive(self.ledger/f'admission-{client_request_id}.json',
            {'client_request_id':client_request_id,'cap_usd':'50','policy':'task-cap-50-v2','amendment_sha256':amendment_hash()})
        # Inherited implementation reconciles accounted_usd under its atomic lock,
        # uses self.cap, and retains unknown reservations. Old cap display is unused.
        return await super().generate(request,client_request_id)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--check',action='store_true',required=True);p.parse_args()
    print(json.dumps(summary(),indent=2))
