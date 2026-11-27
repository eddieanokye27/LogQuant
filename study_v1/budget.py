"""Append-only call accounting and crash-resistant original request/response journal."""
from decimal import Decimal
import json
import re
import os
from pathlib import Path
from logquant.agents.provider import MODEL, ProviderOutcome, Usage
from logquant.training.orchestration import metadata


def exclusive(path: Path, value: dict) -> None:
    encoded=(json.dumps(value,ensure_ascii=False,allow_nan=False,indent=2)+'\n').encode()
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o600)
    with os.fdopen(fd,'wb') as stream:
        stream.write(encoded);stream.flush();os.fsync(stream.fileno())


def safe_directory(path: Path, *, create: bool) -> None:
    from logquant.ingestion.boundary import directory_fd
    if not path.exists() and not create:return
    with directory_fd(path,create=create):pass


def ledger_summary(path: Path, *, _own_lock: bool = False) -> dict:
    """Read only this task's ledger. Unknown or orphaned calls remain reserved."""
    safe_directory(path,create=False)
    total=Decimal(0);known=Decimal(0);unknown=0;count=0
    known_in=known_out=0
    if path.exists():
        if (path/'active.lock').exists() and not _own_lock:raise ValueError('Active or interrupted ledger claim requires inspection')
        reservations={p.stem.removeprefix('reservation-'):p for p in path.glob('reservation-*.json')}
        for p in path.glob('outcome-*.json'):
            if p.stem.removeprefix('outcome-') not in reservations:raise ValueError('Orphan outcome; ledger cannot establish spending')
        for cid,p in sorted(reservations.items()):
            value,_=metadata(p)
            reserved=Decimal(value['reserved_usd'])
            if value['client_request_id']!=cid or not reserved.is_finite() or reserved<0:raise ValueError('Invalid ledger reservation')
            amount=reserved;out=path/f'outcome-{cid}.json';count+=1
            if out.exists():
                raw,_=metadata(out)
                if raw.get('client_request_id')!=cid:raise ValueError('Ledger identity mismatch')
                usage=Usage.model_validate_json(json.dumps(raw['usage']))
                known_in+=usage.input_tokens if usage.input_tokens is not None else 0
                known_out+=usage.output_tokens if usage.output_tokens is not None else 0
                if usage.input_tokens is not None and usage.output_tokens is not None:
                    amount=(Decimal(usage.input_tokens)*Decimal('.75')+Decimal(usage.output_tokens)*Decimal('4.50'))/Decimal(1000000)
                    known+=amount
                else:unknown+=1
            else:unknown+=1
            total+=amount
    return {'cap_usd':'20','accounted_usd':str(total),'known_undiscounted_cost_usd':str(known),
            'unknown_or_pending_calls':unknown,'reserved_or_completed_calls':count,
            'known_input_tokens':known_in,'known_output_tokens':known_out,
            'remaining_usd':str(max(Decimal(0),Decimal(20)-total)),
            'note':'Task-local token-price accounting, not an account invoice; unknown calls retain full reservations.'}


class SpendingAdapter:
    def __init__(self,adapter,ledger:Path,*,cap_usd=20,input_rate='.75',output_rate='4.50'):
        self.adapter=adapter;self.model=adapter.model;self.ledger=ledger
        self.cap=Decimal(str(cap_usd));self.input=Decimal(input_rate);self.output=Decimal(output_rate)
        if (self.cap,self.input,self.output)!=(Decimal(20),Decimal('.75'),Decimal('4.50')) or self.model!=MODEL:
            raise ValueError('Task cap/model/price mismatch')
        safe_directory(ledger,create=True)

    def spent(self):return Decimal(ledger_summary(self.ledger)['accounted_usd'])

    async def generate(self,request,client_request_id):
        if not re.fullmatch(r'[A-Za-z0-9-]+',client_request_id):raise ValueError('Invalid call identity')
        # Claim before checking funds; all journal files are exclusive and persistent.
        safe_directory(self.ledger,create=False)
        lock=self.ledger/'active.lock'
        fd=os.open(lock,os.O_WRONLY|os.O_CREAT|os.O_EXCL|getattr(os,'O_NOFOLLOW',0),0o600)
        os.close(fd)
        try:
            before=Decimal(ledger_summary(self.ledger,_own_lock=True)['accounted_usd'])
            reserved=(Decimal(400000)*self.input+Decimal(request.max_output_tokens)*self.output)/Decimal(1000000)
            if before+reserved>self.cap:return ProviderOutcome(status='provider_error',error_code='local_spending_cap')
            exclusive(self.ledger/f'reservation-{client_request_id}.json',{
                'client_request_id':client_request_id,'reserved_usd':str(reserved),
                'input_estimate':request.input_count,'output_cap':request.max_output_tokens,
                'counter_identity':request.counter_identity,'usage':'pending'})
            if hasattr(request,'model_dump'):
                exclusive(self.ledger/f'request-{client_request_id}.json',{'client_request_id':client_request_id,'request':request.model_dump(mode='json')})
            outcome=await self.adapter.generate(request,client_request_id)
            exclusive(self.ledger/f'outcome-{client_request_id}.json',{
                'client_request_id':client_request_id,**outcome.model_dump(mode='json')})
            return outcome
        finally:lock.unlink()
