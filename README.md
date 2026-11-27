# LogQuant

**An Evaluation of Evidence Selection and Multi-Agent Workflows for LLM-Based Root Cause Analysis**

LogQuant is an undergraduate honours project that studies how much diagnostic
evidence a large language model needs to identify faults in application and
database logs. It combines log parsing, window-based anomaly scoring, bounded
evidence selection, and Triage and root-cause analysis (RCA) agents. A controlled
FastAPI and PostgreSQL fixture supplies runs with independently verified faults
and recovery. Fault labels and administrative controls stay separate from the
diagnostic logs supplied to the detector and agents.

## What is implemented

- A Docker Compose evaluation fixture with five fault categories: database
  unavailable, invalid database credentials, application exception, database
  permission denied, and database lock contention.
- Strict ingestion of application and PostgreSQL JSONL logs, feature
  normalization, and 30-second observed-event windows.
- Healthy-only TF-IDF and Isolation Forest models, development-only threshold
  calibration, candidate grouping, and bounded selection of original log records
  with stable citations and omission audits.
- Three fixed diagnostic workflows: chunked complete-log RCA (A2-v3), selected
  evidence sent directly to RCA (B-final-v1), and the same selected evidence sent
  through Triage and RCA (C-final-v1). Responses are checked against typed
  schemas, citation membership, and applicable chronology rules.
- A local, read-only Streamlit demo and tools that render tables and figures from
  saved study artifacts. The demo does not run models or call an LLM provider.

## Evaluation results

The primary study used six healthy training runs, thirteen development runs, and
thirteen selected held-out runs: ten faulty cases (two per category) and three
healthy controls. Entire runs stayed in one split. The fixed held-out comparison
was executed once; all 39 workflow outcomes and unsuccessful cases were retained.

The two tested TF-IDF/Isolation Forest representations did not meet the
development requirement of at least 80% faulty-run recall with zero healthy
candidate runs, so neither received a usable research alert threshold. An
approved severity-fraction rule was selected on development instead. On the
held-out runs, it flagged 9/10 faulty cases and 0/3 healthy controls. This is
whole-run detection, not proof of detection during the fault interval.

| Held-out measure | A2-v3 | B-final-v1 | C-final-v1 |
| --- | ---: | ---: | ---: |
| Correct leading fault category, all faulty runs | 10/10 | 9/10 | 4/10 |
| Structurally validated responses, all cases | 13/13 | 9/13 | 4/13 |
| Provider calls, all cases | 33 | 9 | 13 |
| Recorded token-price cost, USD | 2.64343050 | 0.56996175 | 0.88595925 |

Top-2 category scoring added no successful case. B and C both missed one
application-exception run because the frozen detector produced no candidate.
Five additional C cases stopped after Triage validation: four chronology failures
and one citation failure. No failed case was removed from the denominator. The
costs are estimates from recorded token usage under the study's fixed price
schedule, not provider invoices; they include failed calls. Agent-phase times
exclude shared collection, ingestion, detection, and evidence preparation.

The sample is small and covers one controlled application and database. Correct
fault categories do not establish that every explanation is factually supported
or that a mitigation is safe. A separate AI-assisted explanation review has been
completed, but independent human ratings are still pending.

## Run the local demo

Run these commands from the repository root on the qualified Apple Silicon Mac.
The demo dependency lock targets Python 3.13.5 and is separate from the analysis
environment.

```sh
/opt/anaconda3/bin/python -m venv .venv-demo
.venv-demo/bin/python -m pip install --no-deps -r demo/requirements.lock
.venv-demo/bin/python -m streamlit run demo/app.py --server.address 127.0.0.1
```

Open `http://127.0.0.1:8501` and stop the server with Ctrl+C. No API key or
Docker service is needed. The demo displays saved development scores, held-out
summary results, and a separate synthetic evidence/RCA walkthrough. It reports
missing or mismatched artifacts as unavailable. The research logs and results are
local files excluded from Git, so a fresh checkout will not contain the study
data needed for all panels.

To check the demo and render saved report tables and figures into a **new** output
directory when the retained local artifacts are available:

```sh
.venv-demo/bin/python -m pytest -q demo/test_app.py demo/test_study.py reporting/test_final_results.py
.venv-demo/bin/python -m reporting.final_results --output-dir /tmp/logquant-report-copy
```

The renderer rejects an existing destination. Neither command repeats the
held-out experiment or calls the provider.

## Install the analysis tools

The frozen analysis lock was qualified for Python 3.13.5 on Apple Silicon/macOS
15 or later. Other platforms need a separately reviewed dependency lock. Keep
this environment separate from `.venv-demo`.

```sh
/opt/anaconda3/bin/python -m venv .venv
.venv/bin/python -m pip install --require-hashes --no-deps -r requirements-analysis.lock
.venv/bin/python -m pip install --no-deps --no-build-isolation -e .
.venv/bin/python scripts/cache_analysis_tokenizer.py
.venv/bin/python -m pytest -q
```

To parse one run, set `RUN_DIR` to a directory containing `application.jsonl`
and `postgresql.jsonl`. Use a unique output directory for each command:

```sh
RUN_DIR=/absolute/path/to/diagnostic
RUN_ID=example-run
.venv/bin/logquant-ingest "$RUN_DIR" --output-dir results/ingestion/example
.venv/bin/logquant-features "$RUN_DIR" --run-id "$RUN_ID" --output-dir results/features/example
```

Ingestion fails explicitly on malformed input by default and rejects symlinks.
`--permissive` writes valid records with an incomplete report and exits with
status 2; `--overwrite` is required to replace existing outputs. Feature output
contains normalized records and windows, not fitted vectors or anomaly scores.
These commands do not start a research evaluation.

## Evaluation fixture and repository layout

The fixture has its own dependency and Docker environment. From
`logquant-fixture/`, run local tests and manage its lifecycle with:

```sh
python -m pytest -q
./fixture.sh start
./fixture.sh integration
./fixture.sh reset
./fixture.sh stop
```

Running the fixture is separate from installing LogQuant.

| Directory | Purpose |
| --- | --- |
| `logquant-fixture/` | FastAPI/PostgreSQL fixture, traffic generation, faults, and independent verification |
| `src/logquant/` | Ingestion, features, detector, evidence selection, and agent contracts |
| `study_v1/` | Frozen study workflows, admission checks, and research tests |
| `evaluation_suite/` | Offline comparison and scoring components |
| `demo/` | Read-only Streamlit interface and its tests |
| `reporting/` | Saved-result rendering and evidence-review tools |
| `docs/sections/` | Report chapter and appendix drafts |
| `results/` | Retained local outputs; excluded from Git |

The demo is local and read-only: it does not accept uploads, run live diagnosis,
or provide a public deployment. The held-out comparison is complete; its saved
outputs should be inspected rather than rerun or retuned.
