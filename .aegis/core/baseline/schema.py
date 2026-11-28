"""Baseline YAML structural validation (AEGIS P2-E.2, task §5).

This is the SINGLE authoritative owner of the baseline *structure* contract
(EQ-05). It is distinct from the project-config schema (schema/aegis-project.schema.yaml,
which P2-E.2 must not modify): a baseline carries free-form semantic_anchor /
evidence structures that the project walker's uniform unknown-field policy cannot
express, so baseline structure validation lives here.

Security-critical YAML parsing (safe_load only, python-tag rejection, duplicate-key
rejection, recursive-alias rejection, utf-8-sig) is REUSED from core.loader — it is
not re-implemented here (see io.py). This module validates the parsed structure:

  * required fields present, correct types;
  * unknown KEY structural fields rejected (root / metadata / scan_provenance /
    history / each finding's known fields); free-form semantic_anchor is allowed;
  * schema_version strictly checked; format checked;
  * project_id checked (against the expected project, in io.py);
  * finding_id format (afid1: + 64 hex, or None for AMBIGUOUS/UNKNOWN);
  * identity_version == aegis-finding-id/1;
  * parent_digest format (64 hex); content_digest integrity (presence / format /
    match) is owned by io.load_baseline (BL-03), not re-checked here;
  * finding file is a project-relative POSIX path (never a machine absolute path).

Every problem is a structured BaselineIssue; nothing is silently ignored (EQ-08).
"""

from __future__ import annotations

import re
from typing import Any, List, Optional

from ..finding.model import (
    CHECKER_IDS, IDENTITY_VERSION,
    QUALITY_EXACT, QUALITY_DERIVED, QUALITY_AMBIGUOUS, QUALITY_UNKNOWN,
    EVIDENCE_KNOWN, EVIDENCE_UNKNOWN,
)
from .model import (
    BASELINE_FORMAT, BASELINE_SCHEMA_VERSION, BaselineIssue,
)

# Categories mirror core.errors.Category values (stable strings).
STRUCTURE = "STRUCTURE"
PATH = "PATH"

# Stable machine-readable codes.
REQUIRED_FIELD_MISSING = "REQUIRED_FIELD_MISSING"
TYPE_MISMATCH = "TYPE_MISMATCH"
UNKNOWN_FIELD = "UNKNOWN_FIELD"
INVALID_ENUM = "INVALID_ENUM"
NOT_A_MAPPING = "NOT_A_MAPPING"
INVALID_FINDING_ID = "INVALID_FINDING_ID"
INVALID_IDENTITY_VERSION = "INVALID_IDENTITY_VERSION"
INVALID_DIGEST = "INVALID_DIGEST"
INVALID_FILE_PATH = "INVALID_FILE_PATH"
INCOMPATIBLE_VERSION = "INCOMPATIBLE_VERSION"

_FINDING_ID_RE = re.compile(r"^afid1:[0-9a-f]{64}$")
_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")
_EVIDENCE_DIGEST_RE = re.compile(r"^aev1:[0-9a-f]{64}$")
_QUALITIES = (QUALITY_EXACT, QUALITY_DERIVED, QUALITY_AMBIGUOUS, QUALITY_UNKNOWN)
_EVIDENCE_STATUSES = (EVIDENCE_KNOWN, EVIDENCE_UNKNOWN)

# Known structural fields per section (unknown keys rejected). semantic_anchor and
# the checker-keyed mappings are free-form and handled separately.
_ROOT_FIELDS = {"format", "schema_version", "metadata", "scan_provenance",
                "findings", "finding_history", "history", "content_digest"}
_METADATA_FIELDS = {"format", "schema_version", "project_id", "project_name",
                    "baseline_id", "baseline_revision", "created_at", "source_commit",
                    "config_digest", "ruleset_digest", "aegis_version"}
_PROVENANCE_FIELDS = {"scan_id", "scan_timestamp", "source_commit",
                      "working_tree_fingerprint", "checker_versions",
                      "checker_execution_status", "scan_scope", "profiles",
                      "module_coverage", "artifact_digests"}
_HISTORY_FIELDS = {"baseline_revision", "parent_digest", "approved_at", "approved_by",
                   "approval_reason", "change_summary"}
