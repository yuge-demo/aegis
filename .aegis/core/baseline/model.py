"""Project-aware Baseline Snapshot model (AEGIS P2-E.2, task §3).

A BaselineSnapshot is the FORMAL, project-scoped historical record of governance
findings. It is deliberately separate from a single scan:

  * Metadata        — format / schema_version / project_id / baseline_id /
                      baseline_revision / created_at / source_commit / digests /
                      aegis_version.
  * ScanProvenance  — the scan context the baseline was accepted from (scan_id,
                      working_tree_fingerprint, checker_versions / execution_status,
                      scan_scope, profiles, module_coverage, artifact_digests).
  * Findings        — currently-accepted findings (canonical identity + lifecycle
                      timestamps first_seen / last_seen + semantic evidence digest).
  * finding_history — RESOLVED findings retained so REOPENED can be detected.
  * History         — revision chain (parent_digest / approved_at / approved_by /
                      approval_reason / change_summary).

Approved constraints honoured here:
  * Identity is separate from Lifecycle (constraint 1): a SnapshotFinding carries
    identity + evidence + acceptance timestamps, but the NEW/EXISTING/MODIFIED/
    RESOLVED/REOPENED transition is computed by the Compare Engine (lifecycle.py),
    never stored as a mutable scan state on the formal baseline.
  * Current scan state != formal baseline acceptance state (task §3/§9): the
    snapshot records what was APPROVED; a scan finding RESOLVED does not by itself
    delete a finding from the formal baseline (that needs P2-E.3 approval).
  * Baseline and Exception are independent (constraint 3): no exception field
    drives baseline logic here.

All models are frozen + deep-immutable (reuse core.models.deep_freeze) and expose
to_dict() producing an independent, JSON-serializable plain copy. This module is
additive: it does not modify the four checkers, afid1, the project schema, the
loader/validator/models, gate-check, or any existing baseline data (task §12).
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields, is_dataclass
from typing import Any, Mapping, Optional

from ..models import deep_freeze, thaw, _freeze_container_fields
from ..finding.model import IDENTITY_VERSION

# Authoritative baseline format identity (AD-8: YAML is the only authoritative format).
BASELINE_FORMAT = "aegis-baseline"
BASELINE_SCHEMA_VERSION = 1
# The legacy combined arch+asset baseline format. Recognized and flagged ONLY;
# never auto-migrated in P2-E.2 (task §5; migration is P2-E.3).
LEGACY_BASELINE_VERSION = "0.3.0-draft"
AEGIS_VERSION = "2.0.0"

# Lifecycle transition labels (task §7). These are SCAN comparison states, computed
# by the Compare Engine — distinct from formal baseline acceptance.
TRANSITION_NEW = "NEW"
TRANSITION_EXISTING = "EXISTING"
TRANSITION_MODIFIED = "MODIFIED"
TRANSITION_RESOLVED = "RESOLVED"
TRANSITION_REOPENED = "REOPENED"
TRANSITION_UNKNOWN = "UNKNOWN"                # identity not reliably matchable
TRANSITION_NOT_COMPARABLE = "NOT_COMPARABLE"  # scope/provenance cannot confirm

# Scan / comparison completeness states.
SCAN_COMPLETE = "COMPLETE"
SCAN_INCOMPLETE = "INCOMPLETE_PROVENANCE"
SCAN_NOT_COMPARABLE = "NOT_COMPARABLE"

# Formal baseline acceptance is NEVER changed by a read-only compare (task §9).
ACCEPTANCE_READ_ONLY = "READ_ONLY_NO_ACCEPTANCE"


def _plain(value: Any) -> Any:
    """Recursively convert frozen dataclasses + frozen containers into plain,
    independently-mutable, JSON-serializable data (mirrors finding.model._plain).
    Every container is rebuilt fresh so mutating the result cannot affect a model.
    """
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: _plain(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, Mapping):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return [_plain(v) for v in sorted(value, key=repr)]
    return thaw(value)


@dataclass(frozen=True)
class BaselineMetadata:
    format: str
    schema_version: int
    project_id: str
    project_name: str
    baseline_id: str
    baseline_revision: int
    created_at: str
    source_commit: Optional[str]
    config_digest: Optional[str]
    ruleset_digest: Optional[str]
    aegis_version: str

    def to_dict(self) -> dict:
        return _plain(self)


@dataclass(frozen=True)
class ScanProvenance:
    scan_id: Optional[str]
    scan_timestamp: Optional[str]
    source_commit: Optional[str]
    working_tree_fingerprint: Optional[str]
    checker_versions: Any                 # mapping checker_id -> version
    checker_execution_status: Any         # mapping checker_id -> execution_status
    scan_scope: Optional[str]
    profiles: tuple                       # enabled profiles for the accepted scan
    module_coverage: tuple                # module_ids covered by the accepted scan
    artifact_digests: Any                 # mapping checker_id -> artifact digest

    def __post_init__(self) -> None:
        _freeze_container_fields(self)

    def to_dict(self) -> dict:
        return _plain(self)


@dataclass(frozen=True)
class SnapshotFinding:
    """One formally-accepted finding. Identity fields mirror canonical identity;
    first_seen / last_seen are acceptance lifecycle timestamps. semantic_anchor is
    the checker-specific structured anchor (free-form, frozen). No scan transition
    is stored here (identity vs lifecycle separation)."""
    finding_id: Optional[str]             # None for AMBIGUOUS/UNKNOWN (no auto-match)
    identity_version: str
    identity_quality: str
    checker_id: str
    rule_id: Optional[str]
    finding_kind: str
    module_id: Optional[str]
    file: Optional[str]                   # project-relative POSIX path (never machine abs)
    semantic_anchor: Any
    severity: Optional[str]
    classification: Optional[str]
    first_seen: Optional[str]
    last_seen: Optional[str]
    evidence_digest: Optional[str]
    evidence_status: str
    target_entity: Optional[str] = None
    operation: Optional[str] = None
    profile: Optional[str] = None
    relocation_fingerprint: Optional[str] = None

    def __post_init__(self) -> None:
        _freeze_container_fields(self)

    def to_dict(self) -> dict:
        return _plain(self)


@dataclass(frozen=True)
class FindingHistoryEntry:
    """A previously-RESOLVED finding retained to support REOPENED detection (task §3).
    Resolved history MUST be preserved; deleting it would make REOPENED invisible."""
    finding_id: str
    identity_version: str
    identity_quality: str
    checker_id: str
    rule_id: Optional[str]
    finding_kind: str
    module_id: Optional[str]
    file: Optional[str]
    semantic_anchor: Any
    severity: Optional[str]
    classification: Optional[str]
    evidence_digest: Optional[str]
    evidence_status: str
    first_seen: Optional[str]
    last_seen: Optional[str]
    resolved_at: Optional[str]
    resolved_revision: Optional[int]
    profile: Optional[str] = None
    relocation_fingerprint: Optional[str] = None

    def __post_init__(self) -> None:
        _freeze_container_fields(self)

    def to_dict(self) -> dict:
        return _plain(self)


@dataclass(frozen=True)
class BaselineHistory:
    baseline_revision: int
    parent_digest: Optional[str]          # content_digest of the parent revision
    approved_at: Optional[str]
    approved_by: Optional[str]
    approval_reason: Optional[str]
    change_summary: Optional[str]

    def to_dict(self) -> dict:
        return _plain(self)


@dataclass(frozen=True)
class BaselineSnapshot:
    metadata: BaselineMetadata
    scan_provenance: ScanProvenance
    findings: tuple                       # tuple[SnapshotFinding, ...]
    finding_history: tuple                # tuple[FindingHistoryEntry, ...]
    history: BaselineHistory
    content_digest: Optional[str] = None  # integrity digest over the body (excl. itself)

    def __post_init__(self) -> None:
        _freeze_container_fields(self)

    @property
    def project_id(self) -> str:
        return self.metadata.project_id

    def finding_by_id(self, finding_id: str) -> Optional[SnapshotFinding]:
        for f in self.findings:
            if f.finding_id == finding_id:
                return f
        return None

    def history_by_id(self, finding_id: str) -> Optional[FindingHistoryEntry]:
        for h in self.finding_history:
            if h.finding_id == finding_id:
                return h
        return None

    def to_dict(self) -> dict:
        return _plain(self)


@dataclass(frozen=True)
class BaselineIssue:
    """One structured baseline load/validation problem. Reuses the config issue
    shape (category/code/field/message) so downstream consumers key off codes."""
    category: str
    code: str
    field: str
    message: str

    def to_dict(self) -> dict:
        return _plain(self)


@dataclass(frozen=True)
class BaselineLoadResult:
    """Outcome of load_baseline. ok == True only when a valid snapshot was built
    AND zero issues were found. Missing/empty/corrupt/legacy/incompatible/mismatch
    each yield a DISTINCT status — never a silent empty success, never PASS (task §5)."""
    status: str
    snapshot: Optional[BaselineSnapshot]
    issues: tuple                         # tuple[BaselineIssue, ...]
    legacy: bool = False                  # LEGACY_REQUIRES_MIGRATION flag

    @property
    def ok(self) -> bool:
        return self.status == LOAD_OK and self.snapshot is not None and not self.issues

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "ok": self.ok,
            "legacy": self.legacy,
            "snapshot": self.snapshot.to_dict() if self.snapshot else None,
            "issues": [i.to_dict() for i in self.issues],
        }


# Load status codes (distinct structured results, task §5).
LOAD_OK = "OK"
LOAD_MISSING = "MISSING"
LOAD_EMPTY = "EMPTY"
LOAD_CORRUPT = "CORRUPT"
LOAD_DUPLICATE_KEY = "DUPLICATE_KEY"
LOAD_PYTHON_TAG = "PYTHON_TAG_REJECTED"
LOAD_RECURSIVE_ALIAS = "RECURSIVE_ALIAS"
LOAD_INCOMPATIBLE_VERSION = "INCOMPATIBLE_VERSION"
LOAD_LEGACY = "LEGACY_REQUIRES_MIGRATION"
LOAD_PROJECT_MISMATCH = "PROJECT_MISMATCH"
LOAD_INVALID_STRUCTURE = "INVALID_STRUCTURE"
LOAD_DIGEST_MISMATCH = "DIGEST_MISMATCH"
LOAD_DIGEST_MISSING = "DIGEST_MISSING"
LOAD_DIGEST_MALFORMED = "DIGEST_MALFORMED"
LOAD_PATH_ESCAPE = "PATH_ESCAPE"
LOAD_READ_ERROR = "READ_ERROR"
