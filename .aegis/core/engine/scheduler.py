"""Checker scheduling with fail-closed execution + evidence semantics (WP-H, R2).

Runs each registered checker as a real subprocess, captures structured output,
and maps it to a unified CheckerOutcome. Classification is REUSED from
gate-check.classify_gate (EQ-05 single authority) — the engine normalizes the
legacy BLOCK token to FAIL but never invents a parallel classification scheme.

Fail-closed rules (master-exec §WP-H, hardened by R2):
  * required checker script missing        -> BLOCKED (TOOL_MISSING)
  * subprocess crash / timeout             -> BLOCKED (EXECUTION_FAILED)
  * scan checker, exit 0, zero files       -> BLOCKED (ZERO_SCAN)
  * artifact execution_status BLOCKED/UNKNOWN -> that state
  * stale / missing / corrupt / tampered / foreign artifact -> never PASS
    (required -> BLOCKED, optional -> UNKNOWN)
  * genuinely not applicable               -> SKIPPED (never a false PASS)

R2 evidence trustworthiness: each run gets a unique run_id; the previous
artifact is quarantined (preserved, never deleted) before the checker runs; the
checker receives the run identity via env and stamps its artifact; afterwards
the scheduler verifies freshness + identity + integrity. Every outcome carries
run_id / project_id / execution_status / timing / artifact_digest.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .artifact import (new_run_id, quarantine_artifact, verify_artifact,
                       QuarantineError, stamp_artifact, write_artifact_atomic,
                       ArtifactWriteError)
from .registry import CheckerRegistry, CheckerSpec, is_adopted
from .result import CheckerOutcome, GateState, GATE_PRECEDENCE
from .source_adapter import scan_integrity_block
from .coverage import primary_applicable_paths, CHECKER_SCOPE_SUFFIXES

_GATE_CLASSIFY = None


def _scan_cwd(project_root: Path) -> Path:
    """WP-05 FINAL: cwd for the checker subprocess = the UNTRUSTED source_root when
    the trusted runner injected AEGIS_SOURCE_ROOT (env only), else project_root.
    The checker's loader rebases module source roots onto the same env value, so
    cwd and scan target agree. --config remains the trusted project_root config."""
    injected = os.environ.get("AEGIS_SOURCE_ROOT")
    if injected and injected.strip():
        return Path(os.path.normpath(os.path.abspath(injected.strip())))
    return Path(project_root)


def _classify_fn(scripts_dir: Path):
    """Load gate-check.classify_gate once (reuse, do not reimplement)."""
    global _GATE_CLASSIFY
    if _GATE_CLASSIFY is not None:
        return _GATE_CLASSIFY
    path = scripts_dir / "gate-check.py"
    spec = importlib.util.spec_from_file_location("aegis_gate_check", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load gate-check classifier from {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _GATE_CLASSIFY = mod.classify_gate
    return _GATE_CLASSIFY


def _normalize(state: str) -> str:
    # gate-check uses BLOCK for confirmed blocking violations; the unified
    # 6-state model calls that FAIL. Everything else passes through.
    return GateState.FAIL if state == "BLOCK" else state


def _worse(a: str, b: str) -> str:
    """Return the worse (higher-precedence) of two gate states."""
    return a if GATE_PRECEDENCE.index(a) <= GATE_PRECEDENCE.index(b) else b


def _artifact_counts(art: dict) -> Dict[str, Any]:
    summary = art.get("summary") or {}
    findings = art.get("findings") or []
    scanned = summary.get("scanned_files")
    if scanned is None:
        scanned = summary.get("discovered_files")
    if scanned is None:
        scanned = art.get("scanned_files")
    return {
        "findings_count": len(findings) if isinstance(findings, list) else summary.get("total_findings", 0),
        "unknown_count": summary.get("unknown_count", 0),
        "scanned_files": scanned,
        "execution_status": art.get("execution_status") or summary.get("execution_status"),
    }


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def run_checker(spec: CheckerSpec, scripts_dir: Path, project_root: Path,
                technology: Dict[str, Any], mode: str = "ci",
                timeout: int = 120, run_id: Optional[str] = None,
                run_start_ts: Optional[float] = None,
                project_id: str = "",
                adopted_domains: Optional[List[str]] = None,
                source_context: Optional[Dict[str, Any]] = None) -> CheckerOutcome:
    run_id = run_id or new_run_id()
    run_start_ts = run_start_ts if run_start_ts is not None else time.time()
    # R3: adoption (project config) is separate from intrinsic `required`; an
    # adopted domain is fail-closed (effective required) even though its spec
    # stays required=False to preserve the frozen opt-in registry contract.
    adopted = is_adopted(spec, project_root, adopted_domains)
    eff_req = spec.required or adopted
    base = dict(checker_id=spec.checker_id, required=spec.required,
                run_id=run_id, project_id=project_id or None, adopted=adopted)

    if not spec.applicable(technology):
        return CheckerOutcome(state=GateState.SKIPPED, applicable=False,
                              reason="NOT_APPLICABLE", **base)

    # WP-12: trusted EMPTY_SOURCE_SCOPE. For a source-scanning checker whose PRIMARY
    # applicable scope — recomputed HERE by trusted code from the trusted Source
    # Manifest + the Checker Scope Contract — is empty, the checker legitimately
    # SKIPs without running: no ZERO_SCAN, no fabricated PASS, and the empty claim
    # is never taken from the agent/outcome (it is derived from the trusted manifest).
    # A non-empty scope falls through to real execution (script/artifact/zero-scan
    # fail-closed rules below still apply). Requires a trusted manifest (files list).
    if (source_context and spec.scan_checker
            and spec.checker_id in CHECKER_SCOPE_SUFFIXES):
        manifest = source_context.get("manifest")
        if isinstance(manifest, dict) and isinstance(manifest.get("files"), list):
            if not primary_applicable_paths(spec.checker_id, manifest):
                return CheckerOutcome(state=GateState.SKIPPED, applicable=False,
                                      reason="EMPTY_SOURCE_SCOPE", **base)

    # R3: a project-declared adopted domain whose registry is missing is BLOCKED
    # (adoption without its governance configuration is untrustworthy).
    if adopted and spec.adopted_registry_relpath and not (
            project_root / spec.adopted_registry_relpath).is_file():
        return CheckerOutcome(state=GateState.BLOCKED,
                              reason="ADOPTED_REGISTRY_MISSING",
                              command=spec.script, **base)

    script_path = scripts_dir / spec.script
    if not script_path.is_file():
        state = GateState.BLOCKED if eff_req else GateState.SKIPPED
        return CheckerOutcome(state=state, reason="TOOL_MISSING",
                              command=spec.script, **base)

    # R2-B: isolate the previous artifact (preserve history) so any artifact at
    # the fixed path after this point must have been produced by THIS run. A
    # quarantine failure is explicit and fail-closed — never swallowed into PASS.
    try:
        quarantine_artifact(project_root, spec.artifact_relpath, run_id)
    except QuarantineError as exc:
        state = GateState.BLOCKED if eff_req else GateState.UNKNOWN
        return CheckerOutcome(state=state, reason=f"QUARANTINE_FAILED:{exc}",
                              command=spec.script, **base)

    cmd = ["python3", str(script_path), *spec.args,
           "--config", str(project_root / ".aegis" / "aegis-project.yaml")]
    env = dict(os.environ)
    env.update(AEGIS_RUN_ID=run_id, AEGIS_PROJECT_ID=project_id,
               AEGIS_CHECKER_ID=spec.checker_id, AEGIS_RUN_START=str(run_start_ts))
    start = time.time()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout, cwd=str(_scan_cwd(project_root)), env=env)
    except subprocess.TimeoutExpired:
        state = GateState.BLOCKED if eff_req else GateState.UNKNOWN
        return CheckerOutcome(state=state, reason="EXECUTION_TIMEOUT",
                              elapsed_ms=int((time.time() - start) * 1000),
                              started_at=_iso(start), completed_at=_iso(time.time()),
                              command=" ".join(cmd), **base)
    except OSError as exc:
        state = GateState.BLOCKED if eff_req else GateState.UNKNOWN
        return CheckerOutcome(state=state, reason=f"EXECUTION_FAILED:{exc}",
                              started_at=_iso(start), completed_at=_iso(time.time()),
                              command=" ".join(cmd), **base)
    elapsed = int((time.time() - start) * 1000)
    completed = time.time()

    classify = _classify_fn(scripts_dir)
    status = "PASS" if proc.returncode == 0 else "FAIL"
    cr = {"status": status, "output": proc.stdout[:5000],
          "stderr": proc.stderr[:2000], "exit_code": proc.returncode}
    state = _normalize(classify(spec.checker_id, cr, mode))

    # R2-D: verify the artifact is fresh, identity-matched and intact.
    art, art_issues = verify_artifact(
        project_root, spec.artifact_relpath, run_id=run_id,
        project_id=project_id, checker_id=spec.checker_id,
        run_start_ts=run_start_ts)
    counts: Dict[str, Any] = {}
    reason = None
    if art is not None:
        counts = _artifact_counts(art)
        # WP-02: in trusted PR mode the engine binds a trusted source_integrity
        # block (source manifest digest + PR/core identity + real scan count) onto
        # the artifact and re-stamps it. Additive; local mode (no source_context)
        # leaves the checker's artifact untouched (historical behavior preserved).
        if source_context and spec.artifact_relpath:
            integrity = scan_integrity_block(
                trusted_core_sha=source_context.get("trusted_core_sha"),
                source_commit_sha=source_context.get("source_commit_sha"),
                source_root=source_context.get("source_root"),
                project_id=project_id,
                manifest=source_context.get("manifest") or {},
                scan_count=int(counts.get("scanned_files") or 0),
                scan_status=counts.get("execution_status") or "",
                repository_id=source_context.get("repository_id"),
                base_sha=source_context.get("base_sha"),
                pr_number=source_context.get("pr_number"))
            art["source_integrity"] = integrity
            try:
                art = stamp_artifact(
                    art, run_id=run_id, project_id=project_id,
                    checker_id=spec.checker_id,
                    execution_status=counts.get("execution_status"),
                    started_at=art.get("started_at"),
                    completed_at=art.get("completed_at"),
                    exit_code=proc.returncode,
                    scanned_files=counts.get("scanned_files"))
                write_artifact_atomic(project_root, spec.artifact_relpath, art)
            except ArtifactWriteError:
                art_issues.append("SOURCE_INTEGRITY_WRITE_FAILED")
        exec_status = counts.get("execution_status")
        if exec_status == "BLOCKED":
            state, reason = GateState.BLOCKED, "CHECKER_BLOCKED"
        elif exec_status == "UNKNOWN":
            state, reason = GateState.UNKNOWN, "CHECKER_UNKNOWN"
        elif exec_status == "SKIPPED" and state == GateState.PASS:
            state, reason = GateState.SKIPPED, "NOT_ADOPTED"
        elif (exec_status == "COMPLETED_WITH_FINDINGS"
              and state == GateState.PASS):
            state, reason = GateState.REVIEW, "ADVISORY_FINDINGS"
        if (spec.scan_checker and proc.returncode == 0
                and state == GateState.PASS):
            # R2-B: a scan checker must prove an applicable scan count. Zero
            # files, or a missing/unverifiable count, can never yield PASS.
            scanned = counts.get("scanned_files")
            if scanned == 0:
                state, reason = GateState.BLOCKED, "ZERO_SCAN"
            elif scanned is None:
                state, reason = GateState.BLOCKED, "SCAN_COUNT_UNVERIFIED"

    # R2: untrustworthy evidence can never PASS. A required checker whose
    # artifact is missing/corrupt/stale/tampered/foreign is BLOCKED even if the
    # subprocess exited non-zero (no trustworthy evidence either way); an
    # optional one may not PASS/REVIEW on untrustworthy evidence.
    if art_issues:
        if eff_req:
            state = _worse(state, GateState.BLOCKED)
            reason = "ARTIFACT_UNTRUSTED:" + ",".join(art_issues)
        elif state in (GateState.PASS, GateState.REVIEW):
            state = _worse(state, GateState.UNKNOWN)
            reason = "ARTIFACT_UNTRUSTED:" + ",".join(art_issues)

    return CheckerOutcome(
        state=state, exit_code=proc.returncode, elapsed_ms=elapsed,
        findings_count=counts.get("findings_count", 0),
        unknown_count=counts.get("unknown_count", 0),
        scanned_files=counts.get("scanned_files"),
        reason=reason, artifact=spec.artifact_relpath if art else None,
        command=" ".join(cmd), raw={"stdout": proc.stdout[:5000],
                                    "artifact_issues": art_issues},
        execution_status=counts.get("execution_status"),
        started_at=(art or {}).get("started_at") or _iso(start),
        completed_at=(art or {}).get("completed_at") or _iso(completed),
        artifact_digest=(art or {}).get("artifact_digest"),
        # A domain the project did not adopt is genuinely NOT APPLICABLE: it must
        # not drag an otherwise-clean gate to SKIPPED (card §9 Fixture 3 — a clean
        # project can PASS). Required/core checkers never take the NOT_ADOPTED path.
        applicable=(reason != "NOT_ADOPTED"),
        **base)


def schedule_checkers(registry: CheckerRegistry, scripts_dir: Path,
                      project_root: Path, technology: Dict[str, Any],
                      mode: str = "ci", timeout: int = 120,
                      only: Optional[List[str]] = None,
                      run_id: Optional[str] = None,
                      project_id: str = "",
                      adopted_domains: Optional[List[str]] = None,
                      source_context: Optional[Dict[str, Any]] = None) -> List[CheckerOutcome]:
    """Run all applicable checkers (or a named subset) under one run identity."""
    run_id = run_id or new_run_id()
    run_start_ts = time.time()
    outcomes: List[CheckerOutcome] = []
    for spec in registry.all():
        if only is not None and spec.checker_id not in only:
            continue
        outcomes.append(run_checker(spec, scripts_dir, project_root,
                                    technology, mode, timeout, run_id=run_id,
                                    run_start_ts=run_start_ts, project_id=project_id,
                                    adopted_domains=adopted_domains,
                                    source_context=source_context))
    # R3: a requested or adopted checker with no legal registration is BLOCKED
    # (unknown checker), never silently dropped or turned into a false PASS.
    known = {s.checker_id for s in registry.all()}
    unknown = [cid for cid in (only or []) if cid not in known]
    unknown += [cid for cid in (adopted_domains or [])
                if cid not in known and cid not in unknown]
    for cid in unknown:
        outcomes.append(CheckerOutcome(
            checker_id=cid, state=GateState.BLOCKED, required=True,
            reason="UNKNOWN_CHECKER", run_id=run_id, project_id=project_id or None))
    return outcomes