_FINDING_FIELDS = {"finding_id", "identity_version", "identity_quality", "checker_id",
                   "rule_id", "finding_kind", "module_id", "file", "semantic_anchor",
                   "severity", "classification", "first_seen", "last_seen",
                   "evidence_digest", "evidence_status", "target_entity", "operation",
                   "profile", "relocation_fingerprint"}
_HISTORY_ENTRY_FIELDS = {"finding_id", "identity_version", "identity_quality",
                         "checker_id", "rule_id", "finding_kind", "module_id", "file",
                         "semantic_anchor", "severity", "classification",
                         "evidence_digest", "evidence_status", "first_seen", "last_seen",
                         "resolved_at", "resolved_revision", "profile",
                         "relocation_fingerprint"}


def _issue(code: str, field: str, message: str, category: str = STRUCTURE) -> BaselineIssue:
    return BaselineIssue(category=category, code=code, field=field or "$", message=message)


def _reject_unknown(value: dict, allowed: set, field: str, issues: List[BaselineIssue]) -> None:
    for key in value:
        if key not in allowed:
            issues.append(_issue(UNKNOWN_FIELD, f"{field}.{key}" if field else str(key),
                                 f"unknown structural field '{key}' in baseline {field or 'root'}"))


def _require(value: dict, names: tuple, field: str, issues: List[BaselineIssue]) -> None:
    for name in names:
        if name not in value:
            issues.append(_issue(REQUIRED_FIELD_MISSING, f"{field}.{name}" if field else name,
                                 "required baseline field is missing"))


def _is_str(value: Any) -> bool:
    return isinstance(value, str)


def _check_optional_str(value: Any, field: str, issues: List[BaselineIssue]) -> None:
    if value is not None and not _is_str(value):
        issues.append(_issue(TYPE_MISMATCH, field, f"expected string or null, got {type(value).__name__}"))


def _check_file(value: Any, field: str, issues: List[BaselineIssue]) -> None:
    """A baseline finding file must be a project-relative POSIX path, never a
    machine absolute path / drive / UNC / parent-escape (task §4)."""
    if value is None:
        return
    if not _is_str(value):
        issues.append(_issue(TYPE_MISMATCH, field, f"expected string or null, got {type(value).__name__}"))
        return
    if (value.startswith("/") or value.startswith("//") or "\\" in value
            or re.match(r"^[A-Za-z]:", value) or value == ".." or value.startswith("../")
            or "/../" in value or value == ""):
        issues.append(_issue(INVALID_FILE_PATH, field,
                             f"file '{value}' must be a project-relative POSIX path "
                             "(no absolute/drive/UNC/parent-escape)", category=PATH))


def _check_finding_id(value: Any, field: str, issues: List[BaselineIssue], *, allow_none: bool) -> None:
    if value is None:
        if not allow_none:
            issues.append(_issue(INVALID_FINDING_ID, field,
                                 "finding_id must be a stable afid1 id (null only for AMBIGUOUS/UNKNOWN findings)"))
        return
    if not _is_str(value) or not _FINDING_ID_RE.fullmatch(value):
        issues.append(_issue(INVALID_FINDING_ID, field,
                             f"finding_id '{value}' must match afid1:<64 lowercase hex>"))


def _check_digest(value: Any, field: str, issues: List[BaselineIssue]) -> None:
    if value is None:
        return
    if not _is_str(value) or not _DIGEST_RE.fullmatch(value):
        issues.append(_issue(INVALID_DIGEST, field, f"digest '{value}' must be 64 lowercase hex chars"))


def _check_evidence_digest(value: Any, field: str, issues: List[BaselineIssue]) -> None:
    """Semantic evidence digest carries the aev1: prefix (AD-4); null when unknown."""
    if value is None:
        return
    if not _is_str(value) or not _EVIDENCE_DIGEST_RE.fullmatch(value):
        issues.append(_issue(INVALID_DIGEST, field,
                             f"evidence_digest '{value}' must match aev1:<64 lowercase hex>"))


