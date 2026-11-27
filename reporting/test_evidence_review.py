"""Local extraction/coverage checks; they do not validate AI semantic judgments."""
import csv
import json
from pathlib import Path

import pytest

from reporting.evidence_review import card, exact_records, sha
from reporting.ai_review_findings import FINDINGS

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results/held-out-ai-review-v1"
FIELDS = ("citation_membership", "claim_support", "symptom_vs_cause", "unsupported_assertions", "uncertainty", "mitigation")


def framed(raw, line="application.jsonl:1", run="r"):
    text = json.dumps(raw, ensure_ascii=False) + "\n"
    return {"body": {"messages": [{"role": "user", "content":
        f"RUN {run}\nRECORD {line} UTF8_BYTES {len(text.encode())}\n{text}\nEND_RECORD\n"}]}}


def test_byte_framing_unicode_and_physical_identity():
    raw = {"message": "évidence"}
    request = framed(raw)
    assert exact_records(request, "r") == {("r", "application.jsonl:1"): raw}
    with pytest.raises(ValueError, match="Run framing"):
        exact_records(request, "other")
    request["body"]["messages"][0]["content"] = request["body"]["messages"][0]["content"].replace("\nEND_RECORD", "\nBROKEN")
    with pytest.raises(ValueError, match="Incomplete"):
        exact_records(request, "r")


def test_broader_packet_cannot_grant_stage_membership():
    raw = {"message": "success", "status": 200}
    response = {"observations": [{"text": "failure", "citations": [{"run_id": "r", "line_id": "application.jsonl:2"}]}]}
    packet = {"response": response, "evidence": [{"line_id": "application.jsonl:1", "raw_record": raw},
                                                 {"line_id": "application.jsonl:2", "raw_record": {"message": "failure"}}]}
    workflow = {"attempts": [{"request": framed(raw), "stage": "rca"}]}
    _, result = card(packet, workflow, "r")
    assert result["request_record_count"] == 1 and result["packet_record_count"] == 2
    assert result["missing_exact_stage_citations"][0]["line_id"] == "application.jsonl:2"
    # Membership is not semantic support: replacing the citation with1 changes
    # membership only, although the response still calls the success a failure.
    response["observations"][0]["citations"][0]["line_id"] = "application.jsonl:1"
    _, result = card(packet, workflow, "r")
    assert result["missing_exact_stage_citations"] == []
    assert "claim_support" not in result


def test_json_evidence_excludes_other_run_and_summaries():
    request = {"body": {"messages": [{"role": "user", "content": json.dumps({
        "evidence": {"evidence": [{"citation": {"run_id": "r", "line_id": "postgresql.jsonl:1"},
                                      "record": {"raw_record": {"message": "checkpoint"}}}]},
        "validated_triage": {"citations": [{"run_id": "r", "line_id": "postgresql.jsonl:99"}]}})}]}}
    assert set(exact_records(request, "r")) == {("r", "postgresql.jsonl:1")}
    with pytest.raises(ValueError, match="Wrong-run"):
        exact_records(request, "other")


def test_complete_review_coverage_hashes_and_no_invented_missing_ratings():
    rows = list(csv.DictReader((OUT / "worksheet-ai-review.csv").open()))
    details = json.loads((OUT / "assessment.json").read_text())
    assert len(rows) == len({r["review_id"] for r in rows}) == 39
    assert len(details) == len(FINDINGS) == 26
    assert sum(r["available"] == "True" for r in rows) == 26
    for r in rows:
        assert r["reviewer"].startswith("AI") and r["rubric_version"].startswith("saved-held-out")
        if r["available"] == "True":
            assert all(r[k] for k in FIELDS)
            assert all(len(r[k]) == 64 for k in ("request_sha256", "response_sha256", "exact_evidence_sha256", "workflow_file_sha256"))
        else:
            assert not any(r[k] for k in FIELDS)
    for name, expected in json.loads((OUT / "input-manifest.json").read_text()).items():
        assert sha((ROOT / name).read_bytes()) == expected
    original = ROOT / "results/final-study-held-out-recovery-v1/human-review/worksheet.csv"
    assert all(not any(r[k] for k in (*FIELDS, "reviewer", "review_date", "notes")) for r in csv.DictReader(original.open()))


def test_summary_retains_different_coverage_and_no_human_claim():
    summary = json.loads((OUT / "summary.json").read_text())
    assert summary["available_reviewed"] == 26 and summary["unavailable_unrated"] == 13
    assert summary["human_reviews_completed_by_this_task"] == 0
    assert summary["reviewer_model_id"] is None
    assert [r["available_explanations"] for r in summary["workflows"]] == [13, 9, 4]
    assert [r["unavailable"] for r in summary["workflows"]] == [0, 4, 9]
