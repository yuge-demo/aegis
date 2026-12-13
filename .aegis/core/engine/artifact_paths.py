"""Single authoritative Checker Artifact Contract path map (WP-01).

One source of truth for WHERE each checker writes its artifact. Consumed by:
  * the registry (scheduler verification within the reserved run directory),
  * the production checker scripts (their ARTIFACT_RELPATH write target),
  * the finding normalizer / baseline consumers (read path).

No checker may carry two independent authoritative paths: the registry path and
the script write path are the SAME string, sourced from this map. The values are
the REAL production write paths (e.g. arch -> phase2.1-scan.json), correcting the
former registry mis-declarations (arch-scan.json / assets/asset-scan.json /
health/health-scan.json) that never matched any production output and caused
ARTIFACT_MISSING -> BLOCKED on the real Java + MyBatis main chain.

Every path is rooted at ``.aegis/assessments/`` relative to the checker's runtime
root. The engine qualifies these names with the run directory for external
consumers. The legacy mis-declared paths in LEGACY_DECLARED_RELPATHS are for
recognition only and never used as fallback evidence.
"""

from __future__ import annotations

from pathlib import PurePosixPath
from typing import Dict

ASSESSMENTS_ROOT = ".aegis/assessments"
LEGACY_ASSET_RELPATH = f"{ASSESSMENTS_ROOT}/architecture/p3a-scan.json"

# checker_id -> canonical artifact relpath (the REAL production write path).
ARTIFACT_RELPATHS: Dict[str, str] = {
    "arch": ".aegis/assessments/architecture/phase2.1-scan.json",
    "mapper": ".aegis/assessments/architecture/p3c-scan.json",
    "asset": ".aegis/assessments/architecture/phase3-asset-gate.json",
    "health": ".aegis/assessments/architecture/phase4-health-gate.json",
    "arch_role": ".aegis/assessments/architecture/architecture-scan.json",
    "business": ".aegis/assessments/business/business-scan.json",
    "contract": ".aegis/assessments/contract/contract-scan.json",
    "quality": ".aegis/assessments/quality/quality-scan.json",
    "debt": ".aegis/assessments/debt/debt-scan.json",
    "security": ".aegis/assessments/security/security-scan.json",
    "behavior": ".aegis/assessments/behavior/exception-scan.json",
}

# Former registry declarations that never matched production output (WP-01).
# Recognition only — never an authoritative read path.
LEGACY_DECLARED_RELPATHS: Dict[str, str] = {
    "arch": ".aegis/assessments/architecture/arch-scan.json",
    "asset": ".aegis/assessments/assets/asset-scan.json",
    "health": ".aegis/assessments/health/health-scan.json",
}


def artifact_relpath(checker_id: str) -> str:
    """Canonical artifact relpath for a checker (KeyError if unknown)."""
    return ARTIFACT_RELPATHS[checker_id]


def validate_relpath(relpath: str) -> str:
    """Normalize + containment-check an artifact relpath; reject traversal.

    Returns the normalized posix relpath. Raises ValueError when the path is
    empty, absolute, contains ``..``, or escapes ``.aegis/assessments/``.
    """
    if not relpath or not isinstance(relpath, str):
        raise ValueError("artifact relpath must be a non-empty string")
    p = PurePosixPath(relpath.replace("\\", "/"))
    if p.is_absolute() or ".." in p.parts:
        raise ValueError(f"artifact relpath escapes containment: {relpath!r}")
    root = PurePosixPath(ASSESSMENTS_ROOT)
    if p != root and root not in p.parents:
        raise ValueError(
            f"artifact relpath not under {ASSESSMENTS_ROOT}: {relpath!r}")
    return p.as_posix()
