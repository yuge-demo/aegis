"""AEGIS canonical Finding identity package (P2-E.1).

Additive, project-aware finding normalization for the four checkers. Public API:

    from core.finding import normalize_artifact, normalize_artifacts
    result = normalize_artifact("arch", artifact, project_id="my-project")
    for f in result.findings:
        f.finding_id, f.identity_quality, f.evidence.evidence_digest

Identity is separate from lifecycle and evidence (approved constraint 1). No
lifecycle state, baseline file, or gate behavior is produced here (task §12).
"""

from __future__ import annotations

from .model import (
    IDENTITY_VERSION,
    QUALITY_EXACT, QUALITY_DERIVED, QUALITY_AMBIGUOUS, QUALITY_UNKNOWN,
    EVIDENCE_KNOWN, EVIDENCE_UNKNOWN,
    PROVENANCE_COMPLETE, PROVENANCE_INCOMPLETE,
    NORM_OK, NORM_UNKNOWN, NORM_COLLISION, NORM_ERROR,
    CHECKER_ARCH, CHECKER_MAPPER, CHECKER_HEALTH, CHECKER_ASSET, CHECKER_IDS,
    FindingIdentity, FindingClassification, FindingLocation, FindingEvidence,
    FindingProvenance, CanonicalFinding, CollisionRecord, UnknownRecord,
    NormalizationError, NormalizationResult,
)
from .identity import (
    IDENTITY_COMPONENTS,
    nfc, normalize_rel_path, canonical_json, build_logical_key,
    finding_id_from_logical_key, relocation_fingerprint_from_logical_key,
    assign_identity, resolve_collisions, relocation_candidates,
)
from .evidence import (
    normalize_evidence_text, normalize_evidence, evidence_digest,
    has_reliable_evidence, evidence_status_for,
)
from .adapters import ADAPTERS, adapt_arch, adapt_mapper, adapt_health, adapt_asset
from .normalizer import normalize_artifact, normalize_artifacts, build_provenance
from . import compat

__all__ = [
    "IDENTITY_VERSION",
    "QUALITY_EXACT", "QUALITY_DERIVED", "QUALITY_AMBIGUOUS", "QUALITY_UNKNOWN",
    "EVIDENCE_KNOWN", "EVIDENCE_UNKNOWN",
    "PROVENANCE_COMPLETE", "PROVENANCE_INCOMPLETE",
    "NORM_OK", "NORM_UNKNOWN", "NORM_COLLISION", "NORM_ERROR",
    "CHECKER_ARCH", "CHECKER_MAPPER", "CHECKER_HEALTH", "CHECKER_ASSET", "CHECKER_IDS",
    "FindingIdentity", "FindingClassification", "FindingLocation", "FindingEvidence",
    "FindingProvenance", "CanonicalFinding", "CollisionRecord", "UnknownRecord",
    "NormalizationError", "NormalizationResult",
    "IDENTITY_COMPONENTS",
    "nfc", "normalize_rel_path", "canonical_json", "build_logical_key",
    "finding_id_from_logical_key", "relocation_fingerprint_from_logical_key",
    "assign_identity", "resolve_collisions", "relocation_candidates",
    "normalize_evidence_text", "normalize_evidence", "evidence_digest",
    "has_reliable_evidence", "evidence_status_for",
    "ADAPTERS", "adapt_arch", "adapt_mapper", "adapt_health", "adapt_asset",
    "normalize_artifact", "normalize_artifacts", "build_provenance",
    "compat",
]
