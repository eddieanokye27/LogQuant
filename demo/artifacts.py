"""Allowlisted JSON readers and display checks. No model or execution imports."""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

MANIFEST = "results/linear-tf-window-v2-comparison/demo-artifacts.json"
BASE = "results/research-v4-01/analysis"
LINEAR = "results/linear-tf-window-v2-comparison"
EVIDENCE = "results/evidence/synthetic-v1/bounded"
MOCK = "results/agents/synthetic-v1/diagnosis"
LIVE = "results/workflow/live-smoke-three"
MODES = {"Baseline": BASE, "Linear TF": LINEAR}


class Unavailable(ValueError):
    """Missing, changed or incompatible saved data; never a diagnosis outcome."""


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def strict_json(text: str) -> Any:
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError(f"Duplicate JSON key: {key}")
            result[key] = value
        return result
    def nonfinite(value):
        raise ValueError(f"Nonfinite JSON number: {value}")
    return json.loads(text, object_pairs_hook=pairs, parse_constant=nonfinite)


def utc(value: str) -> datetime:
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None or stamp.utcoffset() != timedelta(0):
        raise Unavailable("Saved timestamp must be timezone-aware UTC")
    return stamp.astimezone(timezone.utc)


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise Unavailable(reason)


@dataclass(frozen=True)
class ResearchRun:
    run_id: str
    records: list[dict]
    windows: list[dict]
    scores: dict[str, list[dict]]
    timing: str

    def linked(self, window_id: str) -> list[dict]:
        window = next((w for w in self.windows if w["window_id"] == window_id), None)
        require(window is not None, "Window is not in the selected development run")
        lookup = {r["line_id"]: r for r in self.records}
        return [lookup[line] for line in window["line_ids"]]