def _validate_finding_common(f: dict, field: str, issues: List[BaselineIssue], *, allow_none_id: bool) -> None:
    _check_finding_id(f.get("finding_id"), f"{field}.finding_id", issues, allow_none=allow_none_id)
    iv = f.get("identity_version")
    if iv != IDENTITY_VERSION:
        issues.append(_issue(INVALID_IDENTITY_VERSION, f"{field}.identity_version",
                             f"identity_version must be '{IDENTITY_VERSION}', got {iv!r}"))
    q = f.get("identity_quality")
    if q not in _QUALITIES:
        issues.append(_issue(INVALID_ENUM, f"{field}.identity_quality",
                             f"identity_quality '{q}' not in {_QUALITIES}"))
    c = f.get("checker_id")
    if c not in CHECKER_IDS:
        issues.append(_issue(INVALID_ENUM, f"{field}.checker_id",
                             f"checker_id '{c}' not in {CHECKER_IDS}"))
    if not _is_str(f.get("finding_kind")):
        issues.append(_issue(TYPE_MISMATCH, f"{field}.finding_kind", "finding_kind must be a string"))
    es = f.get("evidence_status")
    if es not in _EVIDENCE_STATUSES:
        issues.append(_issue(INVALID_ENUM, f"{field}.evidence_status",
                             f"evidence_status '{es}' not in {_EVIDENCE_STATUSES}"))
    # AMBIGUOUS/UNKNOWN must NOT carry an auto-matchable finding_id (AD-7).
    if q in (QUALITY_AMBIGUOUS, QUALITY_UNKNOWN) and f.get("finding_id") is not None:
        issues.append(_issue(INVALID_FINDING_ID, f"{field}.finding_id",
                             f"{q} identity must have finding_id=null (no auto-match)"))
    for opt in ("rule_id", "module_id", "severity", "classification", "first_seen",
                "last_seen", "target_entity", "operation", "profile", "relocation_fingerprint"):
        _check_optional_str(f.get(opt), f"{field}.{opt}", issues)
    _check_file(f.get("file"), f"{field}.file", issues)
    _check_evidence_digest(f.get("evidence_digest"), f"{field}.evidence_digest", issues)
    sa = f.get("semantic_anchor")
    if sa is not None and not isinstance(sa, dict):
        issues.append(_issue(TYPE_MISMATCH, f"{field}.semantic_anchor",
                             "semantic_anchor must be a mapping (free-form) or null"))


def _validate_metadata(md: Any, issues: List[BaselineIssue]) -> None:
    if not isinstance(md, dict):
        issues.append(_issue(NOT_A_MAPPING, "metadata", "metadata must be a mapping"))
        return
    _reject_unknown(md, _METADATA_FIELDS, "metadata", issues)
    _require(md, ("format", "schema_version", "project_id", "project_name", "baseline_id",
                  "baseline_revision", "created_at", "aegis_version"), "metadata", issues)
    if md.get("format") != BASELINE_FORMAT:
        issues.append(_issue(INCOMPATIBLE_VERSION, "metadata.format",
                             f"format must be '{BASELINE_FORMAT}', got {md.get('format')!r}"))
    sv = md.get("schema_version")
    if not isinstance(sv, int) or isinstance(sv, bool) or sv != BASELINE_SCHEMA_VERSION:
        issues.append(_issue(INCOMPATIBLE_VERSION, "metadata.schema_version",
                             f"schema_version must be {BASELINE_SCHEMA_VERSION}, got {sv!r}"))
    for s in ("project_id", "project_name", "baseline_id", "created_at", "aegis_version"):
        if not _is_str(md.get(s)):
            issues.append(_issue(TYPE_MISMATCH, f"metadata.{s}", f"{s} must be a string"))
    br = md.get("baseline_revision")
    if not isinstance(br, int) or isinstance(br, bool) or br < 1:
        issues.append(_issue(TYPE_MISMATCH, "metadata.baseline_revision",
                             "baseline_revision must be a positive integer"))
    for opt in ("source_commit", "config_digest", "ruleset_digest"):
        _check_optional_str(md.get(opt), f"metadata.{opt}", issues)
    _check_digest(md.get("config_digest"), "metadata.config_digest", issues)
    _check_digest(md.get("ruleset_digest"), "metadata.ruleset_digest", issues)


