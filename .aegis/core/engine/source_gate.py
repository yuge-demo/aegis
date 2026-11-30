"""WP-05 FINAL — Source Gate (artifact <-> source manifest correspondence).

Additive verification layered ON TOP of the frozen Artifact Contract
(core.engine.artifact.verify_artifact). It proves the trusted engine actually
scanned the expected UNTRUSTED PR source — not the trusted core, not an empty
tree, not a replayed/foreign artifact. Every failure is fail-closed (BLOCKED /
UNKNOWN); none can yield a false PASS.

Gate confirmations (task card §三):
  1. scanned the expected PR SHA           (source_commit_sha)
  2. scanned files belong to PR source_root (manifest containment)
  3. no silently-skipped unreadable files   (read_errors surfaced)
  4. no trusted-core files substituted      (source_root != trusted core)
  5. all required checkers executed         (required set vs outcomes)
  6. artifact corresponds to source manifest (digest equality)

Attack coverage (§五 21-28): manifest/scan mismatch, source_commit_sha mismatch,
manifest digest mismatch, missing required checker, zero-file scan, stale
run_id, foreign PR, source_root escape.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from .source_adapter import resolve_source_root


def _norm_sha(v: Any) -> str:
    return str(v or "").strip().lower()


def verify_source_artifact(
    artifact: Dict[str, Any],
    manifest: Dict[str, Any],
    *,
    expected_source_commit_sha: Optional[str] = None,
    expected_source_root: Any = None,
    expected_run_id: Optional[str] = None,
    expected_project_id: Optional[str] = None,
    expected_pr_number: Optional[str] = None,
    trusted_core_root: Any = None,
    required_checkers: Optional[List[str]] = None,
    executed_checkers: Optional[List[str]] = None,
    expected_base_sha: Optional[str] = None,
    expected_repository_id: Optional[str] = None,
    expected_trusted_core_sha: Optional[str] = None,
    expected_runtime_root: Any = None,
) -> Dict[str, Any]:
    """Verify a checker artifact against the untrusted source manifest + expected
    identity. Returns {ok, status, reasons}. ok=False -> status BLOCKED (hard
    identity/containment failures) or UNKNOWN (soft gaps). Never PASS on failure.
    """
    reasons: List[Dict[str, str]] = []
    integrity = artifact.get("source_integrity") or {}

    # (1) expected PR SHA
    if expected_source_commit_sha is not None:
        got = _norm_sha(integrity.get("source_commit_sha"))
        want = _norm_sha(expected_source_commit_sha)
        if not got:
            reasons.append({"code": "SOURCE_SHA_MISSING",
                            "detail": "artifact has no source_commit_sha"})
        elif got != want:
            reasons.append({"code": "SOURCE_SHA_MISMATCH",
                            "detail": f"artifact source_commit_sha {got} != expected {want}"})

    # WP-04 (1b): base SHA must match the trusted PR base.
    if expected_base_sha is not None:
        got_b = _norm_sha(integrity.get("base_sha"))
        want_b = _norm_sha(expected_base_sha)
        if not got_b:
            reasons.append({"code": "BASE_SHA_MISSING",
                            "detail": "artifact has no base_sha"})
        elif got_b != want_b:
            reasons.append({"code": "BASE_SHA_MISMATCH",
                            "detail": f"artifact base_sha {got_b} != expected {want_b}"})

    # WP-04 (1c): repository identity must match the trusted PR repository.
    if expected_repository_id is not None:
        got_r = str(integrity.get("repository_id") or "")
        if got_r != str(expected_repository_id):
            reasons.append({"code": "REPOSITORY_MISMATCH",
                            "detail": f"artifact repository_id {got_r} != expected {expected_repository_id}"})

    # WP-04 (1d): trusted core SHA must match the trusted runner core.
    if expected_trusted_core_sha is not None:
        got_c = _norm_sha(integrity.get("trusted_core_sha"))
        want_c = _norm_sha(expected_trusted_core_sha)
        if not got_c:
            reasons.append({"code": "TRUSTED_CORE_SHA_MISSING",
                            "detail": "artifact has no trusted_core_sha"})
        elif got_c != want_c:
            reasons.append({"code": "TRUSTED_CORE_SHA_MISMATCH",
                            "detail": "artifact trusted_core_sha != expected trusted core"})

    # (6) artifact <-> manifest digest correspondence
    art_digest = integrity.get("source_manifest_digest")
    man_digest = manifest.get("manifest_digest")
    if not art_digest:
        reasons.append({"code": "MANIFEST_DIGEST_MISSING",
                        "detail": "artifact has no source_manifest_digest"})
    elif art_digest != man_digest:
        reasons.append({"code": "MANIFEST_DIGEST_MISMATCH",
                        "detail": "artifact source_manifest_digest != scanned source manifest"})

    # (2)+(4) scanned files belong to source_root, not the trusted core
    src_root = integrity.get("source_root") or manifest.get("source_root")
    if expected_source_root is not None:
        want_root = str(resolve_source_root(expected_source_root))
        if str(resolve_source_root(src_root)) != want_root:
            reasons.append({"code": "SOURCE_ROOT_MISMATCH",
                            "detail": f"scanned source_root {src_root} != expected {want_root}"})
    if trusted_core_root is not None and src_root:
        core_p = resolve_source_root(trusted_core_root)
        scanned_p = resolve_source_root(src_root)
        # WP-04: the scan target must be distinct from the trusted core in BOTH
        # directions — scanning the core itself, a core SUBDIRECTORY, or a tree
        # that CONTAINS the core all substitute trusted code for the PR source.
        # (The former `core in scanned.split(os.sep)` test never matched a
        # subdirectory because a full path is never a single path component.)
        if (scanned_p == core_p or core_p in scanned_p.parents
                or scanned_p in core_p.parents):
            reasons.append({"code": "SCANNED_TRUSTED_CORE",
                            "detail": "scan target is the trusted core, not the PR source"})
    # WP-04: source_root must not overlap the isolated runtime root — artifacts
    # written into the scan target (or source drawn from the artifact store)
    # would let untrusted evidence contaminate itself.
    if expected_runtime_root is not None and src_root:
        rt_p = resolve_source_root(expected_runtime_root)
        scanned_p = resolve_source_root(src_root)
        if (scanned_p == rt_p or rt_p in scanned_p.parents
                or scanned_p in rt_p.parents):
            reasons.append({"code": "SOURCE_RUNTIME_OVERLAP",
                            "detail": "source_root overlaps the isolated runtime root"})
    # manifest file containment
    if src_root:
        root = resolve_source_root(src_root)
        for entry in manifest.get("files", []):
            rel = entry.get("path", "")
            joined = Path(os.path.normpath(os.path.join(str(root), rel)))
            if joined != root and root not in joined.parents:
                reasons.append({"code": "SOURCE_ROOT_ESCAPE",
                                "detail": f"manifest file escapes source_root: {rel}"})
                break

    # (3) no silent skip of unreadable files
    if manifest.get("read_errors"):
        reasons.append({"code": "SOURCE_READ_ERRORS",
                        "detail": f"{len(manifest['read_errors'])} source files unreadable/symlinked"})

    # zero-file / empty source
    if manifest.get("file_count", 0) == 0:
        reasons.append({"code": "SOURCE_EMPTY", "detail": "source manifest is empty"})
    scan_count = integrity.get("checker_scan_count", artifact.get("scan_count"))
    if scan_count == 0:
        reasons.append({"code": "ZERO_SCAN", "detail": "checker scanned zero files"})

    # stale run_id / foreign PR / foreign project
    if expected_run_id is not None and artifact.get("run_id") != expected_run_id:
        reasons.append({"code": "ARTIFACT_RUN_MISMATCH",
                        "detail": f"artifact run_id {artifact.get('run_id')} != expected {expected_run_id}"})
    if expected_project_id is not None and artifact.get("project_id") != expected_project_id:
        reasons.append({"code": "ARTIFACT_PROJECT_MISMATCH",
                        "detail": "artifact project_id != expected"})
    if expected_pr_number is not None:
        got_pr = str(integrity.get("pr_number") or artifact.get("pr_number") or "")
        if got_pr != str(expected_pr_number):
            reasons.append({"code": "ARTIFACT_PR_MISMATCH",
                            "detail": f"artifact PR {got_pr} != expected {expected_pr_number}"})

    # (5) all required checkers executed
    if required_checkers:
        executed = set(executed_checkers or [])
        missing = [c for c in required_checkers if c not in executed]
        if missing:
            reasons.append({"code": "REQUIRED_CHECKER_MISSING",
                            "detail": f"required checkers not executed: {', '.join(missing)}"})

    if reasons:
        hard_codes = {"SOURCE_SHA_MISMATCH", "MANIFEST_DIGEST_MISMATCH", "SOURCE_ROOT_MISMATCH",
                      "SCANNED_TRUSTED_CORE", "SOURCE_ROOT_ESCAPE", "SOURCE_EMPTY", "ZERO_SCAN",
                      "ARTIFACT_RUN_MISMATCH", "ARTIFACT_PROJECT_MISMATCH", "ARTIFACT_PR_MISMATCH",
                      "REQUIRED_CHECKER_MISSING", "BASE_SHA_MISMATCH", "REPOSITORY_MISMATCH",
                      "TRUSTED_CORE_SHA_MISMATCH", "SOURCE_RUNTIME_OVERLAP"}
        hard = any(r["code"] in hard_codes for r in reasons)
        return {"ok": False, "status": "BLOCKED" if hard else "UNKNOWN", "reasons": reasons}
    return {"ok": True, "status": "COMPLETED", "reasons": []}
