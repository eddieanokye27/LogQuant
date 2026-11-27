"""Render pinned saved results; never import the detector, SDK, or study runner.

Run with .venv-demo/bin/python -m reporting.final_results --output-dir PATH.
Existing destinations are rejected. Altair uses the existing demo environment.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SAVED = "results/final-study-held-out-recovery-v1"
AUDIT = "results/final-study-recovery-audit-v1/audit.json"
WORKFLOWS = ("A2-v3", "B-final-v1", "C-final-v1")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_inputs(root: Path) -> dict[str, object]:
    pins = json.loads((root / "reporting/final-inputs.json").read_text())
    values = {}
    for name, expected in pins.items():
        path = root
        for part in Path(name).parts:
            if part == "..":
                raise ValueError("Unsafe input path")
            path = path / part
            if path.is_symlink():
                raise ValueError("Symlink input")
        raw = path.read_bytes()
        if digest(raw) != expected:
            raise ValueError(f"Saved input fingerprint mismatch: {name}")
        values[name] = json.loads(raw) if name.endswith(".json") else raw.decode()
    return values


def build(inputs: dict[str, object]) -> dict:
    metrics = inputs[f"{SAVED}/metrics.json"]
    audit = inputs[AUDIT]
    completed = inputs[f"{SAVED}/completed.json"]
    if completed["status"] != "completed" or completed["pending"]:
        raise ValueError("Evaluation incomplete")
    rows = []
    for name in WORKFLOWS:
        r = metrics["results"][name]
        rows.append({"workflow": name, "persisted": r["completion"]["persisted_outcomes"],
                     "validated": r["completion"]["validated"],
                     "faulty_top1": r["end_to_end_top1"]["numerator"],
                     "faulty_top2": r["end_to_end_top2"]["numerator"],
                     "faulty_denominator": r["end_to_end_top1"]["denominator"],
                     "calls": r["usage"]["generation_attempts"],
                     "input_tokens": r["usage"]["total_input_tokens"],
                     "output_tokens": r["usage"]["total_output_tokens"],
                     "known_schedule_usd": r["accounting"]["known_token_price_usd"],
                     "agent_phase_seconds": r["usage"]["processing_seconds"],
                     "sdk_call_seconds": sum(c["latency_seconds"] for c in audit["calls"]
                                             if {"full-log": "A2-v3", "evidence-only": "B-final-v1",
                                                 "triage-rca": "C-final-v1"}[c["variant"]] == name),
                     "healthy_outcomes": r["healthy_response_states"]})
    cases = []
    slots = {r["run_id"]: r["slot"] for r in audit["valid_collection_rows"]}
    for case in metrics["paired_cases"]:
        for name, r in case["workflows"].items():
            cases.append({"slot": slots[case["run_id"]], "run_id": case["run_id"],
                          "workflow": name, "category_evaluation_only": case["fault_category_evaluation_only"],
                          "status": r["status"], "response_status": r["response_status"],
                          "top1": r["top1"], "top2": r["top2"],
                          "calls": r["calls"], "agent_phase_seconds": r["processing_seconds"],
                          "known_schedule_usd": r["accounting"]["known_token_price_usd"],
                          "failure_reason": r["failure_reason"], "timing": r["timing_status"]})
    cases.sort(key=lambda r: (r["slot"], WORKFLOWS.index(r["workflow"])))
    stages = defaultdict(lambda: {"calls": 0, "input_tokens": 0, "output_tokens": 0, "sdk_call_seconds": 0.0})
    a2_stages = {a["client_request_id"]: a["a2_stage"]
                 for name, value in inputs.items() if name.endswith("/full-log.workflow.json")
                 for a in value["attempts"]}
    for c in audit["calls"]:
        key = c["variant"] + "/" + (a2_stages[c["client_request_id"]] if c["variant"] == "full-log" else c["stage"])
        s = stages[key]
        s["calls"] += 1
        s["input_tokens"] += c["usage"]["input_tokens"]
        s["output_tokens"] += c["usage"]["output_tokens"]
        s["sdk_call_seconds"] += c["latency_seconds"]
    stage_rows = []
    for name, s in sorted(stages.items()):
        cost = (Decimal(s["input_tokens"]) * Decimal(".75") +
                Decimal(s["output_tokens"]) * Decimal("4.5")) / Decimal(1_000_000)
        stage_rows.append({"stage": name, **s, "known_schedule_usd": str(cost)})
    worksheet = list(csv.DictReader(io.StringIO(inputs[f"{SAVED}/human-review/worksheet.csv"])))
    if any(any(r[k] for k in r if k not in ("review_id", "available")) for r in worksheet):
        raise ValueError("Pinned baseline worksheet unexpectedly contains ratings")
    if len(cases) != 39 or sum(r["calls"] for r in rows) != len(audit["calls"]) or len(audit["calls"]) != 55:
        raise ValueError("Outcome/call accounting mismatch")
    return {"workflows": rows, "cases": cases, "stages": stage_rows,
            "comparisons": metrics["comparisons"], "by_category": {
                w: metrics["results"][w]["by_category"] for w in WORKFLOWS},
            "ledger": audit["ledger"], "human_review": {"status": "pending",
                "rows": len(worksheet), "available": sum(r["available"] == "True" for r in worksheet),
                "ratings": 0, "first_available_review_id": next(r["review_id"] for r in worksheet if r["available"] == "True")},
            "caveats": ["Category correctness and citation membership do not establish explanation support.",
                        "Agent-phase time excludes collection and shared diagnostic preparation; zero-call defaults are not measured total latency.",
                        "All timing alignment flags are unassessable. No physical time-to-detect is measured.",
                        "Costs use the approved undiscounted token-price schedule, not an invoice."]}


def csv_text(rows: list[dict]) -> str:
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows({k: json.dumps(v, sort_keys=True) if isinstance(v, dict) else v for k, v in r.items()} for r in rows)
    return out.getvalue()


def render(root: Path, output: Path) -> None:
    import altair as alt
    inputs = read_inputs(root)
    summary = build(inputs)
    # All computation/admission occurs before creating a new output directory.
    output.mkdir(parents=True, exist_ok=False)
    def write(name: str, value: str) -> None:
        (output / name).write_text(value, encoding="utf-8")
    write("summary.json", json.dumps(summary, indent=2, sort_keys=True) + "\n")
    for key in ("workflows", "cases", "stages"):
        write(key + ".csv", csv_text(summary[key]))
    category = [{"workflow": w, "category": c, **v} for w, cs in summary["by_category"].items() for c, v in cs.items()]
    write("categories.csv", csv_text(category))
    paired = [{"comparison": k, **v} for k, v in summary["comparisons"].items()]
    write("paired.csv", csv_text(paired))
    plots = {
        "category-success": alt.Chart(alt.Data(values=summary["workflows"])).mark_bar(color="#286b59").encode(
            x=alt.X("workflow:N", sort=list(WORKFLOWS), title="Frozen workflow"),
            y=alt.Y("faulty_top1:Q", scale=alt.Scale(domain=[0, 10]), title="Correct category / 10 faulty runs"),
            tooltip=["workflow:N", "faulty_top1:Q", "faulty_denominator:Q"]).properties(title="All-case held-out top-1 (top-2 identical)", width=480, height=280),
        "cost-effectiveness": alt.Chart(alt.Data(values=summary["workflows"])).mark_point(size=160, filled=True).encode(
            x=alt.X("known_schedule_usd:Q", title="All-attempt cost across 13 runs (USD schedule)"),
            y=alt.Y("faulty_top1:Q", scale=alt.Scale(domain=[0, 10]), title="Correct category / 10 faulty runs"),
            color="workflow:N", tooltip=["workflow:N", "calls:Q", "known_schedule_usd:Q", "faulty_top1:Q"]).properties(title="Cost must be interpreted with misses and failures", width=480, height=280),
        "paired-agent-time": alt.Chart(alt.Data(values=summary["cases"])).mark_point(size=65, filled=True).encode(
            x=alt.X("slot:N", sort=sorted({r["slot"] for r in summary["cases"]}), title="Same 13 held-out cases"),
            y=alt.Y("agent_phase_seconds:Q", title="Recorded agent-phase seconds (excludes preparation)"),
            color="workflow:N", shape="status:N", tooltip=["slot:N", "workflow:N", "status:N", "agent_phase_seconds:Q"]).properties(title="Zero-call defaults do not measure total processing overhead", width=650, height=280)}
    for name, plot in plots.items():
        write(name + ".vl.json", plot.to_json(sort_keys=True))
        write(name + ".html", plot.to_html(output_div=name))
    write("README.md", "# Saved held-out report artifacts\n\nGenerated only from pinned metrics and independent audit, without inference.\n"
          "CSV tables and Vega-Lite specifications are standalone export sources; HTML figures use CDN-hosted Vega JavaScript.\n"
          "Human evidence-support ratings remain pending. See docs/validation/2026-11-22-report-completion.md.\n")
    manifest = {"inputs": json.loads((root / "reporting/final-inputs.json").read_text()),
                "outputs": {p.name: digest(p.read_bytes()) for p in sorted(output.iterdir())}}
    write("manifest.json", json.dumps(manifest, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    if args.output_dir.resolve().is_relative_to((ROOT / SAVED).resolve()):
        parser.error("Report output must be outside original experiment")
    render(ROOT, args.output_dir)
