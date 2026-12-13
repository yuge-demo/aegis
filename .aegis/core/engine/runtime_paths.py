"""WP-03 — Runtime Path Registry (single authority for AEGIS's OWN runtime output).

AEGIS generates artifacts while it governs a project. Those generated files are
NOT part of the change under review: if they entered the change digest, every run
would mutate the digest and no externally-issued approval could ever bind
(R1-B-02), and a clean LOW change would be mis-graded by its own exhaust.

This module is the ONE place that defines where runtime output lives and which
path prefixes are engine output. Consumers:
  * core.engine.risk._is_engine_output  — exclude runtime output from change evidence
  * scheduler, source verification and baseline — locate one isolated scan

Runtime tree (all UNDER .aegis/state, generated, never authoritative config):
    .aegis/state/runs/<run_id>/              private checker root and scan manifest
    .aegis/state/runs/<run_id>/quarantine/   legacy standalone isolation
    .aegis/state/ci/                         CI runtime state
    .aegis/state/aegis-version.lock          install version lock
    .aegis/state/backups/                    upgrade backups
Plus the assessment artifacts (.aegis/assessments) and run evidence (.aegis/evidence).

NOT runtime output (must remain in the change digest): governance config and
records — .aegis/governance, .aegis/policies, .aegis/schema, .aegis/standards,
.aegis/workflows, .aegis/templates, the .aegis/ci workflow TEMPLATE, .aegis/traces
records, and every business source file. Only the generated state subtree is excluded.

Dependency-free (stdlib only) so install/doctor paths can import it without PyYAML.
"""

from __future__ import annotations

import re
from pathlib import Path, PureWindowsPath
from typing import Any, Union

# Generated runtime-output prefixes (relative to the project root, POSIX form).
# A path equal to a base or nested under it is engine output.
RUNTIME_OUTPUT_BASES = (
    ".aegis/assessments",
    ".aegis/evidence",
    ".aegis/state",
)

# Canonical runtime locations (single authority; consumers build paths from these).
STATE_ROOT = ".aegis/state"
RUNS_ROOT = ".aegis/state/runs"
CI_STATE_ROOT = ".aegis/state/ci"
LOCK_RELPATH = ".aegis/state/aegis-version.lock"
BACKUPS_ROOT = ".aegis/state/backups"
EVIDENCE_ROOT = ".aegis/evidence"
BASELINE_LOCK = f"{STATE_ROOT}/baseline-apply.lock"
BASELINE_RECEIPTS = f"{RUNS_ROOT}/baseline-apply"
BASELINE_BACKUPS = f"{BACKUPS_ROOT}/baseline"

# Pure-runtime directories safe to gitignore, relative to .aegis/ (the .gitignore
# lives inside .aegis/). assessments/ is the authoritative baseline/exceptions home
# and stays tracked; only generated state/evidence exhaust is ignored (WP-04).
GITIGNORE_RUNTIME_ENTRIES = ("state/", "evidence/")


def _norm(path: Union[str, Path]) -> str:
    return str(path).replace("\\", "/")


def is_runtime_output(path: Union[str, Path]) -> bool:
    """True when ``path`` is AEGIS's own generated runtime output (not change-under-review)."""
    p = _norm(path)
    return any(p == base or p.startswith(base + "/") for base in RUNTIME_OUTPUT_BASES)


def formal_baseline_path(config: Any) -> Path:
    return config.project_root / (config.governance.baseline_path or
                                  ".aegis/assessments/architecture/baseline.yaml")


def validate_export_path(config: Any, path: Path) -> None:
    """An ordinary export must never replace protected publication state."""
    target = path.resolve()
    root = config.project_root.resolve()
    if (target == formal_baseline_path(config).resolve() or target == root / BASELINE_LOCK
            or target.is_relative_to(root / BASELINE_BACKUPS)
            or target.is_relative_to(root / BASELINE_RECEIPTS)):
        raise ValueError("reserved baseline publication path")


def validate_report_path(config: Any, path: Path) -> None:
    """Generic reports cannot replace configuration, scan records or publication state."""
    validate_export_path(config, path)
    target = path.resolve()
    if target == config.config_file.resolve() or any(
            target.is_relative_to(root.resolve() / RUNS_ROOT)
            for root in (config.project_root, config.artifact_root)):
        raise ValueError("reserved governance path")


def valid_component(value: str) -> bool:
    """A single portable identifier for run and baseline state paths."""
    return (isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}", value) is not None
            and not value.endswith(".") and not PureWindowsPath(value).is_reserved())


def run_directory(runtime_root: Union[str, Path], run_id: str) -> Path:
    """One portable path component. Never follow a run or state link into another tree."""
    if not valid_component(run_id):
        raise ValueError("invalid scan run identifier")
    root = Path(runtime_root)
    directory = root / RUNS_ROOT / run_id
    if directory.resolve() != root.resolve() / RUNS_ROOT / run_id:
        raise ValueError("redirected scan directory")
    return directory


def quarantine_dir(project_root: Union[str, Path], run_id: str) -> Path:
    """Directory isolating the prior-run artifact for ``run_id`` (preserved, never deleted)."""
    return run_directory(project_root, run_id) / "quarantine"


def runtime_dir(project_root: Union[str, Path], relpath: str) -> Path:
    """Resolve a canonical runtime relpath (e.g. CI_STATE_ROOT) under ``project_root``."""
    return Path(project_root) / relpath
