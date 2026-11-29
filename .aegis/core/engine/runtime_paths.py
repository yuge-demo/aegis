"""WP-03 — Runtime Path Registry (single authority for AEGIS's OWN runtime output).

AEGIS generates artifacts while it governs a project. Those generated files are
NOT part of the change under review: if they entered the change digest, every run
would mutate the digest and no externally-issued approval could ever bind
(R1-B-02), and a clean LOW change would be mis-graded by its own exhaust.

This module is the ONE place that defines where runtime output lives and which
path prefixes are engine output. Consumers:
  * core.engine.risk._is_engine_output  — exclude runtime output from change evidence
  * core.engine.artifact.quarantine_artifact — isolate the prior artifact under state/runs

Runtime tree (all UNDER .aegis/state, generated, never authoritative config):
    .aegis/state/runs/<run_id>/quarantine/   prior-run artifacts (preserved, not deleted)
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

from pathlib import Path
from typing import Union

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


def quarantine_dir(project_root: Union[str, Path], run_id: str) -> Path:
    """Directory isolating the prior-run artifact for ``run_id`` (preserved, never deleted)."""
    return Path(project_root) / RUNS_ROOT / run_id / "quarantine"


def runtime_dir(project_root: Union[str, Path], relpath: str) -> Path:
    """Resolve a canonical runtime relpath (e.g. CI_STATE_ROOT) under ``project_root``."""
    return Path(project_root) / relpath
