"""Read-only tests use existing development/synthetic artifacts; corruptions are mocked or copied."""
import json
from pathlib import Path
import shutil
import sys

import pytest
from streamlit.testing.v1 import AppTest

from demo.artifacts import BASE, EVIDENCE, LIVE, MANIFEST, MOCK, Store, Unavailable, validate_citations

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def store():
    return Store(ROOT)


def app():
    return AppTest.from_file(str(ROOT / "demo/app.py"), default_timeout=30).run()


def assert_clean(at):
    assert not at.exception
    assert not at.error


def test_only_thirteen_development_runs_are_read_and_all_links_match(store):
    assert len(store.runs) == 13
    assert all(r["split"] == "development" for r in store.runs.values())
    training = next(r["run_id"] for r in store.manifest["runs"] if r["split"] == "train")
    for bad in (training, "unallowlisted-held-out-identity"):
        with pytest.raises(Unavailable, match="not an allowlisted"):
            store.research(bad)
    count = 0
    for rid in store.runs:
        run = store.research(rid)
        count += len(run.records)
        assert len(run.windows) == 11 and run.timing == "unassessable"
        assert sum(len(run.linked(w["window_id"])) for w in run.windows) == len(run.records)
        for mode in run.scores:
            assert sum(w["coverage_unknown"] for w in run.scores[mode]) == 2
    assert count == 25021


def test_calibration_is_reported_without_a_threshold_or_classifier(store):
    for mode, trials in (("Baseline", 96), ("Linear TF", 108)):
        result = store.calibration(mode)
        assert result["status"] == "unsuccessful" and result["threshold"] is None
        assert result["config"] == {"minimum_faulty_run_recall": .8, "maximum_healthy_candidates": 0}
        assert len(result["trials"]) == trials
        assert max(t["recall"] for t in result["trials"] if t["healthy_candidates"] == 0) == .5
    assert not any(name.startswith(("logquant", "sklearn", "openai", "joblib")) for name in sys.modules)


def test_reader_rejects_pickle_and_unlisted_paths(store):
    for path in (f"{BASE}/detector-v1/model.pkl", "evaluation/ground_truth.json", "../outside.json"):
        with pytest.raises(Unavailable):
            store.bytes(path)


@pytest.mark.parametrize("change", ["missing", "changed", "symlink"])
def test_real_file_missing_hash_and_symlink_handling(tmp_path, store, change):
    # Only copies of existing development metadata/records are changed, never originals.
    for name in ("demo/artifact-index.json", MANIFEST):
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    rid = next(iter(store.runs))
    name = f"{BASE}/ingestion/{rid}/records.jsonl"
    target = tmp_path / name
    target.parent.mkdir(parents=True)
    if change == "changed":
        target.write_text("{}\n")
    elif change == "symlink":
        target.symlink_to(ROOT / name)
    with pytest.raises(Unavailable, match={"missing": "Missing", "changed": "Fingerprint", "symlink": "Symlink"}[change]):
        Store(tmp_path).research(rid)


@pytest.mark.parametrize("mode", ["Saved live smoke", "Mocked response"])
def test_exact_bundle_and_response_provenance(store, mode):
    bundle = store.bundle()
    result = store.responses(mode, bundle)
    assert result["provenance"]["candidate_id"] == bundle["payload"]["candidate_id"]
    assert result["provenance"]["evidence_sha256"] == bundle["audit"]["payload_sha256"]
    assert len(bundle["lookup"]) == 9
    assert bundle["audit"]["omitted"] == {"before": 3, "candidate": 0, "after": 3}
    assert bundle["lookup"][("synthetic-evidence-01", "postgresql.jsonl:1")]["message"] == bundle["lookup"][("synthetic-evidence-01", "postgresql.jsonl:2")]["message"]
    assert result["rca"]["status"] == "diagnosis"
    if mode == "Mocked response":
        assert result["provenance"]["input_tokens"] is None
    else:
        assert result["provenance"]["input_tokens"] == 8601


@pytest.mark.parametrize("citation", [
    {"run_id": "synthetic-evidence-01", "line_id": "application.jsonl:1"},  # omitted
    {"run_id": "synthetic-evidence-01", "line_id": "application.jsonl:999"},
    {"run_id": "other-run", "line_id": "application.jsonl:5"},
])
def test_omitted_invented_and_other_run_citations_rejected(store, citation):
    with pytest.raises(Unavailable, match="omitted, invented"):
        validate_citations({"observations": [{"citations": [citation]}]}, store.bundle()["lookup"])


@pytest.mark.parametrize("mode,report", [("Mocked response", f"{MOCK}/mock-report.json"),
                                         ("Saved live smoke", f"{LIVE}/run-report.json")])
def test_response_input_hash_mismatch_rejected(store, monkeypatch, mode, report):
    original = store.json
    def changed(name):
        value = original(name)
        if name == report:
            value["input_sha256"]["evidence.jsonl"] = "0" * 64
        return value
    monkeypatch.setattr(store, "json", changed)
    with pytest.raises(Unavailable, match="different evidence export"):
        store.responses(mode, store.bundle())


def test_actual_saved_requests_must_contain_exact_evidence(store, monkeypatch):
    original = store.json
    def changed(name):
        value = original(name)
        if name == f"{LIVE}/workflow.json":
            user = value["attempts"][1]["request"]["body"]["messages"][1]
            body = json.loads(user["content"])
            body["evidence"]["run_id"] = "different-candidate"
            user["content"] = json.dumps(body)
        return value
    monkeypatch.setattr(store, "json", changed)
    with pytest.raises(Unavailable, match="different evidence bundle"):
        store.responses("Saved live smoke", store.bundle())


