"""Presentation checks on existing audited results; no experiment execution."""
import hashlib
import json
from pathlib import Path

import pytest

from reporting.final_results import ROOT, build, read_inputs, render
from demo.final_results import saved_summary


def test_saved_counts_denominators_and_cost():
    result = build(read_inputs(ROOT))
    assert [r["faulty_top1"] for r in result["workflows"]] == [10, 9, 4]
    assert all(r["faulty_denominator"] == 10 for r in result["workflows"])
    assert len(result["cases"]) == 39
    assert sum(r["calls"] for r in result["workflows"]) == 55
    assert sum(r["input_tokens"] for r in result["stages"]) == 5078100
    assert sum(r["output_tokens"] for r in result["stages"]) == 64617
    assert sorted(r["calls"] for r in result["stages"]) == [2, 4, 9, 9, 9, 9, 13]
    assert result["human_review"] == {"status": "pending", "rows": 39, "available": 26,
        "ratings": 0, "first_available_review_id": "67316aa630f1853b"}
    assert result["ledger"]["accounted_usd"] == "15.71893650"


def test_repeat_render_is_identical_and_overwrite_refused(tmp_path):
    left, right = tmp_path / "left", tmp_path / "right"
    render(ROOT, left)
    render(ROOT, right)
    assert {p.name: p.read_bytes() for p in left.iterdir()} == {p.name: p.read_bytes() for p in right.iterdir()}
    with pytest.raises(FileExistsError):
        render(ROOT, left)


def test_demo_pinned_summary_and_missing_or_changed_artifact(tmp_path):
    assert saved_summary(ROOT)["human_review"]["ratings"] == 0
    (tmp_path / "demo").mkdir()
    index = ROOT / "demo/final-results-index.json"
    (tmp_path / "demo/final-results-index.json").write_bytes(index.read_bytes())
    with pytest.raises(FileNotFoundError):
        saved_summary(tmp_path)
    name = next(iter(json.loads(index.read_text())))
    target = tmp_path / name
    target.parent.mkdir(parents=True)
    target.write_text("{}")
    with pytest.raises(ValueError, match="fingerprint"):
        saved_summary(tmp_path)


def test_demo_final_panel_renders():
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file(str(ROOT / "demo/app.py"), default_timeout=30).run()
    assert not at.exception and not at.error
    assert any("human evidence-support review pending" in r.value for r in at.warning)
