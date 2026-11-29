"""WP-D quality baseline — prior metrics snapshot + trend comparison (EQ-12).

Semantics (ADR-0007):
- first scan with no baseline file  -> establish it from current metrics;
- later scan, no regression         -> update baseline to current (ratchet);
- later scan, regression            -> KEEP the old baseline and flag; the
  regression persists until metrics recover or the baseline is explicitly
  re-established by deleting the file;
- settings fingerprint changed      -> advisory note + re-establish (metrics
  computed under different thresholds are not comparable);
- unreadable/invalid baseline       -> explicit error (fail-closed UNKNOWN at
  the caller); the corrupt file is never silently overwritten.

A metric regresses when current > baseline + tolerance * |baseline|
(tolerance defaults to 0.0: any worsening counts).
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Tuple

TRACKED_METRICS = (
    "cross_module_coupling_pairs",
    "hotspot_count",
    "duplicate_block_groups",
    "high_complexity_functions",
    "max_branch_density",
)

SCHEMA_VERSION = 1
_EPSILON = 1e-9


def settings_fingerprint(settings: dict) -> str:
    return hashlib.sha1(
        json.dumps(settings, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def load_baseline(path: Path) -> Tuple[Optional[dict], Optional[str]]:
    """Return (baseline_doc, error). Absent file -> (None, None)."""
    if not path.is_file():
        return None, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return None, f"baseline unreadable: {exc}"
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        return None, "baseline schema_version missing or unsupported"
    metrics = data.get("metrics")
    if not isinstance(metrics, dict):
        return None, "baseline metrics missing"
    for key in TRACKED_METRICS:
        value = metrics.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None, f"baseline metric '{key}' missing or not numeric"
    return data, None


def compare_metrics(current: dict, baseline_metrics: dict,
                    tolerance: float) -> List[dict]:
    """Per-metric regression list: current beyond baseline + relative tolerance."""
    regressions = []
    for key in TRACKED_METRICS:
        base = baseline_metrics[key]
        cur = current[key]
        if cur > base + tolerance * abs(base) + _EPSILON:
            regressions.append({"metric": key, "baseline": base, "current": cur})
    return regressions


def save_baseline(path: Path, metrics: dict, fingerprint: str,
                  git_head: Optional[str]) -> dict:
    doc = {
        "schema_version": SCHEMA_VERSION,
        "captured_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "settings_fingerprint": fingerprint,
        "git_head": git_head,
        "metrics": {key: metrics[key] for key in TRACKED_METRICS},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n",
                    encoding="utf-8")
    return doc
