"""Execute registered checks under one run identity and verify their artifacts."""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, List, Mapping, Optional, Sequence

from ..models import ProjectConfig
from .targets import audit_paths, expected_paths
from .artifact import (ArtifactWriteError, new_run_id, run_artifact_relpath,
                       runtime_base, stamp_artifact, verify_artifact,
                       write_artifact_atomic)
from .artifact_paths import LEGACY_ASSET_RELPATH, validate_relpath
from .classification import classify_execution
from .planning import CheckerPlan, plan_checker, plan_checkers
from .registry import CheckerRegistry, CheckerSpec
from .result import DEBT_METRICS, TEST_SCOPE_GAP_STATES, CheckerOutcome, GateState
from .runtime_paths import run_directory
from .source_adapter import scan_integrity_block

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class _CheckerRun:
    scripts_dir: Path
    project_root: Path
    config_path: Optional[Path]
    mode: str
    timeout: int
    run_id: str
    start_ts: float
    project_id: str
    source_context: Optional[dict]
    targets: Optional[dict] = None
    cache_dir: Optional[Path] = None

    def command(self, spec: CheckerSpec) -> list[str]:
        config = self.config_path or self.project_root / ".aegis" / "aegis-project.yaml"
        options = ["--cache-dir", str(self.cache_dir)] if self.cache_dir and spec.checker_id == "health" else []
        return [sys.executable, str((self.scripts_dir / spec.script).absolute()),
                *spec.args, *options, "--config", str(config.absolute())]

    def invoke(self, spec: CheckerSpec, cmd: list[str], directory: Path) -> subprocess.CompletedProcess:
        env = dict(os.environ, AEGIS_RUN_ID=self.run_id, AEGIS_PROJECT_ID=self.project_id,
                   AEGIS_CHECKER_ID=spec.checker_id, AEGIS_RUN_START=str(self.start_ts),
                   AEGIS_RUNTIME_ROOT=str(directory.absolute()))
        # Only the runner can redirect the scan. The CLI config stays on the trusted side.
        source = env.get("AEGIS_SOURCE_ROOT", "").strip()
        return subprocess.run(cmd, capture_output=True, text=True, timeout=self.timeout,
                              cwd=os.path.abspath(source) if source else self.project_root, env=env)


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def _artifact_counts(artifact: dict) -> dict:
    summary = artifact.get("summary") or {}
    findings = artifact.get("findings") or []
    scanned = artifact.get("scanned_count", summary.get("scanned_files"))
    if scanned is None:
        scanned = summary.get("discovered_files")
    if scanned is None:
        scanned = artifact.get("scanned_files")
    return {
        "findings_count": len(findings) if isinstance(findings, list) else summary.get("total_findings", 0),
        "unknown_count": summary.get("unknown_count", 0),
        "scanned_files": scanned,
        "execution_status": artifact.get("execution_status"),
    }


def _bind_source(run: _CheckerRun, spec: CheckerSpec, artifact: dict,
                 counts: dict, exit_code: int) -> dict:
    """Only verified evidence may be stamped with the trusted PR identity."""
    context = run.source_context
    if not context or not spec.artifact_relpath:
        return artifact
    integrity = scan_integrity_block(
        trusted_core_sha=context.get("trusted_core_sha"),
        source_commit_sha=context.get("source_commit_sha"),
        source_root=context.get("source_root"), project_id=run.project_id,
        manifest=context.get("manifest") or {},
        scan_count=counts["scanned_files"] or 0, scan_status=counts["execution_status"],
        repository_id=context.get("repository_id"), base_sha=context.get("base_sha"),
        pr_number=context.get("pr_number"))
    bound = stamp_artifact(
        dict(artifact, source_integrity=integrity), run_id=run.run_id,
        project_id=run.project_id, checker_id=spec.checker_id,
        started_at=artifact.get("started_at"), completed_at=artifact.get("completed_at"),
        exit_code=exit_code, scanned_files=counts["scanned_files"])
    write_artifact_atomic(run.project_root, run_artifact_relpath(run.run_id, spec.artifact_relpath), bound)
    return bound


