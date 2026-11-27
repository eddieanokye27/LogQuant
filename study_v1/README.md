# LogQuant study: Option 1, no repairs and eight held-out cases

**The owner approved the prospective Option 1 amendment.** Original s007 A and
its separately recorded recovery B/C are reused, with **zero new s007 calls**.
New calls use zero structured repairs. Development and reduced held-out execution
are pending because the credential is unavailable to the agent execution context.
Use the existing `.venv`; do not change frozen dependencies or rerun detector fits.

Protocol: [prospective amendment](../docs/validation/2026-11-18-option-one-protocol.md).
Selection/config/release: `option-one-selection.json`, `option-one-config.json`,
`option-one-release-v2.json` (the superseded first implementation release is
preserved). The original `live-config.json` remains historical
qualification input and is checked before prospective settings take effect.

## Exact bounded development command

From a terminal with OPENAI_API_KEY securely exported:

```sh
cd /Users/eddieanokye/LogQuant
.venv/bin/python -m study_v1.development \
  --smoke-dir results/research-study-live-smoke-v1 \
  --recovery-dir results/research-study-live-recovery-v2 \
  --semantic-review docs/validation/2026-11-18-s007-recovery-semantic-assessment.json \
  --protocol option-one-v1 \
  --output-dir results/research-study-live-development-option-one-v1
```

Append `--check-only` to validate all artifacts and budget without a credential,
provider call, claim or output creation. This mode has been executed successfully.
The live form requires the credential at runtime; do not paste or log it.
If needed, zsh can read it without echo/history:

```sh
read -rs 'OPENAI_API_KEY?API key (hidden): '
export OPENAI_API_KEY
```

Use `unset OPENAI_API_KEY` afterward. No credentials are stored in artifacts.

Current shared ledger: **$0.51498450** conservative known cost, no unknown charges,
**$19.48501550 remaining** under the existing $20 cap. Development allows at most
**29 additional calls**, reserving **$8.967264**; held-out allows at most **32**,
reserving **$9.895296**. Both phases together reserve **$18.862176** and leave
**$0.62283950** at the maximum gross bound, after all prior charges. Development
admission checks this combined bound, not merely its own phase. These are maximum
reservations, not measured charges. Full-context reservations are conservative and known usage
reconciles afterward; unknown usage remains reserved. Fixed approved rates remain
$0.75 input/$4.50 output per million; estimates are not a provider invoice.

The development bound comprises two remaining admitted complete-log cases ×1,
nine remaining B cases ×1, and nine remaining C cases ×2. Ten complete-log cases
remain explicit context-overflow failures. Healthy filtered cases make no calls.
A separate sampled-log component study is **not included** or substituted.

## Handoff and preservation

`recovery_admission.py` checks exact original/recovery claims, predecessor and
response/evidence hashes, s007 slot/split/run identity, initial semantic findings,
original A/new B/C schema/citations/Triage handoff, journal identities/charges,
all prior failures and current shared budget. Mismatches/incomplete or unqualified
artifacts reject before generation. Canonical phase/semantic-reference boundaries
prevent held-out data discovery. Both earlier claims and the failed original smoke
remain. No completion marker is manufactured.

The runner saves original A/recovery B/C responses, usage, attempts and elapsed
processing time as reused outcomes, not another LLM invocation. Original failed
B's two attempts remain separate qualification overhead, with explicit history and
campaign-level ledger accounting. They do not become extra incidents or disappear
from task costs. All predictions precede the separate label join.

Prospective policy is **no-structured-repairs-option-one-v1**, consistently for all
new A/B/C calls. Initial prompts/evidence, model/schemas,
2048 output allowance per agent, 30-second deadlines, zero structured repairs,
zero SDK/HTTP retries and first-candidate-only scope remain unchanged. C still
receives original evidence plus validated Triage. All candidate counts remain.

The development phase has an exclusive global claim and output; never rename
outputs, clear a claim or reset the ledger to rerun it. An interrupted/partial
phase requires inspection, not an automatic fresh execution. Current unknown or
additional spending is rechecked at admission and each call; it can block launch.

Full details and actual verification are in
[the admission report](../docs/validation/2026-11-18-recovery-aware-development-admission.md).
Proof/output: `results/recovery-development-admission-v1/`.

## Consumed qualification history — do not rerun

