# LogQuant saved-artifact demo

One read-only local Streamlit page. It displays the thirteen allowlisted
development runs and a separate synthetic Triage/RCA example. It reads saved
JSON, verifies artifact hashes/citations/provenance and never imports the analysis
pipeline, deserializes a model, classifies windows or calls a provider.

From the repository root on the qualified Mac:

```sh
/opt/anaconda3/bin/python -m venv .venv-demo
.venv-demo/bin/python -m pip install --no-deps -r demo/requirements.lock
.venv-demo/bin/python -m streamlit run demo/app.py
```

Open **http://127.0.0.1:8501**. No API key or Docker is needed. Stop with Ctrl+C.
Use `.venv-demo` for the UI; leave the frozen analysis `.venv` unchanged. The
complete UI/test dependency lock targets Python 3.13 on this Apple Silicon Mac.
The app expects the retained local artifacts identified by `artifact-index.json`;
it shows explicit unavailable states when those files are absent or incompatible.
There are no bundled research logs or replacement generated examples.

Run the UI/loader checks:

```sh
.venv-demo/bin/python -m pytest -q demo/test_app.py
```

The optional local browser check requires the running server and installed
Google Chrome. Each tag creates a new validation directory and refuses overwrite:

```sh
.venv-demo/bin/python demo/browser_check.py --tag browser-manual
```

See the [instructions, actual verification and three-minute demo script](../docs/validation/2026-11-12-streamlit-saved-demo.md).

The latest saved development study appears in a separate summary panel. Its
four JSON inputs are pinned by `study-index.json`; `study.py` imports no analysis
execution code. All three methods qualified on development; the generic error
fraction was selected. Historical TF-IDF/IF plots still have no calibrated threshold
and do not apply the new rule. The synthetic agent responses remain independent.
The completed held-out evaluation now appears in its own saved-results panel,
separate from development plots and the synthetic walkthrough. It reads only
the fingerprinted `results/final-report-v1/summary.json` through
`final-results-index.json`; no model or execution module is loaded. All39 paired
states and misses/validation failures are retained. Human explanation-support
review is prominently pending; this label-revealing panel is not a blinded
review interface. See [the report/review instructions](../docs/validation/2026-11-22-report-completion.md).
Test this panel with
`.venv-demo/bin/python -m pytest -q demo/test_app.py demo/test_study.py`.

Reproduce report tables/figures into a fresh directory:

```sh
.venv-demo/bin/python -m reporting.final_results --output-dir /tmp/logquant-report-copy
.venv-demo/bin/python -m pytest -q reporting/test_final_results.py demo/test_app.py demo/test_study.py
```

The new final-results view makes no provider calls. Missing or fingerprint-mismatched
summary files produce an explicit unavailable state. The original development
and synthetic manifests, frozen settings and predictions are unchanged.
