"""Canonical Finding model for AEGIS P2-E.1 (Finding Normalization & Stable Identity).

A single, checker-agnostic representation of one governance finding, produced by
the four adapters behind a unified normalizer. The model is deliberately split
into five concerns so that *identity* never leaks into *lifecycle* or *evidence*
(approved supplementary constraint 1: Finding Identity is separate from Lifecycle):

    Identity        finding_id / identity_version / identity_quality / logical_key
    Classification  rule_id / finding_kind / classification / severity / operation
    Location        file / language / symbol / method / sql_id / line / column
    Evidence        evidence_digest / evidence_status / evidence (semantic, not file hash)
    Provenance      scan_id / source_commit / checker_version / artifact_digest ...

Design rules honoured here (task card §3):
  * ``rule_id`` MAY be empty. Health / Asset non-rule findings never invent an
    EQ/UER number; they are distinguished by ``finding_kind`` / ``source_code``.
  * Classification and Severity are separate fields. ``tier`` (health),
    ``operation`` (READ/WRITE/UNKNOWN) and ``classification`` are NOT collapsed
    into one field.
  * The original finding is preserved verbatim in ``raw`` and any field the
    adapter does not explicitly map is kept in ``extensions`` (lossless, §10/§22).

This module is additive: it does not modify the four checkers, the schema, the
loader/validator/models, gate-check, or any existing baseline data (task §12).
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields, is_dataclass
from typing import Any, Mapping, Optional

from ..models import deep_freeze, thaw, _freeze_container_fields

# Bumped only when the identity algorithm itself changes (task §4.2).
IDENTITY_VERSION = "aegis-finding-id/1"

# Identity quality grades (task §8).
QUALITY_EXACT = "EXACT"          # complete fields + reliable semantic anchor
QUALITY_DERIVED = "DERIVED"      # explainable derivation, stable ID, basis recorded
QUALITY_AMBIGUOUS = "AMBIGUOUS"  # several possible identity objects; no auto-match
QUALITY_UNKNOWN = "UNKNOWN"      # no reliable identity information

# Evidence status (task §6).
EVIDENCE_KNOWN = "KNOWN"
EVIDENCE_UNKNOWN = "UNKNOWN"

# Provenance completeness (task §11).
PROVENANCE_COMPLETE = "COMPLETE"
PROVENANCE_INCOMPLETE = "INCOMPLETE"

# Normalization outcomes (task §10/§11).
NORM_OK = "OK"
NORM_UNKNOWN = "NORMALIZATION_UNKNOWN"
NORM_COLLISION = "IDENTITY_COLLISION"
NORM_ERROR = "NORMALIZATION_ERROR"

CHECKER_ARCH = "arch"
CHECKER_MAPPER = "mapper"
CHECKER_HEALTH = "health"
CHECKER_ASSET = "asset"
CHECKER_IDS = (CHECKER_ARCH, CHECKER_MAPPER, CHECKER_HEALTH, CHECKER_ASSET)


@dataclass(frozen=True)
class FindingIdentity:
    finding_id: Optional[str]            # None for AMBIGUOUS / UNKNOWN (no auto-match)
    identity_version: str
    identity_quality: str
    logical_key: Any                     # frozen ordered mapping of identity components
    checker_id: str
    project_id: str
    derivation_basis: Optional[str] = None   # why DERIVED, when applicable

    def __post_init__(self) -> None:
        # F-55: logical_key (incl. nested semantic_anchor) is recursively frozen;
        # a frozen model can never be mutated through an inner container.
        _freeze_container_fields(self)

    def to_dict(self) -> dict:
        return _plain(self)


@dataclass(frozen=True)
class FindingClassification:
    rule_id: Optional[str]               # may be None (health / asset non-rule)
    finding_kind: str                    # stable kind enum, distinguishes non-rule findings
    classification: Optional[str]        # checker classification, verbatim
    severity: Optional[str]              # separate from classification / operation / tier
    module_id: Optional[str] = None
    target_module: Optional[str] = None
    operation: Optional[str] = None      # READ / WRITE / UNKNOWN — never merged into class
    tier: Optional[str] = None           # health tier (REVIEW / INFO / BLOCK)
    source_code: Optional[str] = None    # structural warning code, when no rule_id


@dataclass(frozen=True)
class FindingLocation:
    file: Optional[str]                  # project-relative POSIX path
    language: Optional[str] = None
    symbol: Optional[str] = None         # class / target symbol
    method: Optional[str] = None
    sql_id: Optional[str] = None
    line: Optional[int] = None           # display only — NEVER part of identity
    column: Optional[int] = None         # display only — NEVER part of identity


@dataclass(frozen=True)
class FindingEvidence:
    evidence_digest: Optional[str]       # semantic-evidence SHA-256; None when UNKNOWN
    evidence_status: str
    evidence: Any                        # normalized semantic evidence (frozen)
    source_finding_id: Optional[str] = None   # checker-native id, if any
    source_artifact: Optional[str] = None     # artifact relpath / label

    def __post_init__(self) -> None:
        _freeze_container_fields(self)        # F-55: evidence list/dict deep-frozen

    def to_dict(self) -> dict:
        return _plain(self)


@dataclass(frozen=True)
class FindingProvenance:
    project_id: str
    scan_id: Optional[str]               # only when actually present; never fabricated
    source_commit: Optional[str]         # only when actually present; never fabricated
    checker_version: Optional[str]
    artifact_digest: Optional[str]       # digest of the raw artifact (provenance, not identity)
    artifact_timestamp: Optional[str]
    execution_status: Optional[str]
    coverage_complete: Optional[bool]
    provenance_status: str               # COMPLETE / INCOMPLETE
    normalization_status: str

    def to_dict(self) -> dict:
        return _plain(self)


@dataclass(frozen=True)
class CanonicalFinding:
    identity: FindingIdentity
    classification: FindingClassification
    location: FindingLocation
    evidence: FindingEvidence
    provenance: FindingProvenance
    relocation_fingerprint: Optional[str]    # MOVED-candidate aid; NOT a finding_id (§7)
    raw: Any = field(default_factory=dict)   # original finding, verbatim (lossless)
    extensions: Any = field(default_factory=dict)  # unmapped original fields (lossless)

    def __post_init__(self) -> None:
        _freeze_container_fields(self)        # F-55: raw / extensions deep-frozen

    # -- convenience accessors (read-only) ---------------------------------
    @property
    def finding_id(self) -> Optional[str]:
        return self.identity.finding_id

    @property
    def identity_quality(self) -> str:
        return self.identity.identity_quality

    @property
    def checker_id(self) -> str:
        return self.identity.checker_id

    @property
    def finding_kind(self) -> str:
        return self.classification.finding_kind

    def to_dict(self) -> dict:
        """Plain, JSON-serializable, independently-mutable projection (F-55).

        Identity stays separate from lifecycle: no NEW/RESOLVED state is computed
        here (that is P2-E.2). Mutating the returned dict never affects the model.
        """
        return _plain(self)


def freeze_mapping(value: Mapping) -> Any:
    """Freeze an arbitrary nested mapping for storage inside a frozen dataclass."""
    return deep_freeze(dict(value))


def _plain(value: Any) -> Any:
    """Recursively convert frozen dataclasses + frozen containers into plain,
    independently-mutable, JSON-serializable data (F-55).

    Every container is rebuilt fresh, so mutating the returned structure can never
    affect the frozen model. Dataclass instances become dicts; MappingProxyType
    becomes dict; tuple becomes list; frozenset becomes a deterministic list.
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
class CollisionRecord:
    """One semantic identity collision (task §9). The competing raw findings are
    retained; affected identities are downgraded to AMBIGUOUS, never merged."""
    logical_key: Any
    finding_id_attempted: Optional[str]
    collision_type: str                  # SEMANTIC_ANCHOR_COLLISION | SHA256_COLLISION
    members: Any                         # frozen tuple of the competing raw findings
    checker_id: str
    project_id: str

    def __post_init__(self) -> None:
        _freeze_container_fields(self)        # F-55: logical_key / members deep-frozen

    def to_dict(self) -> dict:
        return _plain(self)


