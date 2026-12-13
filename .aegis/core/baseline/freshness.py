"""Unified ScanBundle / ScanManifest freshness validation (AEGIS P2-E.2, task §6).

The four checker artifacts must be provably from the SAME scan round before any
lifecycle compare (AD-5: compare only after all four checkers complete). This module
is the single owner of "is this scan trustworthy and complete?" (EQ-05).

A ScanBundle carries the scan context (scan_id / source_commit /
working_tree_fingerprint), the per-checker execution metadata, the declared scan
scope (profiles / module_coverage / coverage_complete) and the artifact contents +
expected digests. validate_scan_bundle checks, at minimum (task §6):

  project_id consistent · scan_id consistent · source_commit consistent ·
  working_tree_fingerprint consistent · artifact_digest correct · checker_version
  valid · execution_status complete · coverage_complete · module_id coverage ·
  profiles coverage.

Honesty rules:
  * The current checkers have NO native scan_id. It is NEVER fabricated here. When a
    trusted ScanManifest is absent, the result is INCOMPLETE_PROVENANCE — real scan
    context + artifact digests are provided by the P2-F orchestration layer.
  * Artifacts from different rounds are NEVER spliced into one "complete" scan
    (mixed scan_id / source_commit / fingerprint => NOT_COMPARABLE).
  * Stale artifacts (digest mismatch / commit mismatch) can NEVER drive RESOLVED.

"Complete success" execution_status means the checker ran to completion over its
scope, with or without findings. BLOCKED / SKIPPED / UNKNOWN / ERROR / missing are
NOT complete and block RESOLVED for that checker's scope (task §8).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional
import json
import os
import re

from .. import loader as loader_mod
from ..models import _freeze_container_fields, thaw
from ..finding.model import CHECKER_IDS
from ..finding.normalizer import _artifact_digest
from .model import (
    BaselineIssue, SCAN_COMPLETE, SCAN_INCOMPLETE, SCAN_NOT_COMPARABLE,
)

# Execution statuses that prove a checker ran fully over its scope. Anything else
# (BLOCKED/SKIPPED/UNKNOWN/ERROR/FAILED/TIMEOUT/None) is NOT complete success.
COMPLETE_SUCCESS_STATUSES = frozenset({
    "COMPLETED", "COMPLETED_CLEAN", "COMPLETED_WITH_FINDINGS", "SUCCESS", "COMPLETE", "OK",
})

STRUCTURE = "STRUCTURE"
ENVIRONMENT = "ENVIRONMENT"
PATH = "PATH"


def _issue(code: str, field: str, message: str, category: str = STRUCTURE) -> BaselineIssue:
    return BaselineIssue(category=category, code=code, field=field, message=message)


@dataclass(frozen=True)
class ScanBundle:
    project_id: Optional[str]
    scan_id: Optional[str]
    source_commit: Optional[str]
    working_tree_fingerprint: Optional[str]
    scan_timestamp: Optional[str]
    coverage_complete: Optional[bool]
    profiles: tuple
    module_coverage: tuple
    required_checkers: tuple
    checker_versions: Any
    checker_execution_status: Any
    artifact_digests: Any
    artifacts: Any                        # mapping checker_id -> artifact dict

    def __post_init__(self) -> None:
        _freeze_container_fields(self)

    def to_dict(self) -> dict:
        return {
            "project_id": self.project_id, "scan_id": self.scan_id,
            "source_commit": self.source_commit,
            "working_tree_fingerprint": self.working_tree_fingerprint,
            "scan_timestamp": self.scan_timestamp, "coverage_complete": self.coverage_complete,
            "profiles": list(self.profiles), "module_coverage": list(self.module_coverage),
            "required_checkers": list(self.required_checkers),
            "checker_versions": thaw(self.checker_versions),
            "checker_execution_status": thaw(self.checker_execution_status),
            "artifact_digests": thaw(self.artifact_digests),
            "artifacts": thaw(self.artifacts),
        }


@dataclass(frozen=True)
class FreshnessResult:
    status: str                           # COMPLETE / INCOMPLETE_PROVENANCE / NOT_COMPARABLE
    issues: tuple                         # tuple[BaselineIssue, ...]
    checker_completeness: Any             # mapping checker_id -> {complete, reasons}
    modules_covered: frozenset
    profiles_covered: frozenset
    provenance_complete: bool

    def __post_init__(self) -> None:
        _freeze_container_fields(self)

    @property
    def ok(self) -> bool:
        return self.status == SCAN_COMPLETE and not self.issues

    def checker_complete(self, checker_id: str) -> bool:
        entry = self.checker_completeness.get(checker_id)
        return bool(entry and entry.get("complete"))

    def to_dict(self) -> dict:
        return {
            "status": self.status, "ok": self.ok,
            "provenance_complete": self.provenance_complete,
            "modules_covered": sorted(self.modules_covered),
            "profiles_covered": sorted(self.profiles_covered),
            "checker_completeness": thaw(self.checker_completeness),
            "issues": [i.to_dict() for i in self.issues],
        }


def _check_round_consistency(bundle: ScanBundle, issues: list) -> bool:
    """Return True if a hard cross-round inconsistency was found (=> NOT_COMPARABLE)."""
    incomparable = False
    for checker, artifact in bundle.artifacts.items():
        if not isinstance(artifact, Mapping):
            issues.append(_issue("MALFORMED_ARTIFACT", f"artifacts.{checker}",
                                 f"artifact for '{checker}' is not a mapping"))
            incomparable = True
            continue
        for field, manifest_val in (("scan_id", bundle.scan_id),
                                    ("source_commit", bundle.source_commit),
                                    ("working_tree_fingerprint", bundle.working_tree_fingerprint)):
            a_val = artifact.get(field)
            if a_val and manifest_val and a_val != manifest_val:
                issues.append(_issue(
                    "MIXED_SCAN_ROUND", f"artifacts.{checker}.{field}",
                    f"artifact '{checker}' {field}='{a_val}' differs from manifest "
                    f"'{manifest_val}'; artifacts from different rounds cannot be spliced"))
                incomparable = True
    return incomparable


def _check_digests(bundle: ScanBundle, issues: list) -> bool:
    """Return True if a digest mismatch (stale/tampered artifact) was found."""
    incomparable = False
    for checker, artifact in bundle.artifacts.items():
        if not isinstance(artifact, Mapping):
            continue
        expected = bundle.artifact_digests.get(checker)
        recomputed = _artifact_digest(thaw(artifact))
        if expected is None:
            issues.append(_issue("ARTIFACT_DIGEST_MISSING", f"artifact_digests.{checker}",
                                 f"no expected artifact_digest for '{checker}'; cannot prove freshness"))
        elif expected != recomputed:
            issues.append(_issue("ARTIFACT_DIGEST_MISMATCH", f"artifact_digests.{checker}",
                                 f"artifact '{checker}' digest mismatch (expected {expected}, "
                                 f"got {recomputed}); stale/tampered artifact cannot drive RESOLVED"))
            incomparable = True
    return incomparable


def _checker_completeness(bundle: ScanBundle, checker: str, issues: list) -> dict:
    reasons = []
    artifact = bundle.artifacts.get(checker)
    present = isinstance(artifact, Mapping)
    if not present:
        reasons.append("CHECKER_MISSING")
        issues.append(_issue("CHECKER_MISSING", f"artifacts.{checker}",
                             f"required checker '{checker}' artifact is missing", ENVIRONMENT))
    version = bundle.checker_versions.get(checker) or (artifact.get("version") if present else None)
    if not version or not isinstance(version, str):
        reasons.append("CHECKER_VERSION_INVALID")
    exec_status = (bundle.checker_execution_status.get(checker)
                   or (artifact.get("execution_status") if present else None))
    exec_complete = exec_status in COMPLETE_SUCCESS_STATUSES
    if not exec_complete:
        reasons.append(f"EXECUTION_NOT_COMPLETE:{exec_status}")
    cov = bundle.coverage_complete
    if present and artifact.get("coverage_complete") is False:
        # This is a gap in the checker's own scope, even in an incremental bundle.
        issues.append(_issue("CHECKER_COVERAGE_INCOMPLETE", f"artifacts.{checker}.coverage_complete",
                             f"checker '{checker}' reported incomplete coverage"))
        cov = False
    if cov is not True:
        reasons.append("COVERAGE_INCOMPLETE")
    expected_digest = bundle.artifact_digests.get(checker)
    digest_ok = present and expected_digest is not None and expected_digest == _artifact_digest(thaw(artifact))
    if not digest_ok:
        reasons.append("ARTIFACT_DIGEST_UNVERIFIED")
    complete = present and bool(version) and exec_complete and cov is True and digest_ok
    return {"complete": complete, "reasons": tuple(reasons),
            "execution_status": exec_status, "checker_version": version}


def validate_scan_bundle(bundle: ScanBundle, *, expected_project_id: Optional[str] = None,
                         config: Any = None) -> FreshnessResult:
    """Validate scan trust + completeness. Never fabricates a scan_id; a missing
    trusted manifest yields INCOMPLETE_PROVENANCE. Cross-round / stale artifacts
    yield NOT_COMPARABLE. Per-checker completeness is exposed so the RESOLVED guard
    can evaluate each finding's own checker/module/profile scope (task §8)."""
    issues: list = []
    incomparable = False
    provenance_complete = True

    if expected_project_id is not None and bundle.project_id != expected_project_id:
        issues.append(_issue("PROJECT_MISMATCH", "project_id",
                             f"scan project_id '{bundle.project_id}' != expected '{expected_project_id}'"))
        incomparable = True
    for field in ("scan_id", "source_commit", "working_tree_fingerprint"):
        if not getattr(bundle, field):
            issues.append(_issue("PROVENANCE_MISSING", field,
                                 f"scan {field} is absent; a trusted ScanManifest is required "
                                 f"(P2-F provides real scan context; never fabricated)"))
            provenance_complete = False

    if _check_round_consistency(bundle, issues):
        incomparable = True
    if _check_digests(bundle, issues):
        incomparable = True

    required = tuple(bundle.required_checkers)
    completeness = {}
    for checker in required:
        completeness[checker] = _checker_completeness(bundle, checker, issues)

    modules_covered = frozenset(bundle.module_coverage)
    profiles_covered = frozenset(bundle.profiles)
    if config is not None:
        required_modules = {m.module_id for m in config.modules}
        missing_modules = required_modules - modules_covered
        if missing_modules:
            issues.append(_issue("MODULE_COVERAGE_INCOMPLETE", "module_coverage",
                                 f"modules not scanned: {sorted(missing_modules)}"))
        required_profiles = set(config.governance.applicable_profiles)
        missing_profiles = required_profiles - profiles_covered
        if missing_profiles:
            issues.append(_issue("PROFILE_COVERAGE_INCOMPLETE", "profiles",
                                 f"profiles not covered: {sorted(missing_profiles)}"))

    all_complete = all(completeness[c]["complete"] for c in required)
    scope_ok = not any(i.code in ("MODULE_COVERAGE_INCOMPLETE", "PROFILE_COVERAGE_INCOMPLETE")
                       for i in issues)
    if incomparable:
        status = SCAN_NOT_COMPARABLE
    elif not provenance_complete:
        status = SCAN_INCOMPLETE
    elif all_complete and scope_ok:
        status = SCAN_COMPLETE
    else:
        status = SCAN_INCOMPLETE
    return FreshnessResult(status=status, issues=tuple(issues), checker_completeness=completeness,
                           modules_covered=modules_covered, profiles_covered=profiles_covered,
                           provenance_complete=provenance_complete)