def _completed_checker(plan: CheckerPlan, run: _CheckerRun, proc: subprocess.CompletedProcess,
                       start: float, completed: float, identity: dict) -> CheckerOutcome:
    spec = plan.spec
    path = run_artifact_relpath(run.run_id, spec.artifact_relpath) if spec.artifact_relpath else None
    artifact, issues = verify_artifact(
        run.project_root, path, run_id=run.run_id,
        project_id=run.project_id, checker_id=spec.checker_id, run_start_ts=run.start_ts)
    counts = _artifact_counts(artifact) if artifact and not issues else {}
    scanned = counts.get("scanned_files")
    if scanned is not None and (type(scanned) is not int or scanned < 0):
        issues.append("SCAN_COUNT_UNVERIFIED")
    metrics = {}
    if artifact and not issues and spec.checker_id in (run.targets or {}):
        audit = audit_paths(run.targets[spec.checker_id], artifact)
        metrics["coverage"] = audit
        if spec.checker_id == "asset" and isinstance(artifact.get("module_coverage"), list):
            # File counts cover declared roots only. Preserve the asset checker's
            # separate verdict on modules whose test scope could not be verified.
            audit["test_scope_gaps"] = {
                row["module_id"]: row["status"] for row in artifact["module_coverage"]
                if isinstance(row, dict) and isinstance(row.get("module_id"), str)
                and row.get("status") in TEST_SCOPE_GAP_STATES
            }
        if not audit["complete"] and artifact.get("execution_status") != "SKIPPED":
            _LOG.error("Path coverage mismatch for %s", spec.checker_id)
            issues.append("SCAN_COVERAGE_MISMATCH")
    if artifact and not issues and spec.checker_id == "health" and run.cache_dir:
        cache = (artifact.get("coverage") or {}).get("cache")
        if cache is not None:
            metrics["cache"] = cache
            if cache.get("invalid"):
                _LOG.warning("Health cache invalid, fresh analysis used")
    if artifact and not issues and spec.checker_id == "debt":
        summary = artifact.get("summary", {})
        if all(type(summary.get(k)) is int and summary[k] >= 0 for k in DEBT_METRICS):
            metrics["debt"] = {k: summary[k] for k in DEBT_METRICS}
    if artifact and not issues:
        try:
            artifact = _bind_source(run, spec, artifact, counts, proc.returncode)
        except ArtifactWriteError as exc:
            _LOG.error("Cannot bind source for %s (%s)", spec.checker_id, type(exc).__name__)
            issues.append("SOURCE_INTEGRITY_WRITE_FAILED")
    state, reason = classify_execution(
        spec.checker_id, mode=run.mode, exit_code=proc.returncode,
        stdout=proc.stdout[:5000], execution_status=counts.get("execution_status"),
        scanned_files=scanned, scan_checker=spec.scan_checker, required=plan.effective_required,
        artifact_issues=issues)
    verified = artifact if artifact and not issues else {}
    return CheckerOutcome(
        **identity, state=state, reason=reason, exit_code=proc.returncode,
        elapsed_ms=int((completed - start) * 1000), **counts,
        artifact=path if verified else None,
        raw={"stdout": proc.stdout[:5000], "artifact_issues": issues, **metrics},
        started_at=verified.get("started_at") or _iso(start),
        completed_at=verified.get("completed_at") or _iso(completed),
        artifact_digest=verified.get("artifact_digest"), applicable=reason != "NOT_ADOPTED")


def _execute_checker(plan: CheckerPlan, run: _CheckerRun, directory: Optional[Path]) -> CheckerOutcome:
    spec = plan.spec
    identity = dict(checker_id=spec.checker_id, required=spec.required, adopted=plan.adopted,
                    run_id=run.run_id, project_id=run.project_id or None)
    failed = GateState.BLOCKED if plan.effective_required else GateState.UNKNOWN
    if directory is None:
        return CheckerOutcome(**identity, state=failed, reason="RUN_DIRECTORY_UNAVAILABLE")
    if plan.action != "RUN":
        return CheckerOutcome(**identity, state=plan.action, reason=plan.reason,
                              applicable=plan.applicable,
                              command=spec.script if plan.applicable and spec.script else None)
    try:
        if spec.artifact_relpath is not None:
            validate_relpath(spec.artifact_relpath)
    except ValueError:
        _LOG.error("Invalid artifact path for %s", spec.checker_id)
        return CheckerOutcome(**identity, state=failed, reason="ARTIFACT_PATH_INVALID")

    cmd = run.command(spec)
    identity["command"] = " ".join(cmd)
    start = time.time()
    try:
        proc = run.invoke(spec, cmd, directory)
    except (subprocess.TimeoutExpired, OSError, UnicodeError) as exc:
        end = time.time()
        _LOG.error("Checker %s failed (%s)", spec.checker_id, type(exc).__name__)
        reason = ("EXECUTION_TIMEOUT" if isinstance(exc, subprocess.TimeoutExpired)
                  else f"EXECUTION_FAILED:{type(exc).__name__}")
        return CheckerOutcome(**identity, state=failed, reason=reason,
                              elapsed_ms=int((end - start) * 1000),
                              started_at=_iso(start), completed_at=_iso(end))
    return _completed_checker(plan, run, proc, start, time.time(), identity)