@dataclass(frozen=True)
class UnknownRecord:
    """A finding the adapter could not recognize / anchor (NORMALIZATION_UNKNOWN).
    The raw payload is preserved so it is never silently dropped (task §10/§18)."""
    checker_id: str
    project_id: str
    reason: str
    source_code: Optional[str]
    raw: Any

    def __post_init__(self) -> None:
        _freeze_container_fields(self)        # F-55: raw payload deep-frozen, lossless

    def to_dict(self) -> dict:
        return _plain(self)


@dataclass(frozen=True)
class NormalizationError:
    """Structured error for a malformed artifact / missing required field (§19)."""
    checker_id: str
    code: str
    detail: str

    def to_dict(self) -> dict:
        return _plain(self)


@dataclass(frozen=True)
class NormalizationResult:
    checker_id: str
    project_id: str
    findings: tuple                      # tuple[CanonicalFinding, ...]
    collisions: tuple                    # tuple[CollisionRecord, ...]
    unknowns: tuple                      # tuple[UnknownRecord, ...]
    errors: tuple                        # tuple[NormalizationError, ...]
    provenance: FindingProvenance
    normalization_status: str            # OK / NORMALIZATION_UNKNOWN / IDENTITY_COLLISION / ERROR

    # -- F-57: precise status semantics ------------------------------------
    # Relationships (defined, not ambiguous):
    #   has_errors / has_unknowns / has_collisions  — independent presence flags.
    #   is_successful = (status == OK) ∧ ¬has_errors ∧ ¬has_unknowns ∧ ¬has_collisions.
    #       UNKNOWN ≠ success; COLLISION ≠ success; a structural error ≠ success.
    #   is_complete   = is_successful ∧ (provenance_status == COMPLETE).
    #       INCOMPLETE provenance never masquerades as complete success.
    #   ok            = is_successful  (kept for compatibility, now precise: it means
    #       normalization fully succeeded, NOT merely "no fatal error").
    #   is_complete ⇒ is_successful ⇒ (status == OK).
    @property
    def has_errors(self) -> bool:
        return bool(self.errors)

    @property
    def has_unknowns(self) -> bool:
        return bool(self.unknowns)

    @property
    def has_collisions(self) -> bool:
        return bool(self.collisions)

    @property
    def is_successful(self) -> bool:
        return (self.normalization_status == NORM_OK
                and not self.has_errors
                and not self.has_unknowns
                and not self.has_collisions)

    @property
    def is_complete(self) -> bool:
        return self.is_successful and self.provenance.provenance_status == PROVENANCE_COMPLETE

    @property
    def ok(self) -> bool:
        # F-57: precise meaning — full normalization success (no error/unknown/
        # collision). Complete success INCLUDING provenance is ``is_complete``.
        return self.is_successful

    def to_dict(self) -> dict:
        data = _plain(self)
        data.update({
            "has_errors": self.has_errors,
            "has_unknowns": self.has_unknowns,
            "has_collisions": self.has_collisions,
            "is_successful": self.is_successful,
            "is_complete": self.is_complete,
            "ok": self.ok,
        })
        return data