def _manifest_yaml_issue(exc: Exception) -> BaselineIssue:
    """Distinguish an unsafe Python object tag from a generic YAML parse failure."""
    m = str(exc)
    if ("tag:yaml.org,2002:python" in m or "python/object" in m
            or "python/name" in m or "python/module" in m):
        return _issue("PYTHON_TAG_REJECTED", "$", f"unsafe Python object tag rejected: {exc}")
    return _issue("YAML_PARSE_ERROR", "$", f"manifest YAML parse failed: {exc}")


def _validate_manifest_structure(raw: dict) -> list:
    """BL-04: type/structure contract for the manifest containers. Provenance fields
    (scan_id/source_commit/...) may be absent — validate_scan_bundle marks that
    INCOMPLETE; here we only reject ill-typed structure (never silently coerced)."""
    issues: list = []
    arts = raw.get("artifacts")
    if arts is not None:
        if not isinstance(arts, dict):
            issues.append(_issue("TYPE_MISMATCH", "artifacts",
                                 "artifacts must be a mapping checker_id -> path"))
        else:
            for c, rel in arts.items():
                if not isinstance(rel, str):
                    issues.append(_issue("TYPE_MISMATCH", f"artifacts.{c}",
                                         "artifact path must be a string"))
    for mf in ("checker_versions", "checker_execution_status", "artifact_digests"):
        v = raw.get(mf)
        if v is not None and not isinstance(v, dict):
            issues.append(_issue("TYPE_MISMATCH", mf, f"{mf} must be a mapping keyed by checker_id"))
    for lf in ("profiles", "module_coverage", "required_checkers"):
        v = raw.get(lf)
        if v is not None and (not isinstance(v, list) or not all(isinstance(x, str) for x in v)):
            issues.append(_issue("TYPE_MISMATCH", lf, f"{lf} must be a list of strings"))
    pid = raw.get("project_id")
    if pid is not None and not isinstance(pid, str):
        issues.append(_issue("TYPE_MISMATCH", "project_id", "project_id must be a string"))
    cc = raw.get("coverage_complete")
    if cc is not None and not isinstance(cc, bool):
        issues.append(_issue("TYPE_MISMATCH", "coverage_complete", "coverage_complete must be a boolean"))
    return issues