def test_render_run_switching_and_separate_score_views(store):
    at = app()
    assert_clean(at)
    assert len(at.selectbox(key="development_run").options) == 13
    assert len(at.get("vega_lite_chart")) == 3  # held-out summary + historical views
    for mode in ("Baseline", "Linear TF", "Both versions"):
        at.radio(key="score_view").set_value(mode).run()
        assert_clean(at)
        assert len(at.get("vega_lite_chart")) == (3 if mode == "Both versions" else 2)
        # No threshold/alert rule marks; the only interval band is read-only selection.
        assert all('"rule"' not in c.proto.spec for c in at.get("vega_lite_chart"))
    original_synthetic = at.selectbox(key="synthetic_record").value
    for rid in store.runs:
        at.selectbox(key="development_run").set_value(rid).run()
        assert_clean(at)
        assert at.metric[0].value == f"{len(store.research(rid).records):,}"
        assert at.selectbox(key="synthetic_record").value == original_synthetic


def test_window_selection_shows_only_original_linked_records(store):
    at = app()
    rid = at.selectbox(key="development_run").value
    run = store.research(rid)
    target = next(w for w in run.windows if "postgresql.jsonl:2" in w["line_ids"])
    at.select_slider(key=f"window-{rid}").set_value(target["window_id"]).run()
    assert_clean(at)
    linked = next(d.value for d in at.dataframe if "Citation" in d.value.columns)
    assert list(linked["Citation"]) == target["line_ids"]
    at.selectbox(key=f"research-record-{target['window_id']}").set_value("postgresql.jsonl:2").run()
    expected = next(r["raw_text"] for r in run.linked(target["window_id"]) if r["line_id"] == "postgresql.jsonl:2")
    # Streamlit's code view omits a trailing LF cosmetically; the full parsed
    # JSON representation must retain the exact original raw_text, including LF.
    assert expected.rstrip("\n") in [c.value for c in at.code]
    assert any(json.loads(element.value).get("raw_text") == expected for element in at.json)


def test_synthetic_citation_navigation_modes_and_omissions(store):
    at = app()
    assert_clean(at)
    at.button(key="cite-hypothesis-0-1").click().run()
    assert at.selectbox(key="synthetic_record").value == "postgresql.jsonl:1"
    assert any("55P03" in c.value for c in at.code)
    assert any("3 before · 0 candidate · 3 after" in w.value for w in at.warning)
    at.radio(key="response_source").set_value("Mocked response").run()
    assert_clean(at)
    assert any("were not measured" in m.value for m in at.markdown)
    assert at.selectbox(key="synthetic_record").value == "postgresql.jsonl:1"


@pytest.mark.parametrize("region", ["research", "synthetic", "response", "calibration"])
def test_unavailable_artifacts_are_explicit_and_sections_stay_separate(monkeypatch, region):
    original = Store.bytes
    rid = list(Store(ROOT).runs)[3]
    target = {"research": f"{BASE}/ingestion/{rid}/records.jsonl",
              "synthetic": f"{EVIDENCE}/evidence.jsonl",
              "response": f"{LIVE}/workflow.json",
              "calibration": f"{BASE}/threshold-whole-run-v2/calibration.json"}[region]
    def missing(self, name):
        if name == target:
            raise Unavailable(f"Missing artifact: {name}")
        return original(self, name)
    monkeypatch.setattr(Store, "bytes", missing)
    at = app()
    assert not at.exception
    assert any("unavailable" in e.value for e in at.error)
    if region in {"research", "calibration"}:
        assert at.radio(key="response_source").value == "Saved live smoke"
        assert at.selectbox(key="synthetic_record").value
        if region == "calibration":
            assert any("Some calibration artifacts are unavailable" in m.value for m in at.markdown)
    else:
        assert len(at.get("vega_lite_chart")) == 3
        assert not any(s.key == "synthetic_record" for s in at.selectbox)


def test_incompatible_responses_render_unavailable_not_a_fallback(monkeypatch):
    original = Store.responses
    def bad(self, mode, bundle):
        if mode == "Saved live smoke":
            raise Unavailable("Response belongs to a different evidence bundle")
        return original(self, mode, bundle)
    monkeypatch.setattr(Store, "responses", bad)
    at = app()
    assert not at.exception
    assert any("different evidence bundle" in e.value for e in at.error)
    assert at.radio(key="response_source").value == "Saved live smoke"
    at.radio(key="response_source").set_value("Mocked response").run()
    assert_clean(at)


def test_invalid_saved_citation_is_rejected_on_the_render_path(monkeypatch):
    original = Store.jsonl
    def changed(self, name):
        value = original(self, name)
        if name == f"{MOCK}/validated-responses.jsonl":
            value[0]["rca"]["hypotheses"][0]["citations"][0]["line_id"] = "application.jsonl:999"
        return value
    monkeypatch.setattr(Store, "jsonl", changed)
    at = app()
    at.radio(key="response_source").set_value("Mocked response").run()
    assert not at.exception
    assert any("omitted, invented" in error.value for error in at.error)
    assert len(at.get("vega_lite_chart")) == 3
    assert not any(s.key == "synthetic_record" for s in at.selectbox)
