"""Private per-run development traces and reversible retention, outside gate decisions."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from ..models import ProjectConfig
from ..storage import atomic_write_text
from .evidence import build_development_trace
from .result import DEBT_METRICS, TEST_SCOPE_GAP_STATES, GateState, GovernanceResult
from .runtime_paths import run_directory

_LOG = logging.getLogger(__name__)
TRACE = "development-trace.json"
RETENTION = "retention.json"
SCHEMA = "aegis-run/1"


def publish_trace(config: ProjectConfig, result: GovernanceResult, task_id: str, agent: str,
                  elapsed_ms: int) -> str:
    directory = run_directory(config.artifact_root, result.run_id)
    path = directory / TRACE
    if not directory.is_dir() or path.is_symlink() or path.exists():
        raise ValueError("run trace destination not available")
    trace = build_development_trace(result, task_id or result.run_id, agent)
    verified = trace["verification_evidence"]
    for row in verified["checkers"]:
        row.pop("command", None)
    coverage = result.evidence["coverage"]
    expected = sum(c["expected"] for c in coverage.values())
    covered = sum(c["covered"] for c in coverage.values())
    trace.update(
        schema=SCHEMA, trace_id=result.trace_id, generated_at=datetime.now(timezone.utc).isoformat(),
        run_id=result.run_id, elapsed_ms=elapsed_ms, profiles=list(config.governance.applicable_profiles),
        applied_rules=[{"rule_id": "RISK-TIER", "effect": "effective tier " + result.risk_tier}],
        checked_passed=[o.checker_id for o in result.outcomes if o.state == GateState.PASS],
        n_a_with_reason={o.checker_id: o.reason for o in result.outcomes if o.state == GateState.SKIPPED},
        design_decisions=list(result.evidence["governance"]["policy"]),
        coverage=coverage, expected=expected, covered=covered,
        findings=sum(o.findings_count for o in result.outcomes),
        debt=next((o.raw["debt"] for o in result.outcomes if "debt" in o.raw), None),
        cache=result.evidence.get("cache"))
    # Issues may contain paths or policy details. Persist only the category here.
    trace["issues"] = sorted({i.split(":", 1)[0] for i in result.issues})
    trace["exceptions"] = []  # Automated runs never grant governance exceptions.
    atomic_write_text(path, json.dumps(trace, ensure_ascii=False, indent=2))
    return path.relative_to(config.artifact_root).as_posix()


def _read(path: Path) -> dict:
    if path.is_symlink() or not path.is_file():
        raise ValueError("not a regular record")
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("invalid record")
    return value


def _number(value: int) -> int:
    if type(value) is not int or value < 0:
        raise ValueError("invalid counter")
    return value


def _summary(trace: dict, directory: Path) -> dict:
    """Whitelist display data. History never feeds approvals or baseline comparison."""
    run_id = directory.name
    ev = trace["verification_evidence"]
    if (trace["trace_id"] != ev["trace_id"] or trace["schema"] != SCHEMA or trace["run_id"] != run_id or ev["run_id"] != run_id
            or trace["overall_gate"] not in GateState.ALL or trace["mode"] not in ("full", "incremental")
            or not all(isinstance(trace[k], str) for k in ("project_id", "risk_tier", "generated_at"))
            or datetime.fromisoformat(trace["generated_at"]).tzinfo is None):
        raise ValueError("inconsistent trace")
    row = {k: trace[k] for k in ("project_id", "run_id", "generated_at", "overall_gate", "risk_tier", "mode")}
    row.update({k: _number(trace[k]) for k in ("elapsed_ms", "expected", "covered", "findings")})
    if row["covered"] > row["expected"]:
        raise ValueError("invalid coverage count")
    coverage = trace.get("coverage", {})
    if not isinstance(coverage, dict) or not isinstance(coverage.get("asset", {}), dict):
        raise ValueError("invalid coverage record")
    asset = coverage.get("asset", {})
    if "test_scope_gaps" in asset:
        gaps = asset["test_scope_gaps"]
        if not isinstance(gaps, dict) or any(s not in TEST_SCOPE_GAP_STATES for s in gaps.values()):
            raise ValueError("invalid test scope")
        row["test_scope_gaps"] = len(gaps)
    row["debt"] = None if trace["debt"] is None else {k: _number(trace["debt"][k]) for k in DEBT_METRICS}
    row["checkers"] = []
    for check in ev["checkers"]:
        if check["state"] not in GateState.ALL or not isinstance(check["checker_id"], str):
            raise ValueError("invalid checker")
        row["checkers"].append({"id": check["checker_id"], "state": check["state"],
                                "findings": _number(check["findings_count"])})
    marker = directory / RETENTION
    row["archived"] = False
    if marker.is_symlink() or marker.exists():
        meta = _read(marker)
        if meta["run_id"] != run_id or type(meta["archived"]) is not bool:
            raise ValueError("invalid retention state")
        row["archived"] = meta["archived"]
    return row


def history(config: ProjectConfig, *, include_archived: bool = False,
            action: str = "list", keep: int = 20, run_id: str = "", apply: bool = False) -> dict:
    if action not in ("list", "archive", "restore") or keep < 0:
        raise ValueError("invalid history operation")
    if (action == "restore") != bool(run_id) or (action == "list" and apply):
        raise ValueError("restore requires --run-id, --apply requires archive or restore")
    root = config.artifact_root
    base = run_directory(root, "probe").parent
    rows, invalid = [], 0
    for item in base.iterdir() if base.is_dir() else ():
        if item.name == "baseline-apply" or item.is_symlink() or not item.is_dir():
            continue
        try:
            directory = run_directory(root, item.name)
            path = directory / TRACE
            if not path.exists() and not path.is_symlink():
                continue  # In progress, pre-trace release or baseline-only scan.
            trace = _read(path)
            if trace["project_id"] != config.project_id:
                continue
            row = _summary(trace, directory)
        except (OSError, ValueError, TypeError, RuntimeError, KeyError, OverflowError) as exc:
            _LOG.warning("Unreadable run record (%s), excluded from history", type(exc).__name__)
            invalid += 1
            continue
        rows.append(row)
    rows.sort(key=lambda r: (r["generated_at"], r["run_id"]), reverse=True)
    active = [r for r in rows if not r["archived"]]
    selected = []
    if action == "archive":
        selected = active[keep:]
    elif action == "restore":
        selected = [r for r in rows if r["run_id"] == run_id and r["archived"]]
        if not selected:
            raise ValueError("no archived run for that project and ID")
    if apply:
        for row in selected:
            directory = run_directory(root, row["run_id"])
            if _read(directory / TRACE)["project_id"] != config.project_id:
                raise ValueError("project changed during retention")
            marker = {"run_id": directory.name, "archived": action == "archive"}
            atomic_write_text(directory / RETENTION, json.dumps(marker))
            row.update(marker)
    return {"project_id": config.project_id, "invalid": invalid, "action": action,
            "dry_run": not apply, "selected": [r["run_id"] for r in selected],
            "runs": [r for r in rows if include_archived or not r["archived"]]}