def _validate_provenance(prov: Any, issues: List[BaselineIssue]) -> None:
    if not isinstance(prov, dict):
        issues.append(_issue(NOT_A_MAPPING, "scan_provenance", "scan_provenance must be a mapping"))
        return
    _reject_unknown(prov, _PROVENANCE_FIELDS, "scan_provenance", issues)
    _require(prov, ("checker_versions", "checker_execution_status", "profiles",
                    "module_coverage", "artifact_digests"), "scan_provenance", issues)
    for opt in ("scan_id", "scan_timestamp", "source_commit", "working_tree_fingerprint", "scan_scope"):
        _check_optional_str(prov.get(opt), f"scan_provenance.{opt}", issues)
    for mapfield in ("checker_versions", "checker_execution_status", "artifact_digests"):
        v = prov.get(mapfield)
        if not isinstance(v, dict):
            issues.append(_issue(TYPE_MISMATCH, f"scan_provenance.{mapfield}",
                                 f"{mapfield} must be a mapping keyed by checker_id"))
    for listfield in ("profiles", "module_coverage"):
        v = prov.get(listfield)
        if not isinstance(v, list) or not all(_is_str(x) for x in v):
            issues.append(_issue(TYPE_MISMATCH, f"scan_provenance.{listfield}",
                                 f"{listfield} must be a list of strings"))


def _validate_history(hist: Any, issues: List[BaselineIssue]) -> None:
    if not isinstance(hist, dict):
        issues.append(_issue(NOT_A_MAPPING, "history", "history must be a mapping"))
        return
    _reject_unknown(hist, _HISTORY_FIELDS, "history", issues)
    _require(hist, ("baseline_revision",), "history", issues)
    br = hist.get("baseline_revision")
    if not isinstance(br, int) or isinstance(br, bool) or br < 1:
        issues.append(_issue(TYPE_MISMATCH, "history.baseline_revision",
                             "baseline_revision must be a positive integer"))
    _check_digest(hist.get("parent_digest"), "history.parent_digest", issues)
    for opt in ("approved_at", "approved_by", "approval_reason", "change_summary"):
        _check_optional_str(hist.get(opt), f"history.{opt}", issues)


def _validate_finding_list(items: Any, field: str, allowed: set, issues: List[BaselineIssue],
                           *, allow_none_id: bool) -> None:
    if not isinstance(items, list):
        issues.append(_issue(TYPE_MISMATCH, field, f"{field} must be a list"))
        return
    for i, f in enumerate(items):
        ff = f"{field}[{i}]"
        if not isinstance(f, dict):
            issues.append(_issue(NOT_A_MAPPING, ff, "finding entry must be a mapping"))
            continue
        _reject_unknown(f, allowed, ff, issues)
        _require(f, ("finding_id", "identity_version", "identity_quality", "checker_id",
                     "finding_kind", "evidence_status"), ff, issues)
        _validate_finding_common(f, ff, issues, allow_none_id=allow_none_id)


def validate_baseline_structure(raw: Any) -> List[BaselineIssue]:
    """Validate the parsed baseline mapping. Returns all structural issues.
    Version/format/project_id/digest-integrity cross-checks that need the expected
    project or recomputation are performed in io.py; this owns field structure."""
    issues: List[BaselineIssue] = []
    if not isinstance(raw, dict):
        issues.append(_issue(NOT_A_MAPPING, "$", "baseline root must be a YAML mapping"))
        return issues
    _reject_unknown(raw, _ROOT_FIELDS, "", issues)
    _require(raw, ("format", "schema_version", "metadata", "scan_provenance",
                   "findings", "finding_history", "history"), "", issues)
    if raw.get("format") != BASELINE_FORMAT:
        issues.append(_issue(INCOMPATIBLE_VERSION, "format",
                             f"format must be '{BASELINE_FORMAT}', got {raw.get('format')!r}"))
    sv = raw.get("schema_version")
    if not isinstance(sv, int) or isinstance(sv, bool) or sv != BASELINE_SCHEMA_VERSION:
        issues.append(_issue(INCOMPATIBLE_VERSION, "schema_version",
                             f"schema_version must be {BASELINE_SCHEMA_VERSION}, got {sv!r}"))
    _validate_metadata(raw.get("metadata"), issues)
    _validate_provenance(raw.get("scan_provenance"), issues)
    _validate_history(raw.get("history"), issues)
    _validate_finding_list(raw.get("findings"), "findings", _FINDING_FIELDS, issues, allow_none_id=True)
    # Resolved history entries always had a reliable identity (finding_id required).
    _validate_finding_list(raw.get("finding_history"), "finding_history",
                           _HISTORY_ENTRY_FIELDS, issues, allow_none_id=False)
    # content_digest presence/format/match integrity is owned by io.load_baseline
    # (BL-03: distinct DIGEST_MISSING / DIGEST_MALFORMED / DIGEST_MISMATCH), not here.
    return issues