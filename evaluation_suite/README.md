# LogQuant offline evaluation extension

Run from the repository root, without installing or upgrading anything:

```sh
.venv/bin/python -m pytest -q evaluation_suite/test_suite.py tests/test_agents.py tests/test_workflow.py tests/test_evidence.py
.venv/bin/python -m evaluation_suite synthetic-demo --output-dir results/my-synthetic-comparison
```

The output must be new. No live/research mode is enabled. The demo creates
synthetic logs and manually assigned test scores, uses existing ingestion,
grouping/evidence selection and the actual SDK/graph with mocked HTTP, and
writes paired predictions before separate labels/metrics. No detector fit occurs.

API: `experiment.run_experiment` takes an explicit typed synthetic plan and
in-memory cases. `runners.run_variant` accepts no truth. `scoring.score` performs
the later label join; `reporting.render` prepares denominator-labelled tables.
`scoring.estimate_cost` accepts explicit prices and preserves unknown usage.
See [contracts, policies and blockers](../docs/evaluation.md).

This package is deliberately outside the frozen analysis source fingerprint.
Do not move it into src/logquant without qualifying model/source compatibility.
