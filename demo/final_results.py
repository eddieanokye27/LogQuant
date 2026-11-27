"""Pinned aggregate results only; no research execution or review ratings."""
import hashlib
import json
from pathlib import Path

REPORT = "results/final-report-v1"


def saved_summary(root: Path) -> dict:
    pins = json.loads((root / "demo/final-results-index.json").read_text())
    name = REPORT + "/summary.json"
    if set(pins) != {name}:
        raise ValueError("Unexpected final-results allowlist")
    path = root
    for part in Path(name).parts:
        path = path / part
        if path.is_symlink():
            raise ValueError("Symlink final-results artifact")
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != pins[name]:
        raise ValueError("Final-results fingerprint mismatch")
    value = json.loads(raw)
    if len(value["cases"]) != 39 or len(value["workflows"]) != 3:
        raise ValueError("Incomplete final results")
    return value