def _artifact_path_escape(rel: str) -> bool:
    """Lexical rejection of absolute / drive / UNC / parent-escape artifact paths."""
    return (rel == "" or rel.startswith("/") or rel.startswith("//") or "\\" in rel
            or bool(re.match(r"^[A-Za-z]:", rel)) or rel == ".." or rel.startswith("../")
            or "/../" in rel)


def load_scan_bundle(manifest_path: Any, *, artifact_dir: Any = None) -> tuple:
    """Load a ScanManifest YAML + its referenced checker artifacts into a ScanBundle.
    Returns (bundle_or_None, issues).

    BL-04 hardening: safe YAML (safe_load + recursive-alias + duplicate-key + python-tag
    rejection), manifest structure validation, artifact path containment (no absolute /
    drive / UNC / parent-escape), external-symlink rejection, JSON root must be a mapping,
    and every failure is a structured issue. A GLOBAL manifest failure (unparseable /
    ill-structured) yields a None bundle (no trusted lifecycle conclusion). A SINGLE
    artifact failure only affects that checker — other valid artifacts are still loaded
    (never discarded). A scan_id is never fabricated (task §6)."""
    yaml = loader_mod.yaml
    p = Path(str(manifest_path))
    if yaml is None:
        return None, (_issue("YAML_DEPENDENCY_MISSING", "$", "PyYAML is required"),)
    if not p.is_file():
        return None, (_issue("MANIFEST_NOT_FOUND", "$", f"scan manifest not found: {p}", ENVIRONMENT),)
    try:
        text = p.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        return None, (_issue("MANIFEST_READ_ERROR", "$", f"cannot read manifest: {exc}", ENVIRONMENT),)
    # Safe-YAML pre-passes (reuse core.loader; same hardening as the baseline io).
    try:
        loader_mod._check_recursive_aliases(text)
    except loader_mod._RecursiveAliasError as exc:
        return None, (_issue("RECURSIVE_YAML_ALIAS", "$", str(exc)),)
    except yaml.YAMLError as exc:
        return None, (_manifest_yaml_issue(exc),)
    try:
        loader_mod._check_duplicate_keys(text)
    except loader_mod._DuplicateKeyError as exc:
        return None, (_issue("DUPLICATE_YAML_KEY", "$", str(exc)),)
    except yaml.YAMLError as exc:
        return None, (_manifest_yaml_issue(exc),)
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return None, (_manifest_yaml_issue(exc),)
    if raw is None:
        return None, (_issue("MANIFEST_EMPTY", "$", "scan manifest document is null"),)
    if not isinstance(raw, dict):
        return None, (_issue("NOT_A_MAPPING", "$", "scan manifest must be a YAML mapping"),)
    struct_issues = _validate_manifest_structure(raw)
    if struct_issues:
        return None, tuple(struct_issues)

    base = Path(os.path.abspath(str(artifact_dir if artifact_dir is not None else p.parent)))
    try:
        base_real = base.resolve()
    except OSError as exc:
        return None, (_issue("ARTIFACT_DIR_ERROR", "$", f"cannot resolve artifact dir: {exc}", ENVIRONMENT),)
    artifacts: dict = {}
    issues: list = []
    for checker, rel in (raw.get("artifacts") or {}).items():
        # rel is a string (guaranteed by structure validation).
        if _artifact_path_escape(rel):
            issues.append(_issue("ARTIFACT_PATH_ESCAPE", f"artifacts.{checker}",
                                 f"artifact path '{rel}' must be relative inside the artifact dir "
                                 f"(no absolute/drive/UNC/parent-escape)", PATH))
            continue
        ap = base / rel
        try:
            real = ap.resolve()
        except OSError as exc:
            issues.append(_issue("ARTIFACT_PATH_ERROR", f"artifacts.{checker}",
                                 f"cannot resolve artifact path: {exc}", ENVIRONMENT))
            continue
        if not real.is_relative_to(base_real):
            code = "ARTIFACT_EXTERNAL_SYMLINK" if ap.is_symlink() else "ARTIFACT_PATH_ESCAPE"
            issues.append(_issue(code, f"artifacts.{checker}",
                                 f"artifact '{rel}' resolves outside the artifact dir '{base_real}' "
                                 f"(external symlink / path escape rejected)", PATH))
            continue
        if not real.is_file():
            issues.append(_issue("ARTIFACT_NOT_FOUND", f"artifacts.{checker}",
                                 f"artifact file not found: {ap}", ENVIRONMENT))
            continue
        try:
            data = json.loads(real.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            issues.append(_issue("ARTIFACT_PARSE_ERROR", f"artifacts.{checker}",
                                 f"cannot parse artifact JSON: {exc}"))
            continue
        if not isinstance(data, dict):
            issues.append(_issue("ARTIFACT_ROOT_NOT_MAPPING", f"artifacts.{checker}",
                                 "artifact JSON root must be a mapping"))
            continue
        artifacts[checker] = data
    bundle = ScanBundle(
        project_id=raw.get("project_id"), scan_id=raw.get("scan_id"),
        source_commit=raw.get("source_commit"),
        working_tree_fingerprint=raw.get("working_tree_fingerprint"),
        scan_timestamp=raw.get("scan_timestamp"), coverage_complete=raw.get("coverage_complete"),
        profiles=tuple(raw.get("profiles") or ()), module_coverage=tuple(raw.get("module_coverage") or ()),
        required_checkers=(tuple(raw["required_checkers"])
                           if raw.get("required_checkers") is not None
                           else CHECKER_IDS),
        checker_versions=raw.get("checker_versions") or {},
        checker_execution_status=raw.get("checker_execution_status") or {},
        artifact_digests=raw.get("artifact_digests") or {}, artifacts=artifacts,
    )
    return bundle, tuple(issues)
