# Offline comparison and scoring extension

`evaluation_suite/` is separate from frozen `src/logquant/`. It imports existing
contracts, evidence validation, provider/mock transport and LangGraph execution;
it neither changes source fingerprints nor installs dependencies. Run from the
repository root with the existing analysis environment.

```sh
.venv/bin/python -m pytest -q evaluation_suite/test_suite.py tests/test_agents.py tests/test_workflow.py tests/test_evidence.py
.venv/bin/python -m evaluation_suite synthetic-demo --output-dir results/my-synthetic-comparison
```

The output directory must not exist. There is deliberately no live option, model
loader, recursive dataset discovery, automatic resume or research path argument.
The CLI generates its own synthetic logs and manually assigned test scores, then
uses existing ingestion, grouping and bounded evidence selection. It fits and
calibrates nothing. Four mocked HTTP attempts produce canned abstentions; these
are implementation checks, not measured diagnosis effectiveness. A synthetic
label is supplied to scoring only after predictions have been saved.

## Contracts and orchestration

- `contracts.py`: immutable prediction `Outcome` and separate `Truth`; exact
  existing five-category enum and RCA response schema. Components are explicitly
  labelled application/PostgreSQL; missing component ground truth stays unknown.
- `experiment.py`: `ExperimentPlan`, `SyntheticCase`, `run_experiment`. Expected
  unique run roster, paired three variants, bounded generation allowance and
  deterministic run order. Labels are not accepted in prediction inputs.
  Research plans are rejected before case inspection/output creation. The plan
  and each result are persisted exclusively; an interrupted directory lacks its
  completion marker and cannot be resumed/overwritten implicitly.
- `runners.py`: `run_variant` checks complete ingestion, diagnostic fingerprints,
  run IDs and retained records against original ingestion. The evidence-only
  and Triage/RCA variants choose the first candidate by `(start, candidate_id)`.
  Missing first-candidate evidence fails; later candidates never substitute.
  Existing evidence audit and citation validation are reused. Both variants use
  the exact same bundle; evidence is not regenerated according to predictions.
- Full-log single RCA receives **all parsed original diagnostic records**, in
  source-stable chronological order. It receives no diagnostic features, labels,
  candidate, artificial Triage summary or evaluation metadata. `FullPayload`
  explicitly describes complete supplied observations, not inferred collection
  boundaries. Identical events remain distinct citations. Oversized full-log
  inputs fail with zero calls; they are never shortened into a purported full-log
  baseline. Full-log execution has no detector recall/alert metric.
- Both single-RCA variants use `single-rca-v1`, the existing catalogue, common
  untrusted-data rules and RCA schema. Triage/RCA uses the existing graph/prompts.
  Same model/counter/output cap/timeout/repair limit apply. Single-call variants
  permit at most two attempts, graph at most four, per run: eight total maximum.
  Provider errors/refusal/truncation/timeout/cancellation stop without retries;
  only structural/citation invalid output can use the one existing repair.
  Every attempt retains raw output, request/provider IDs, schema/prompt identity,
  measured latency and provider-reported usage. New prompt wording has **not**
  been live-qualified. No accuracy/injection-resistance claim follows from mocks.

The runner executes the first selected candidate for primary scoring. It reports
all detected candidate identities/counts but does not execute later candidates.
Therefore measured costs are for this explicit first-candidate workflow, not
all-candidate processing. Before research comparisons, freeze whether the original
proposal's all-candidate cost experiment is retained separately; do not present
first-candidate costs as savings for an unexecuted all-candidate workflow.

## Scoring and accounting

`score(outcomes, truths)` requires the exact run × three-variant Cartesian roster;
missing/duplicate/extra entries reject. Failed executions must have explicit
outcomes; they cannot vanish from a denominator. Labels join only here.

All faulty runs enter primary top-1/top-2 denominators. A sole correct hypothesis
earns both; correct rank two earns top-2 only. No candidate, abstention,
no-incident and failed processing earn neither. Conditional accuracy explicitly
uses only faulty runs with a validated diagnosis. Component and joint top-1
scores use all faulty runs with known component labels; unknown labels are counted
separately. No aliases or cause-to-component mapping are silently inferred.

Supporting outputs include whole-run candidate recall, healthy alert fraction,
candidate/run counts, terminal/response counts, timing flags and per-category
primary top-1. Healthy unknowns include no candidate, unscorable, failure and
abstention; no-candidate is not validated no-incident. Unknowns remain in alert
fraction denominators; the fraction is observed alerting, not demonstrated
specificity. Zero denominators yield null. Whole-run detection does not prove
fault-period detection. No exact time-to-detect or physical-hour rate is computed.

Accounting includes all attempts, including invalid/repaired/failed calls.
Known token subtotals and unknown-attempt counts are separate; totals become null
when usage is missing. Zero attempts legitimately totals zero. Processing latency
is monotonic workflow elapsed time, not fault-onset latency. No default price is
invented. Optional `estimate_cost` requires explicit version/source and input,
cached-input and output prices; unknown usage/cache split keeps totals unknown.
Estimates are not provider bills; mocked usage remains labelled mocked.
`reporting.render` creates deterministic metric tables with explicit denominators.
Provider IDs and measured elapsed times naturally differ between executions.

## Research admission blockers

No executable research adapter is enabled: both existing calibration artifacts
are unsuccessful/null, so filtered research execution cannot be admitted. The
existing model/source/archive compatibility checks remain mandatory; do not import
a baseline pickle under incompatible current source or bypass checks. Research
readers must use an approved explicit split roster and frozen input fingerprints,
not filesystem discovery. Test observations remain inaccessible in this task.

A later authorized research task needs a defensible operating-policy decision,
frozen comparison prompts/budgets/candidate execution scope and qualified model
access. A live smoke budget is not a research freeze. Component adjudication and
human evidence-support ratings must be specified independently of predictions.
This implementation supplies runners and a scorer; it does not manufacture those
scientific decisions or a research threshold.

## November 18 authorized continuation

The historical extension's synthetic-only admission remains; new explicitly
authorized study execution lives in `study_v1/`. Three bounded methods qualified
on development and the precommitted rule selects generic severity/error fraction.
The current task fixes first-candidate-only cost scope. Complete-log requests
use original physical lines once with citations; no records are truncated. Ten
development full-log inputs still overflow, which must stay visible. The
separate component fallback uses deterministic uniform samples, not full logs.
A $20 shared ledger, secure credential, live smoke and final freeze gate control
future provider/test execution. See [study instructions](../study_v1/README.md).

The continuation now requires a smoke-bound `--semantic-review` for development
and reuses the reviewed s007 predictions. Its initial semantic check is distinct
from actual blinded human ratings. The sampled-log component pair receives the
same original records and omission information. See the
[live preflight report](validation/2026-11-18-live-continuation-preflight.md).
