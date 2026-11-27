"""Prediction and label contracts stay separate. Only the scorer joins them."""
from typing import Literal
from pydantic import Field, model_validator
from logquant.ingestion.models import Contract
from logquant.agents.contracts import Category, RCAResponse
from logquant.evidence.contracts import Citation
from pydantic import BaseModel

Variant = Literal['full-log', 'evidence-only', 'triage-rca']
VARIANTS = ('full-log', 'evidence-only', 'triage-rca')

class Outcome(Contract):
    run_id: str = Field(min_length=1)
    variant: Variant
    status: Literal['validated', 'no_candidate', 'processing_failure', 'unscorable']
    candidate_ids: tuple[str, ...] = ()
    selected_candidate: str | None = None
    response: RCAResponse | None = None
    timing_status: str = 'unassessable'
    attempts: tuple[dict, ...] = ()
    elapsed_seconds: float = Field(default=0., ge=0, allow_inf_nan=False)
    reason: str | None = None
    evidence_sha256: str | None = None
    usage_is_mocked: bool = True

    @model_validator(mode='after')
    def consistent(self):
        if len(set(self.candidate_ids)) != len(self.candidate_ids):
            raise ValueError('Duplicate candidate identities')
        if (self.status == 'validated') != (self.response is not None):
            raise ValueError('Only validated outcomes contain a response')
        if self.variant == 'full-log':
            if self.candidate_ids or self.selected_candidate or self.status == 'no_candidate':
                raise ValueError('Full-log execution has no detector candidate')
        elif self.selected_candidate is not None and self.selected_candidate not in self.candidate_ids:
            raise ValueError('Selected candidate is not in run')
        elif self.status == 'validated' and self.selected_candidate is None:
            raise ValueError('Filtered response requires selected candidate')
        def check_citations(value):
            if isinstance(value,Citation):
                if value.run_id != self.run_id: raise ValueError('Response citation belongs to another run')
            elif isinstance(value,BaseModel):
                for field in type(value).model_fields: check_citations(getattr(value,field))
            elif isinstance(value,tuple):
                for child in value: check_citations(child)
        if self.response: check_citations(self.response)
        if self.status in ('no_candidate', 'unscorable') and (self.candidate_ids or self.attempts):
            raise ValueError('No-candidate/unknown cases cannot generate')
        return self

class Truth(Contract):
    run_id: str = Field(min_length=1)
    category: Category | None
    # Must be specified independently; never derive from the prediction.
    component: Literal['application', 'postgresql'] | None = None

    @model_validator(mode='after')
    def healthy(self):
        if self.category is None and self.component is not None:
            raise ValueError('Healthy ground truth cannot have a faulty component')
        return self