def _check_parallel_outputs(plans: Sequence[CheckerPlan]) -> None:
    reserved = set()
    for plan in plans:
        if plan.action != "RUN" or not plan.spec.artifact_relpath:
            continue
        paths = [validate_relpath(plan.spec.artifact_relpath)]
        if plan.spec.checker_id == "asset":
            paths.append(LEGACY_ASSET_RELPATH)
        for path in paths:
            key = path.casefold()
            if key in reserved:
                raise ValueError("concurrent checkers share an artifact path")
            reserved.add(key)


def _execute_plans(plans: Sequence[CheckerPlan], run: _CheckerRun, jobs: int = 1) -> List[CheckerOutcome]:
    """Claim the entire run once, across threads and processes. Never reuse old contents."""
    if type(jobs) is not int or not 1 <= jobs <= 16:
        raise ValueError("jobs must be an integer from 1 to 16")
    if jobs > 1:
        _check_parallel_outputs(plans)
    directory = None
    # Even an empty-scope scan can publish a manifest with verified skips.
    if plans:
        try:
            target = run_directory(runtime_base(run.project_root), run.run_id)
            target.mkdir(mode=0o700, parents=True, exist_ok=False)
            directory = target
        except (OSError, ValueError, RuntimeError) as exc:
            _LOG.error("Cannot reserve an isolated scan directory (%s)", type(exc).__name__)

    def execute(plan):
        outcome = _execute_checker(plan, run, directory)
        targets = (run.targets or {}).get(outcome.checker_id)
        if targets is not None and "coverage" not in outcome.raw:
            # Missing evidence, including a timeout, cannot shrink the denominator.
            outcome.raw["coverage"] = audit_paths(targets, {})
        return outcome

    if jobs > 1 and len(plans) > 1 and directory is not None:
        with ThreadPoolExecutor(max_workers=jobs, thread_name_prefix="aegis") as pool:
            return list(pool.map(execute, plans))
    return [execute(plan) for plan in plans]


def run_checker(spec: CheckerSpec, scripts_dir: Path, project_root: Path,
                technology: Mapping[str, Any], mode: str = "ci", timeout: int = 120,
                run_id: Optional[str] = None, run_start_ts: Optional[float] = None,
                project_id: str = "", adopted_domains: Optional[Sequence[str]] = None,
                source_context: Optional[dict] = None,
                config_path: Optional[Path] = None) -> CheckerOutcome:
    """Run one isolated check. An explicitly supplied run identity must be unused."""
    run = _CheckerRun(scripts_dir, project_root, config_path, mode, timeout,
                      run_id or new_run_id(), time.time() if run_start_ts is None else run_start_ts,
                      project_id, source_context)
    plan = plan_checker(spec, scripts_dir, project_root, technology, adopted_domains,
                        (source_context or {}).get("manifest"))
    return _execute_plans((plan,), run)[0]


def schedule_checkers(registry: CheckerRegistry, scripts_dir: Path, project_root: Path,
                      technology: Mapping[str, Any], mode: str = "ci", timeout: int = 120,
                      only: Optional[List[str]] = None, run_id: Optional[str] = None,
                      project_id: str = "", adopted_domains: Optional[Sequence[str]] = None,
                      source_context: Optional[dict] = None,
                      config_path: Optional[Path] = None,
                      project_config: Optional[ProjectConfig] = None, jobs: int = 1,
                      cache_dir: Optional[Path] = None) -> List[CheckerOutcome]:
    """Plan before starting any checks. All children share the validated config."""
    plans = plan_checkers(registry, scripts_dir, project_root, technology, only=only,
                          adopted_domains=adopted_domains, manifest=(source_context or {}).get("manifest"))
    selected = {p.spec.checker_id for p in plans if p.action == "RUN"}
    try:
        targets = expected_paths(project_config, selected) if project_config else None
    except (OSError, RuntimeError, ValueError) as exc:
        _LOG.error("Cannot establish scan scope (%s)", type(exc).__name__)
        return [CheckerOutcome(checker_id=p.spec.checker_id, state=GateState.BLOCKED,
                               reason="SCOPE_UNAVAILABLE") for p in plans]
    run = _CheckerRun(scripts_dir, project_root, config_path, mode, timeout,
                      run_id or new_run_id(), time.time(), project_id, source_context, targets, cache_dir)
    return _execute_plans(plans, run, jobs)