class Store:
    def __init__(self, root: Path):
        self.root = root.resolve()
        index = strict_json((self.root / "demo/artifact-index.json").read_text())
        require(index["manifest"]["path"] == MANIFEST, "Unexpected artifact manifest")
        self.refs = {MANIFEST: index["manifest"]["sha256"]}
        self.manifest = self.json(MANIFEST)
        for ref in self.manifest["assets"] + index["supporting_provenance"]:
            self._add(ref)
        self.runs = {}
        for entry in self.manifest["runs"]:
            if entry["split"] != "development":
                continue  # Training files are not part of this page's read boundary.
            rid = entry["run_id"]
            require(rid not in self.runs, "Duplicate development identity")
            self.runs[rid] = entry
            for ref in entry["files"]:
                self._add(ref)
        require(len(self.runs) == 13, "Expected exactly thirteen allowlisted development runs")

    def _add(self, ref: dict) -> None:
        previous = self.refs.get(ref["path"], ref["sha256"])
        require(previous == ref["sha256"], "Conflicting artifact fingerprints")
        self.refs[ref["path"]] = ref["sha256"]

    def bytes(self, name: str) -> bytes:
        require(name in self.refs, "Artifact is outside the JSON allowlist")
        relative = Path(name)
        require(not relative.is_absolute() and ".." not in relative.parts
                and relative.suffix in {".json", ".jsonl"}, "Only allowlisted JSON is supported")
        cursor = self.root
        for part in relative.parts:
            cursor = cursor / part
            require(not cursor.is_symlink(), f"Symlink artifact is unavailable: {name}")
        try:
            data = cursor.read_bytes()
        except OSError as exc:
            raise Unavailable(f"Missing or unreadable artifact: {name}") from exc
        require(digest(data) == self.refs[name], f"Fingerprint mismatch: {name}")
        return data

    def json(self, name: str) -> Any:
        try:
            return strict_json(self.bytes(name).decode("utf-8"))
        except (UnicodeError, ValueError) as exc:
            raise Unavailable(f"{name}: {exc}") from exc

    def jsonl(self, name: str) -> list[dict]:
        try:
            return [strict_json(line) for line in self.bytes(name).decode("utf-8").splitlines()]
        except (UnicodeError, ValueError) as exc:
            raise Unavailable(f"{name}: invalid JSONL ({exc})") from exc

    def calibration(self, mode: str) -> dict:
        require(mode in MODES, "Unknown saved detector version")
        data = self.json(f"{MODES[mode]}/threshold-whole-run-v2/calibration.json")
        require(data["schema_version"] == 2 and data["status"] == "unsuccessful"
                and data["threshold"] is None, "Unexpected calibration status; this demo cannot apply thresholds")
        require(data["config"] == {"minimum_faulty_run_recall": 0.8, "maximum_healthy_candidates": 0}
                and data["policy"].startswith("dev-whole-run-v2;"), "Incompatible declared calibration policy")
        return data

    def research(self, run_id: str) -> ResearchRun:
        require(run_id in self.runs, "Run is not an allowlisted development run")
        records = self.jsonl(f"{BASE}/ingestion/{run_id}/records.jsonl")
        windows = self.jsonl(f"{BASE}/features/{run_id}/windows.jsonl")
        lookup = {r["line_id"]: r for r in records}
        require(len(lookup) == len(records), "Duplicate record identities")
        require(bool(windows), "No saved diagnostic windows")
        linked = []
        for i, window in enumerate(windows):
            start, end = utc(window["start"]), utc(window["end"])
            require(window["run_id"] == run_id and end-start == timedelta(seconds=30)
                    and window["window_id"] == f"{run_id}:{start.isoformat()}"
                    and start.timestamp() % 30 == 0, "Incompatible window identity/grid")
            if i:
                require(utc(windows[i-1]["end"]) == start, "Discontinuous saved window grid")
            for line in window["line_ids"]:
                require(line in lookup, "Window references a missing original record")
                record = lookup[line]
                require(record["source"] in {"application.jsonl", "postgresql.jsonl"}
                        and line == f"{record['source']}:{record['line_number']}"
                        and start <= utc(record["timestamp"]) < end, "Record citation/time mismatch")
            linked.extend(window["line_ids"])
        require(len(linked) == len(set(linked)) == len(records) and set(linked) == set(lookup),
                "Saved windows do not exactly partition original records")
        scores, timing = {}, set()
        for mode, prefix in MODES.items():
            calibration = self.calibration(mode)
            report = self.json(f"{prefix}/scores/{run_id}/score-report.json")
            rows = self.jsonl(f"{prefix}/scores/{run_id}/scores.jsonl")
            require(len(rows) == len(windows) == report["window_count"], "Incomplete score set")
            require(report["model_id"] == calibration["detector"]["model_id"]
                    and report["alert_threshold"] is None
                    and report["score_definition"] == "negative-score_samples; higher-is-more-anomalous",
                    "Score/model/convention mismatch")
            for i, (row, window) in enumerate(zip(rows, windows)):
                require(all(row[k] == window[k] for k in ("run_id", "window_id", "start", "end", "line_ids")),
                        "Saved scores reference different windows/evidence")
                require(row["coverage_unknown"] == (i in (0, len(rows)-1)), "Coverage flag mismatch")
                score = row["anomaly_score"]
                require((row["status"] == "scored") == (score is not None)
                        and (score is None or math.isfinite(score)), "Invalid/null score state")
            timing.add(calibration["timing_flags"][run_id])
            scores[mode] = rows
        require(len(timing) == 1, "Detector timing flags conflict")
        return ResearchRun(run_id, records, windows, scores, timing.pop())

    def bundle(self) -> dict:
        name = f"{EVIDENCE}/evidence.jsonl"
        payloads = self.jsonl(name)
        report = self.json(f"{EVIDENCE}/evidence-report.json")
        require(len(payloads) == len(report["bundles"]) == 1
                and report["input_usage"] == "synthetic-test-only", "Expected one synthetic bundle")
        payload, audit = payloads[0], report["bundles"][0]
        require(audit["status"] == "selected" and audit["payload_sha256"] == digest(self.bytes(name))
                and audit["payload_bytes"] == len(self.bytes(name)), "Evidence audit/payload mismatch")
        candidate = audit["candidate"]
        require(candidate["run_id"] == payload["run_id"] == report["run_id"]
                and candidate["candidate_id"] == payload["candidate_id"]
                and candidate["start"] == payload["candidate_start"]
                and candidate["end"] == payload["candidate_end"], "Candidate/bundle identity mismatch")
        citations = [item["citation"] for item in payload["evidence"]]
        require(citations == audit["retained_citations"], "Retained citation audit mismatch")
        lookup = {}
        regions = Counter()
        for item in payload["evidence"]:
            citation, record = item["citation"], item["record"]
            key = (citation["run_id"], citation["line_id"])
            require(key not in lookup and key[0] == payload["run_id"]
                    and key[1] == record["line_id"] == f"{record['source']}:{record['line_number']}",
                    "Invalid retained citation identity")
            lookup[key] = record
            regions[item["region"]] += 1
        for region in ("before", "candidate", "after"):
            require(regions[region] == audit["retained"][region]
                    and audit["available"][region] == audit["retained"][region]+audit["omitted"][region],
                    "Inconsistent omission counts")
        return {"payload": payload, "audit": audit, "lookup": lookup}

    def responses(self, mode: str, bundle: dict) -> dict:
        require(mode in {"Saved live smoke", "Mocked response"}, "Unknown response source")
        payload = bundle["payload"]
        if mode == "Saved live smoke":
            report = self.json(f"{LIVE}/run-report.json")
            workflow = self.json(f"{LIVE}/workflow.json")
            require(report["mode"] == workflow["mode"] == "live"
                    and report["status"] == workflow["status"] == "validated"
                    and report["candidate_id"] == payload["candidate_id"], "Saved live identity/status mismatch")
            triage, rca = workflow["triage"], workflow["rca"]
            require(len(workflow["attempts"]) == 2, "Unexpected saved smoke attempts")
            for stage, attempt in zip(("triage", "rca"), workflow["attempts"]):
                require(attempt["stage"] == stage and attempt["validated"] and not attempt["validation_errors"],
                        "Saved response was not validated")
                users = [strict_json(m["content"]) for m in attempt["request"]["body"]["messages"] if m["role"] == "user"]
                require(len(users) == 1 and users[0]["evidence"] == payload,
                        "Saved provider request used a different evidence bundle")
                if stage == "rca":
                    require(users[0]["triage"] == triage, "RCA request used a different Triage response")
            provenance = dict(kind=mode, model=workflow["model"], attempts=2,
                              input_tokens=workflow["total_input_tokens"], output_tokens=workflow["total_output_tokens"],
                              elapsed_seconds=workflow["elapsed_seconds"])
        else:
            report = self.json(f"{MOCK}/mock-report.json")
            responses = self.jsonl(f"{MOCK}/validated-responses.jsonl")
            require(report["mode"] == "mock-only-no-model-calls" and report["status"] == "validated"
                    and len(responses) == 1, "Mock result unavailable/unvalidated")
            response = responses[0]
            require(response["candidate_id"] == payload["candidate_id"] and response["run_id"] == payload["run_id"]
                    and response["validation_only"] is True, "Mock response belongs to a different candidate")
            triage, rca = response["triage"], response["rca"]
            provenance = dict(kind=mode, model=None, attempts=report["mock_calls_consumed"],
                              input_tokens=None, output_tokens=None, elapsed_seconds=None)
        for filename in ("evidence.jsonl", "evidence-report.json"):
            require(report["input_sha256"][filename] == self.refs[f"{EVIDENCE}/{filename}"],
                    "Response provenance refers to a different evidence export")
        schemas = strict_json((self.root / "demo/response-schemas.json").read_text())
        for stage, response in (("triage", triage), ("rca", rca)):
            errors = list(Draft202012Validator(schemas[stage]).iter_errors(response))
            require(not errors, f"Saved {stage} response violates its versioned display schema")
            validate_citations(response, bundle["lookup"])
        times = [utc(e["timestamp"]) for e in triage["timeline"]]
        require(times == sorted(times), "Triage timeline is not chronological")
        for event in triage["timeline"]:
            require(utc(event["timestamp"]) in {utc(bundle["lookup"][(c["run_id"], c["line_id"])]["timestamp"])
                    for c in event["citations"]}, "Triage timeline disagrees with its cited evidence")
        for service in triage["affected_services"]:
            require(service["service"] in {bundle["lookup"][(c["run_id"], c["line_id"])]["service"]
                    for c in service["citations"]}, "Triage affected service/citation mismatch")
        hypotheses = rca["hypotheses"]
        require((rca["status"] == "diagnosis" and 1 <= len(hypotheses) <= 2 and bool(rca["observations"]))
                or (rca["status"] != "diagnosis" and not hypotheses), "Invalid diagnosis/abstention")
        require([h["rank"] for h in hypotheses] == list(range(1, len(hypotheses)+1))
                and len({h["category"] for h in hypotheses}) == len(hypotheses), "Invalid hypothesis ranks/categories")
        require(not hypotheses or bool(hypotheses[0]["mitigations"]), "Leading hypothesis lacks mitigation")
        response_path = f"{LIVE}/workflow.json" if mode == "Saved live smoke" else f"{MOCK}/validated-responses.jsonl"
        provenance.update(candidate_id=payload["candidate_id"], evidence_sha256=self.refs[f"{EVIDENCE}/evidence.jsonl"],
                          evidence_report_sha256=self.refs[f"{EVIDENCE}/evidence-report.json"],
                          response_path=response_path, response_sha256=self.refs[response_path])
        return {"triage": triage, "rca": rca, "provenance": provenance}


def validate_citations(value: Any, lookup: dict) -> None:
    if isinstance(value, dict):
        if "run_id" in value and "line_id" in value:
            require((value["run_id"], value["line_id"]) in lookup,
                    "Response citation is omitted, invented or belongs to a different run")
        for child in value.values():
            validate_citations(child, lookup)
    elif isinstance(value, list):
        for child in value:
            validate_citations(child, lookup)
