"""Bounded in-memory experiment orchestration. No dataset search or live transport."""
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
import hashlib
import json
from pydantic import Field, model_validator
import httpx2
from logquant.ingestion.models import Contract, IngestionResult
from logquant.evidence.contracts import EvidenceResult
from logquant.agents.contracts import ExecutionBudget
from logquant.agents.provider import MODEL, OpenAIAdapter, ConservativeCounter
from logquant.agents.transport_mock import MockHTTP, HTTPEvent
from .contracts import VARIANTS
from .runners import run_variant

class ExperimentPlan(Contract):
    schema_version: Literal[1] = 1
    purpose: Literal['synthetic-test-only', 'research']
    run_ids: tuple[str,...] = Field(min_length=1)
    model: Literal[MODEL] = MODEL
    budget: ExecutionBudget = Field(default_factory=ExecutionBudget)
    max_total_attempts: int = Field(ge=1)
    selection: Literal['first-recorded-utc-then-candidate-id'] = 'first-recorded-utc-then-candidate-id'

    @model_validator(mode='after')
    def unique(self):
        if len(set(self.run_ids))!=len(self.run_ids) or any(not r for r in self.run_ids):
            raise ValueError('Expected unique nonempty run identities')
        needed=len(self.run_ids)*4*(1+self.budget.max_repair_attempts)
        if self.max_total_attempts < needed: raise ValueError('Attempt ceiling cannot admit complete paired variants')
        return self

@dataclass(frozen=True)
class SyntheticCase:
    ingestion: IngestionResult
    selection: EvidenceResult
    events: dict[str,tuple[HTTPEvent,...]]
    scorable: bool = True


def exclusive_json(path,value):
    with path.open('x') as stream: json.dump(value,stream,indent=2,allow_nan=False)


async def run_experiment(plan: ExperimentPlan, cases: dict[str,SyntheticCase], output: Path):
    # Admission before creating output or inspecting any case content.
    if plan.purpose!='synthetic-test-only':
        raise ValueError('Research blocked: no calibrated threshold or approved comparison execution freeze')
    if set(cases)!=set(plan.run_ids): raise ValueError('Incomplete or extra experiment cases')
    for run_id in plan.run_ids:
        case=cases[run_id]
        if case.selection.report.run_id!=run_id or case.selection.report.input_usage!='synthetic-test-only':
            raise ValueError('Synthetic case identity/purpose mismatch')
        if not case.ingestion.complete: raise ValueError('Incomplete ingestion')
    if any(p.is_symlink() for p in (output,*output.parents)): raise ValueError('Symlink output rejected')
    output.mkdir(parents=True,exist_ok=False)
    exclusive_json(output/'plan.json',plan.model_dump(mode='json'))
    counter=ConservativeCounter(MODEL); results=[]
    # Sorted opaque identities fix ordering without consulting any label.
    for index,run_id in enumerate(sorted(plan.run_ids)):
        case=cases[run_id]
        exclusive_json(output/f'input-{index:03d}.json',{'run_id':run_id,
            'ingestion_sha256':hashlib.sha256(case.ingestion.model_dump_json().encode()).hexdigest(),
            'selection_sha256':hashlib.sha256(case.selection.model_dump_json().encode()).hexdigest()})
        for variant in VARIANTS:
            handler=MockHTTP(case.events)
            adapter=OpenAIAdapter(model=MODEL,api_key='mock-only',transport=httpx2.MockTransport(handler))
            try:
                result=await run_variant(variant,case.ingestion,case.selection,plan.budget,counter,adapter,scorable=case.scorable)
            finally: await adapter.close()
            results.append(result)
            exclusive_json(output/f'{index:03d}-{variant}.json',result.model_dump(mode='json'))
    exclusive_json(output/'completed.json',{'status':'completed','outcomes':len(results),
        'attempts':sum(len(o.attempts) for o in results),'purpose':plan.purpose})
    return results
