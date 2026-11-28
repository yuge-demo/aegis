"""Baseline YAML I/O + integrity (AEGIS P2-E.2, task §4/§5).

YAML is the ONLY authoritative baseline format (AD-8). Loading REUSES the
security-hardened YAML machinery from core.loader (safe_load only, python-tag
rejection, duplicate-key rejection, recursive-alias rejection, utf-8-sig BOM
tolerance) — it is not re-implemented (EQ-05 one owner for safe YAML parsing).

Distinct structured outcomes (task §5) — never a silent empty success, never PASS:
  MISSING / EMPTY / CORRUPT / DUPLICATE_KEY / PYTHON_TAG_REJECTED / RECURSIVE_ALIAS /
  INCOMPATIBLE_VERSION / LEGACY_REQUIRES_MIGRATION / PROJECT_MISMATCH /
  INVALID_STRUCTURE / DIGEST_MISMATCH / PATH_ESCAPE / READ_ERROR / OK.

Forbidden behaviors enforced here:
  * an empty file is NOT a valid baseline (EMPTY);
  * a missing baseline is NOT PASS (MISSING);
  * a corrupt baseline is never auto-overwritten (load is read-only);
  * compare never creates a baseline (no write path in this module's load);
  * JSON content masquerading as YAML is parsed by safe_load — a JSON document is
    legal YAML, but it must still satisfy the baseline structure contract; the
    legacy 0.3.0-draft JSON shape is recognized as LEGACY, not accepted as v1.

The legacy 0.3.0-draft format is recognized and flagged LEGACY_REQUIRES_MIGRATION
ONLY; it is never auto-migrated (migration is P2-E.3).
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Any, List, Optional

from .. import loader as loader_mod
from .. import validator as validator_mod
from ..finding.identity import canonical_json
from ..finding.model import CanonicalFinding
from . import schema as bschema
from .model import (
    BASELINE_FORMAT, BASELINE_SCHEMA_VERSION, LEGACY_BASELINE_VERSION,
    BaselineMetadata, ScanProvenance, SnapshotFinding, FindingHistoryEntry,
    BaselineHistory, BaselineSnapshot, BaselineIssue, BaselineLoadResult,
    LOAD_OK, LOAD_MISSING, LOAD_EMPTY, LOAD_CORRUPT, LOAD_DUPLICATE_KEY,
    LOAD_PYTHON_TAG, LOAD_RECURSIVE_ALIAS, LOAD_INCOMPATIBLE_VERSION, LOAD_LEGACY,
    LOAD_PROJECT_MISMATCH, LOAD_INVALID_STRUCTURE, LOAD_DIGEST_MISMATCH,
    LOAD_DIGEST_MISSING, LOAD_DIGEST_MALFORMED,
    LOAD_PATH_ESCAPE, LOAD_READ_ERROR,
)

_BODY_FIELDS = ("metadata", "scan_provenance", "findings", "finding_history", "history")


def compute_content_digest(body: Any) -> str:
    """SHA-256 over the canonical serialization of the snapshot body (metadata +
    scan_provenance + findings + finding_history + history), EXCLUDING content_digest
    itself. Deterministic via finding.identity.canonical_json (NFC + sorted keys)."""
    return hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()


def _body_from_raw(raw: dict) -> dict:
    return {k: raw.get(k) for k in _BODY_FIELDS}


def _issue(code: str, field: str, message: str, category: str = bschema.STRUCTURE) -> BaselineIssue:
    return BaselineIssue(category=category, code=code, field=field, message=message)


def _is_python_tag_error(exc: Exception) -> bool:
    """SafeLoader (and the duplicate-key construction pre-pass) reject !!python/...
    tags with a ConstructorError. Detect that distinctly so an unsafe Python object
    tag yields PYTHON_TAG_REJECTED rather than a generic CORRUPT (task §5)."""
    m = str(exc)
    return ("tag:yaml.org,2002:python" in m or "python/object" in m
            or "python/name" in m or "python/module" in m)


def _result(status: str, issues: tuple = (), snapshot: Optional[BaselineSnapshot] = None,
            legacy: bool = False) -> BaselineLoadResult:
    return BaselineLoadResult(status=status, snapshot=snapshot, issues=tuple(issues), legacy=legacy)


def load_baseline(path: Any, *, expected_project_id: Optional[str] = None,
                  project_root: Optional[str] = None) -> BaselineLoadResult:
    """Read + validate a formal baseline YAML. Read-only; never writes/overwrites.
    ``expected_project_id`` enforces project isolation (task §4); ``project_root``
    enables lexical containment (no path escape). Each failure mode is distinct."""
    yaml = loader_mod.yaml
    if yaml is None:
        return _result(LOAD_READ_ERROR, (_issue("YAML_DEPENDENCY_MISSING", "$",
                                                "PyYAML is required to read a baseline"),))
    p = Path(os.path.abspath(str(path)))
    # Path containment (task §4): a baseline must live inside its project root.
    if project_root is not None:
        root = os.path.normpath(str(project_root))
        if not Path(os.path.normpath(str(p))).is_relative_to(Path(root)):
            return _result(LOAD_PATH_ESCAPE, (_issue(
                "GOVERNANCE_PATH_ESCAPE", "baseline_path",
                f"baseline path '{p}' escapes project root '{root}'", category=bschema.PATH),))
    if not p.is_file():
        return _result(LOAD_MISSING, (_issue("BASELINE_NOT_FOUND", "$",
                                             f"baseline file not found: {p}",
                                             category="ENVIRONMENT"),))
    try:
        text = p.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        return _result(LOAD_CORRUPT, (_issue("CONFIG_ENCODING_ERROR", "$",
                                             f"baseline is not valid UTF-8 (offset {exc.start}..{exc.end})"),))
    except OSError as exc:
        return _result(LOAD_READ_ERROR, (_issue("BASELINE_READ_ERROR", "$",
                                                f"cannot read baseline: {exc}", category="ENVIRONMENT"),))
    if text.strip() == "":
        return _result(LOAD_EMPTY, (_issue("BASELINE_EMPTY", "$",
                                           "baseline file is empty; an empty file is not a valid baseline"),))
    # Reuse the loader's security pre-passes (recursive alias, then duplicate key).
    try:
        loader_mod._check_recursive_aliases(text)
    except loader_mod._RecursiveAliasError as exc:
        return _result(LOAD_RECURSIVE_ALIAS, (_issue("RECURSIVE_YAML_ALIAS", "$", str(exc)),))
    except yaml.YAMLError as exc:
        if _is_python_tag_error(exc):
            return _result(LOAD_PYTHON_TAG, (_issue("PYTHON_TAG_REJECTED", "$",
                                                    f"unsafe Python object tag rejected: {exc}"),))
        return _result(LOAD_CORRUPT, (_issue("YAML_PARSE_ERROR", "$", f"YAML parse failed: {exc}"),))
    try:
        loader_mod._check_duplicate_keys(text)
    except loader_mod._DuplicateKeyError as exc:
        return _result(LOAD_DUPLICATE_KEY, (_issue("DUPLICATE_YAML_KEY", "$", str(exc)),))
    except yaml.YAMLError as exc:
        if _is_python_tag_error(exc):
            return _result(LOAD_PYTHON_TAG, (_issue("PYTHON_TAG_REJECTED", "$",
                                                    f"unsafe Python object tag rejected: {exc}"),))
        return _result(LOAD_CORRUPT, (_issue("YAML_PARSE_ERROR", "$", f"YAML parse failed: {exc}"),))
    # Canonical parse: safe_load ONLY (python object tags rejected by SafeLoader).
    try:
        raw = yaml.safe_load(text)
    except yaml.constructor.ConstructorError as exc:
        msg = str(exc)
        if "python" in msg or "tag:yaml.org,2002:python" in msg:
            return _result(LOAD_PYTHON_TAG, (_issue("PYTHON_TAG_REJECTED", "$",
                                                    f"unsafe Python object tag rejected: {msg}"),))
        return _result(LOAD_CORRUPT, (_issue("YAML_PARSE_ERROR", "$", f"YAML construction failed: {msg}"),))
    except yaml.YAMLError as exc:
        if _is_python_tag_error(exc):
            return _result(LOAD_PYTHON_TAG, (_issue("PYTHON_TAG_REJECTED", "$",
                                                    f"unsafe Python object tag rejected: {exc}"),))
        return _result(LOAD_CORRUPT, (_issue("YAML_PARSE_ERROR", "$", f"YAML parse failed: {exc}"),))
    if raw is None:
        return _result(LOAD_EMPTY, (_issue("BASELINE_EMPTY", "$",
                                           "baseline document is null; an empty baseline is not valid"),))
    if not isinstance(raw, dict):
        return _result(LOAD_INVALID_STRUCTURE, (_issue("NOT_A_MAPPING", "$",
                                                       "baseline root must be a YAML mapping"),))
    # Legacy 0.3.0-draft recognition (task §5): flag, never migrate.
    if raw.get("version") == LEGACY_BASELINE_VERSION and raw.get("format") != BASELINE_FORMAT:
        return _result(LOAD_LEGACY, (_issue("LEGACY_REQUIRES_MIGRATION", "version",
                                            "legacy 0.3.0-draft baseline detected; migration is P2-E.3 "
                                            "(not auto-migrated, never accepted as v1)"),), legacy=True)
    # Format / schema_version compatibility.
    fmt = raw.get("format")
    sv = raw.get("schema_version")
    if fmt != BASELINE_FORMAT or sv != BASELINE_SCHEMA_VERSION:
        return _result(LOAD_INCOMPATIBLE_VERSION, (_issue(
            "INCOMPATIBLE_VERSION", "schema_version",
            f"expected format '{BASELINE_FORMAT}' schema_version {BASELINE_SCHEMA_VERSION}, "
            f"got format {fmt!r} schema_version {sv!r}"),))
    # BL-03: content_digest MUST be present and well-formed (64 lowercase hex).
    # Distinct structured failures; the baseline is never auto-repaired/overwritten.
    stored = raw.get("content_digest")
    if stored is None or (isinstance(stored, str) and stored.strip() == ""):
        return _result(LOAD_DIGEST_MISSING, (_issue(
            "DIGEST_MISSING", "content_digest",
            "content_digest is required; a baseline without an integrity seal is not trusted"),))
    if not isinstance(stored, str) or not bschema._DIGEST_RE.fullmatch(stored):
        return _result(LOAD_DIGEST_MALFORMED, (_issue(
            "DIGEST_MALFORMED", "content_digest",
            f"content_digest '{stored}' must be 64 lowercase hex chars"),))
    # Structural validation (required/unknown/types/finding_id/identity_version/digest form).
    issues = bschema.validate_baseline_structure(raw)
    if issues:
        return _result(LOAD_INVALID_STRUCTURE, tuple(issues))
    # Project isolation (task §4): different projects must not share a baseline.
    md = raw["metadata"]
    if expected_project_id is not None and md.get("project_id") != expected_project_id:
        return _result(LOAD_PROJECT_MISMATCH, (_issue(
            "PROJECT_MISMATCH", "metadata.project_id",
            f"baseline project_id '{md.get('project_id')}' != expected '{expected_project_id}'"),))
    # Content integrity (BL-03): stored is present + well-formed (checked above);
    # recompute the body digest and require an exact match. Never auto-repair.
    recomputed = compute_content_digest(_body_from_raw(raw))
    if stored != recomputed:
        return _result(LOAD_DIGEST_MISMATCH, (_issue(
            "DIGEST_MISMATCH", "content_digest",
            f"content_digest '{stored}' does not match recomputed body digest '{recomputed}'"),))
    snapshot = _snapshot_from_raw(raw, content_digest=stored)
    return _result(LOAD_OK, (), snapshot)


def _snapshot_from_raw(raw: dict, *, content_digest: str) -> BaselineSnapshot:
    md = raw["metadata"]
    prov = raw["scan_provenance"]
    hist = raw["history"]
    metadata = BaselineMetadata(
        format=md["format"], schema_version=md["schema_version"], project_id=md["project_id"],
        project_name=md["project_name"], baseline_id=md["baseline_id"],
        baseline_revision=md["baseline_revision"], created_at=md["created_at"],
        source_commit=md.get("source_commit"), config_digest=md.get("config_digest"),
        ruleset_digest=md.get("ruleset_digest"), aegis_version=md["aegis_version"],
    )
    provenance = ScanProvenance(
        scan_id=prov.get("scan_id"), scan_timestamp=prov.get("scan_timestamp"),
        source_commit=prov.get("source_commit"),
        working_tree_fingerprint=prov.get("working_tree_fingerprint"),
        checker_versions=prov.get("checker_versions", {}),
        checker_execution_status=prov.get("checker_execution_status", {}),
        scan_scope=prov.get("scan_scope"), profiles=tuple(prov.get("profiles", [])),
        module_coverage=tuple(prov.get("module_coverage", [])),
        artifact_digests=prov.get("artifact_digests", {}),
    )
    findings = tuple(_finding_from_raw(f) for f in raw.get("findings", []))
    history_entries = tuple(_history_entry_from_raw(h) for h in raw.get("finding_history", []))
    history = BaselineHistory(
        baseline_revision=hist["baseline_revision"], parent_digest=hist.get("parent_digest"),
        approved_at=hist.get("approved_at"), approved_by=hist.get("approved_by"),
        approval_reason=hist.get("approval_reason"), change_summary=hist.get("change_summary"),
    )
    return BaselineSnapshot(metadata=metadata, scan_provenance=provenance, findings=findings,
                            finding_history=history_entries, history=history,
                            content_digest=content_digest)


def _finding_from_raw(f: dict) -> SnapshotFinding:
    return SnapshotFinding(
        finding_id=f.get("finding_id"), identity_version=f["identity_version"],
        identity_quality=f["identity_quality"], checker_id=f["checker_id"],
        rule_id=f.get("rule_id"), finding_kind=f["finding_kind"], module_id=f.get("module_id"),
        file=f.get("file"), semantic_anchor=f.get("semantic_anchor") or {},
        severity=f.get("severity"), classification=f.get("classification"),
        first_seen=f.get("first_seen"), last_seen=f.get("last_seen"),
        evidence_digest=f.get("evidence_digest"), evidence_status=f["evidence_status"],
        target_entity=f.get("target_entity"), operation=f.get("operation"),
        profile=f.get("profile"), relocation_fingerprint=f.get("relocation_fingerprint"),
    )


def _history_entry_from_raw(h: dict) -> FindingHistoryEntry:
    return FindingHistoryEntry(
        finding_id=h["finding_id"], identity_version=h["identity_version"],
        identity_quality=h["identity_quality"], checker_id=h["checker_id"],
        rule_id=h.get("rule_id"), finding_kind=h["finding_kind"], module_id=h.get("module_id"),
        file=h.get("file"), semantic_anchor=h.get("semantic_anchor") or {},
        severity=h.get("severity"), classification=h.get("classification"),
        evidence_digest=h.get("evidence_digest"), evidence_status=h["evidence_status"],
        first_seen=h.get("first_seen"), last_seen=h.get("last_seen"),
        resolved_at=h.get("resolved_at"), resolved_revision=h.get("resolved_revision"),
        profile=h.get("profile"), relocation_fingerprint=h.get("relocation_fingerprint"),
    )


def snapshot_finding_from_canonical(cf: CanonicalFinding, *, first_seen: Optional[str] = None,
                                    last_seen: Optional[str] = None,
                                    profile: Optional[str] = None) -> SnapshotFinding:
    """Project a canonical finding into a formal SnapshotFinding (identity + evidence
    + acceptance timestamps). No scan transition is stored (identity/lifecycle split)."""
    lk = dict(cf.identity.logical_key) if cf.identity.logical_key is not None else {}
    return SnapshotFinding(
        finding_id=cf.identity.finding_id, identity_version=cf.identity.identity_version,
        identity_quality=cf.identity.identity_quality, checker_id=cf.identity.checker_id,
        rule_id=cf.classification.rule_id, finding_kind=cf.classification.finding_kind,
        module_id=cf.classification.module_id, file=cf.location.file,
        semantic_anchor=lk.get("semantic_anchor") or {}, severity=cf.classification.severity,
        classification=cf.classification.classification, first_seen=first_seen, last_seen=last_seen,
        evidence_digest=cf.evidence.evidence_digest, evidence_status=cf.evidence.evidence_status,
        target_entity=lk.get("target_entity"), operation=cf.classification.operation,
        profile=profile, relocation_fingerprint=cf.relocation_fingerprint,
    )


def finalize_snapshot(snapshot: BaselineSnapshot) -> BaselineSnapshot:
    """Return a copy with content_digest computed over the body (integrity seal)."""
    body = {
        "metadata": snapshot.metadata.to_dict(),
        "scan_provenance": snapshot.scan_provenance.to_dict(),
        "findings": [f.to_dict() for f in snapshot.findings],
        "finding_history": [h.to_dict() for h in snapshot.finding_history],
        "history": snapshot.history.to_dict(),
    }
    digest = compute_content_digest(body)
    from dataclasses import replace
    return replace(snapshot, content_digest=digest)


def snapshot_to_yaml(snapshot: BaselineSnapshot) -> str:
    """Serialize a snapshot to authoritative YAML (safe_dump; no Python tags).
    Used for fixtures and the future P2-E.3 approved write — NOT invoked by the
    P2-E.2 read-only compare or the approval-gated init."""
    yaml = loader_mod.yaml
    sealed = finalize_snapshot(snapshot)
    # Root-level format / schema_version discriminators (mirrored in metadata) so the
    # loader can cheaply distinguish v1 / legacy / incompatible documents. They are
    # NOT part of the integrity body (compute_content_digest covers the five sections).
    out = {"format": BASELINE_FORMAT, "schema_version": BASELINE_SCHEMA_VERSION}
    out.update(sealed.to_dict())
    return yaml.safe_dump(out, sort_keys=False, allow_unicode=True)