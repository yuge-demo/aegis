"""Project-aware Baseline Snapshot & Lifecycle (AEGIS P2-E.2).

Public API for the formal baseline subsystem. Identity (core.finding) is separate
from Lifecycle (this package). The four checkers, afid1, the project schema, the
loader/validator/models and gate-check are NOT modified by this package (task §12).

Submodules:
  model      — frozen Snapshot / Metadata / ScanProvenance / Finding / History models
  schema     — baseline YAML structural validation (single structure owner)
  io         — safe YAML load (reuses core.loader hardening) + integrity + serialize
  freshness  — unified ScanBundle / ScanManifest trust + completeness validation
  lifecycle  — read-only Compare Engine + the conjunctive RESOLVED guards
  provenance — AD-10 deterministic local config/ruleset digests + AD-09 new-baseline seal
"""

from .model import (
    BASELINE_FORMAT, BASELINE_SCHEMA_VERSION, LEGACY_BASELINE_VERSION, AEGIS_VERSION,
    TRANSITION_NEW, TRANSITION_EXISTING, TRANSITION_MODIFIED, TRANSITION_RESOLVED,
    TRANSITION_REOPENED, TRANSITION_UNKNOWN, TRANSITION_NOT_COMPARABLE,
    SCAN_COMPLETE, SCAN_INCOMPLETE, SCAN_NOT_COMPARABLE, ACCEPTANCE_READ_ONLY,
    BaselineMetadata, ScanProvenance, SnapshotFinding, FindingHistoryEntry,
    BaselineHistory, BaselineSnapshot, BaselineIssue, BaselineLoadResult,
    LOAD_OK, LOAD_MISSING, LOAD_EMPTY, LOAD_CORRUPT, LOAD_DUPLICATE_KEY,
    LOAD_PYTHON_TAG, LOAD_RECURSIVE_ALIAS, LOAD_INCOMPATIBLE_VERSION, LOAD_LEGACY,
    LOAD_PROJECT_MISMATCH, LOAD_INVALID_STRUCTURE, LOAD_DIGEST_MISMATCH,
    LOAD_DIGEST_MISSING, LOAD_DIGEST_MALFORMED,
    LOAD_PATH_ESCAPE, LOAD_READ_ERROR,
)
from .schema import validate_baseline_structure
from .io import (
    load_baseline, compute_content_digest, finalize_snapshot, snapshot_to_yaml,
    snapshot_finding_from_canonical,
)
from .freshness import (
    ScanBundle, FreshnessResult, validate_scan_bundle, COMPLETE_SUCCESS_STATUSES,
    load_scan_bundle,
)
from .lifecycle import (
    compare, FindingTransition, UnresolvedScope, ComparisonResult,
    ACCEPTANCE_PENDING_APPROVAL,
)
from .provenance import (
    compute_config_digest, compute_ruleset_digest, ruleset_files,
    config_digest_payload, seal_new_baseline,
)

__all__ = [
    "BASELINE_FORMAT", "BASELINE_SCHEMA_VERSION", "LEGACY_BASELINE_VERSION", "AEGIS_VERSION",
    "TRANSITION_NEW", "TRANSITION_EXISTING", "TRANSITION_MODIFIED", "TRANSITION_RESOLVED",
    "TRANSITION_REOPENED", "TRANSITION_UNKNOWN", "TRANSITION_NOT_COMPARABLE",
    "SCAN_COMPLETE", "SCAN_INCOMPLETE", "SCAN_NOT_COMPARABLE", "ACCEPTANCE_READ_ONLY",
    "BaselineMetadata", "ScanProvenance", "SnapshotFinding", "FindingHistoryEntry",
    "BaselineHistory", "BaselineSnapshot", "BaselineIssue", "BaselineLoadResult",
    "LOAD_OK", "LOAD_MISSING", "LOAD_EMPTY", "LOAD_CORRUPT", "LOAD_DUPLICATE_KEY",
    "LOAD_PYTHON_TAG", "LOAD_RECURSIVE_ALIAS", "LOAD_INCOMPATIBLE_VERSION", "LOAD_LEGACY",
    "LOAD_PROJECT_MISMATCH", "LOAD_INVALID_STRUCTURE", "LOAD_DIGEST_MISMATCH",
    "LOAD_DIGEST_MISSING", "LOAD_DIGEST_MALFORMED",
    "LOAD_PATH_ESCAPE", "LOAD_READ_ERROR",
    "validate_baseline_structure",
    "load_baseline", "compute_content_digest", "finalize_snapshot", "snapshot_to_yaml",
    "snapshot_finding_from_canonical",
    "ScanBundle", "FreshnessResult", "validate_scan_bundle", "COMPLETE_SUCCESS_STATUSES",
    "load_scan_bundle",
    "compare", "FindingTransition", "UnresolvedScope", "ComparisonResult",
    "ACCEPTANCE_PENDING_APPROVAL",
    "compute_config_digest", "compute_ruleset_digest", "ruleset_files",
    "config_digest_payload", "seal_new_baseline",
]