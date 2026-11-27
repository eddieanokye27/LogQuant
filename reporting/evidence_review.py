"""Offline extraction for AI-assisted semantic review, without provider execution.

Evidence membership comes only from the exact final request, never the broader
review packet. Complete request files and packet records are fingerprinted.
Semantic ratings are separate, explicit reviewer judgments, not inferred here.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections import Counter


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def citations(value, path="response"):
    if isinstance(value, dict):
        if set(value) == {"run_id", "line_id"}:
            yield path, (value["run_id"], value["line_id"])
        else:
            for k, v in value.items():
                yield from citations(v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from citations(v, f"{path}[{i}]")


def exact_records(request: dict, run_id: str) -> dict:
    records = {}
    def add(key, raw):
        if key[0] != run_id or key in records:
            raise ValueError("Wrong-run or duplicated request record")
        records[key] = raw
    for message in request["body"]["messages"]:
        if message["role"] != "user":
            continue
        content = message["content"]
        if content.startswith("RUN "):
            if content.splitlines()[0] != f"RUN {run_id}":
                raise ValueError("Run framing mismatch")
            data = content.encode("utf-8")
            position = 0
            while match := re.search(rb"(?m)^RECORD (\S+) UTF8_BYTES (\d+)\n", data[position:]):
                start = position + match.end()
                size = int(match[2])
                raw = data[start:start+size]
                trailer = b"\nEND_RECORD\n"
                if data[start+size:start+size+len(trailer)] != trailer:
                    raise ValueError("Incomplete physical record framing")
                add((run_id, match[1].decode()), json.loads(raw))
                position = start + size + len(trailer)
        elif content.lstrip().startswith("{"):
            body = json.loads(content)
            if "evidence" in body:
                for item in body["evidence"]["evidence"]:
                    key = item["citation"]
                    add((key["run_id"], key["line_id"]), item["record"]["raw_record"])
            # Triage and chunk summaries are not original diagnostic records.
    if not records:
        raise ValueError("No exact-stage original records extracted")
    return records


def compact_record(raw: dict) -> str:
    keys = ("timestamp", "service", "severity", "event", "method", "route", "status",
            "duration_ms", "exception_type", "exception_message", "message", "error_severity",
            "state_code", "sqlstate", "detail", "hint", "context", "backend_type")
    return json.dumps({k: raw[k] for k in keys if raw.get(k) is not None}, ensure_ascii=False)


def card(packet: dict, workflow: dict, run_id: str) -> tuple[str, dict]:
    response = packet["response"]
    final = workflow["attempts"][-1]
    records = exact_records(final["request"], run_id)
    packet_records = {(run_id, r["line_id"]): r["raw_record"] for r in packet["evidence"]}
    if any(packet_records.get(k) != v for k, v in records.items()):
        raise ValueError("Exact request record differs from original packet")
    refs = list(citations(response))
    missing = [(p, k) for p, k in refs if k not in records]
    text = ["COMPLETE FINAL RESPONSE", json.dumps(response, ensure_ascii=False, indent=2),
            "EXACT FINAL-STAGE CITED ORIGINAL RECORDS (complete raw JSON)"]
    seen = set()
    for path, key in refs:
        if key in seen:
            continue
        seen.add(key)
        text.append(f"{key[0]} / {key[1]}: " + (json.dumps(records[key], ensure_ascii=False) if key in records else "NOT IN EXACT INPUT"))
    text += ["EXACT-STAGE CONTEXT INDEX (all original records parsed; index is not exhaustive semantic review)"]
    groups = {}
    for key, raw in records.items():
        group = (raw.get("route"), raw.get("status"), raw.get("exception_type"),
                 raw.get("exception_message"), raw.get("error_severity"),
                 raw.get("message") if key[1].startswith("postgresql") else None)
        groups.setdefault(group, []).append((key, raw))
    for entries in groups.values():
        first, last = entries[0], entries[-1]
        text.append(f"GROUP n={len(entries)} first={first[0][1]} {compact_record(first[1])}")
        if len(entries) > 1:
            text.append(f"last={last[0][1]} {compact_record(last[1])}")
    # Full evidence remains in exact request and machine-readable extraction; no
    # evidence is cut to fit a reviewer context or passed to a new provider call.
    metadata = {"request_record_count": len(records), "packet_record_count": len(packet_records),
                "citation_occurrences": len(refs), "distinct_citations": len(seen),
                "missing_exact_stage_citations": [{"path": p, "run_id": k[0], "line_id": k[1]} for p, k in missing],
                "exact_records_sha256": sha(json.dumps([
                    {"run_id": k[0], "line_id": k[1], "raw_record": v} for k, v in sorted(records.items())
                ], sort_keys=True, ensure_ascii=False).encode()),
                "request_sha256": sha(json.dumps(final["request"], sort_keys=True, ensure_ascii=False).encode()),
                "response_sha256": sha(json.dumps(response, sort_keys=True, ensure_ascii=False).encode()),
                "stage": final.get("a2_stage", final["stage"]),
                "context_groups": len(groups)}
    return "\n".join(text) + "\n", metadata