The original `study_v1.qualify --live` smoke failed after three calls: A validated,
B's initial and repair cited an unretained record, C did not run. The separately
authorized `study_v1.recover --live` completed after three more calls: B, C Triage
and C RCA each validated initially. Its repair feedback was never exercised;
no causal benefit from that change is established. Both allowances are consumed;
unused recovery call slots do not permit another s007 execution.

The hash-bound [initial semantic assessment](../docs/validation/2026-11-18-s007-recovery-semantic-assessment.md)
passes with explicit timing, observability, inference and mitigation limitations.
It is an AI-assisted initial check, **not blinded human review**. Its historical
software-blocker field is retained unchanged; the new admission code resolves the
integration gap using its substantive qualification and exact hashes.

## Completed detector study and tests

Do not rerun `study_v1.run`. All three predeclared methods/trials remain under
`results/research-development-study-v1/`; selected severity-fraction-v1 is a generic
error-fraction baseline distinct from the historical unsuccessful ML detectors.
Its frozen model/threshold/source/environment checks remain. No new fit/scoring/
calibration/evidence collection is part of development admission.

```sh
.venv/bin/python -m pytest -q study_v1/test_recovery_admission.py \
  study_v1/test_recovery.py study_v1/test_live_safety.py \
  evaluation_suite/test_suite.py tests/test_agents.py \
  tests/test_workflow.py tests/test_evidence.py
```

Historical admission result: **173 passed**, including eighteen recovery-admission cases.
All generation in these tests uses synthetic/mocked transport. Real saved artifacts
passed `--check-only`; no paid run occurred in that check. Original A/smoke/recovery,
all ledger records and the semantic assessment are byte-identical.

Option 1 verification: **208 passed in 8.40 s** (explicit file list in the
preparation report), including no-repair/transport caps, combined budget, exact
subset, zero-call reuse, source admission, mocked paired test execution, collection
stop/counters, execution-context power conflict, and read-only export audits of
six existing authorized development cases. No new experiment or Docker run.

## Reduced held-out execution, only after development

Selected manifest-only slots: **s020, s021, s024, s025, s026, s031, s034, s036**.
Five faulty plus three healthy runs; all variants share these eight cases.
Fifteen faulty slots are deferred, never counted as misses; assignments remain.
The sampled-log component study is deferred. Eight × (A1+B1+C2) = 32 maximum
calls; no assumption that future healthy runs cannot have candidates.

After development completes, prepare its initial-semantic assessment template:

```sh
.venv/bin/python -m study_v1.option_one_freeze --prepare-assessment \
  docs/validation/2026-11-18-option-one-development-semantic-assessment.json
```

**Do not set it to pass without inspecting actual outputs and exact evidence.**
It binds all development outcome/phase hashes. Record factual overclaims,
uncertainty, omissions and mitigation separately from schema validity or accuracy.
Once that assessment is actually complete, seal and check the final research gate:

```sh
.venv/bin/python -m study_v1.option_one_freeze --development-assessment \
  docs/validation/2026-11-18-option-one-development-semantic-assessment.json
.venv/bin/python -m study_v1.option_one_held_out --check-only
```

Only with a passing final freeze, secure credential and AC/open-lid/awake preflight:

```sh
.venv/bin/python -m study_v1.option_one_held_out --live
```

This single claimed phase starts the frozen fixture without building/pulling,
collects exactly the eight slots, audits before accepting each, resets/stops in
cleanup, then performs frozen inference and A/B/C execution. It never loads a
model pickle, fits, calibrates, or opens deferred observations. Collection stops on
first invalid/incomplete/export-audit failure, retaining original validity and
attempt/cumulative counters. No automatic replacement/resume or renamed rerun.
The fixed collection is `logquant-fixture/research-runs/option-one-held-out-v1/`;
API output is `results/research-study-held-out-option-one-v1/`. Requests/responses,
charges and unknown reservations remain in the original shared ledger.

Both phases save predictions before evaluation-only labels and generate blank
`human-review/worksheet.csv` plus truth-masked packets. The owner is the single
planned reviewer. The amendment explicitly defers completed human review to before
**human-reviewed quality claims**; it does not fabricate the original review gate
or prove semantic correctness. The original freeze helper stays unchanged.

Current blockers: secure execution credential, actual paired development,
hash-bound initial development semantic assessment, and final freeze. No held-out
observation was opened during preparation. Current checks and preserved s007
review packets are linked in [the preparation report](../docs/validation/2026-11-18-option-one-preparation.md).
