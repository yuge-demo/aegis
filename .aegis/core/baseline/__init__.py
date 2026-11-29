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
# WP-02 (P2-E.3): approval-gated PROPOSE -> REVIEW -> APPROVE -> APPLY lifecycle.
# Additive only — the read-only Compare Engine + snapshot models above are unchanged.
from . import proposal
from .proposal import (
    PROPOSAL_FORMAT, PROPOSAL_SCHEMA_VERSION,
    PROPOSAL_LOAD_OK, PROPOSAL_LOAD_MISSING, PROPOSAL_LOAD_EMPTY, PROPOSAL_LOAD_CORRUPT,
    PROPOSAL_LOAD_DIGEST_MISMATCH, PROPOSAL_LOAD_PROJECT_MISMATCH, PROPOSAL_LOAD_INVALID_STRUCTURE,
    STATE_PROPOSED, STATE_REVIEWED, STATE_APPROVED, STATE_APPLIED, STATE_REJECTED,
    BASELINE_NOT_INITIALIZED, BASELINE_UNAPPROVED_PENDING, BASELINE_FORMAL,
    BASELINE_CORRUPT_OR_MISMATCHED, BASELINE_LEGACY_REQUIRES_MIGRATION,
    BASELINE_DISABLED, BASELINE_NOT_COMPARABLE,
    VIEW_EXPANDED, VIEW_UNCHANGED, BASELINE_APPROVAL_ACTION,
    ProposalFinding, ReviewAdjustment, BaselineProposal, ProposalLoadResult, ApplyResult,
    build_proposal, compute_proposal_digest, finalize_proposal,
    proposal_to_yaml, proposal_from_dict, save_proposal, load_proposal,
    proposal_finding_from_canonical, proposal_from_snapshot,
    submit_review, reject_proposal, adjust_proposal, review_categorize,
    baseline_requirement, approve_proposal, apply_proposal, mark_applied,
    list_baseline_versions, rollback_baseline, legacy_migration_review,
    transition_view, comparison_view,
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
    "proposal",
    "PROPOSAL_FORMAT", "PROPOSAL_SCHEMA_VERSION",
    "PROPOSAL_LOAD_OK", "PROPOSAL_LOAD_MISSING", "PROPOSAL_LOAD_EMPTY", "PROPOSAL_LOAD_CORRUPT",
    "PROPOSAL_LOAD_DIGEST_MISMATCH", "PROPOSAL_LOAD_PROJECT_MISMATCH", "PROPOSAL_LOAD_INVALID_STRUCTURE",
    "STATE_PROPOSED", "STATE_REVIEWED", "STATE_APPROVED", "STATE_APPLIED", "STATE_REJECTED",
    "BASELINE_NOT_INITIALIZED", "BASELINE_UNAPPROVED_PENDING", "BASELINE_FORMAL",
    "BASELINE_CORRUPT_OR_MISMATCHED", "BASELINE_LEGACY_REQUIRES_MIGRATION",
    "BASELINE_DISABLED", "BASELINE_NOT_COMPARABLE",
    "VIEW_EXPANDED", "VIEW_UNCHANGED", "BASELINE_APPROVAL_ACTION",
    "ProposalFinding", "ReviewAdjustment", "BaselineProposal", "ProposalLoadResult", "ApplyResult",
    "build_proposal", "compute_proposal_digest", "finalize_proposal",
    "proposal_to_yaml", "proposal_from_dict", "save_proposal", "load_proposal",
    "proposal_finding_from_canonical", "proposal_from_snapshot",
    "submit_review", "reject_proposal", "adjust_proposal", "review_categorize",
    "baseline_requirement", "approve_proposal", "apply_proposal", "mark_applied",
    "list_baseline_versions", "rollback_baseline", "legacy_migration_review",
    "transition_view", "comparison_view",
]