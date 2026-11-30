"""WP-05 FINAL — Source Adapter (Trusted Core -> Untrusted Source -> Artifact).

The trusted governance engine scans an UNTRUSTED PR source tree as DATA only.
This adapter is the single, explicit boundary between the trusted engine and the
untrusted source_root:

  * it enumerates source files with lexical containment (never follows a symlink
    out of source_root, never reads outside it),
  * it builds a deterministic Source Manifest (relative path + sha256 + size per
    file, plus a manifest digest) so the Gate can prove the artifact corresponds
    to exactly the PR source that was scanned,
  * it records scan-integrity identity (trusted_core_sha / source_commit_sha /
    source_root / project_id / source_manifest_digest / scan_count / scan_status)
    as ADDITIVE report fields — the frozen Artifact Contract is not changed,
  * unreadable / empty / out-of-root conditions are surfaced as fail-closed
    statuses (BLOCKED / UNKNOWN), never silently skipped into a false PASS.

Nothing here executes PR code: files are read as bytes/text and hashed only.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Directories never treated as project source (build output / VCS / deps).
SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "target", "build", "dist",
    "__pycache__", ".venv", "venv", ".idea", ".gradle", ".aegis",
}

SOURCE_SUFFIXES = {
    ".java", ".xml", ".sql", ".kt", ".scala", ".groovy",
    ".properties", ".yml", ".yaml", ".json", ".py", ".js", ".ts",
    ".sh", ".bash", ".md", ".txt", ".gradle", ".pom",
}


class SourceEscapeError(ValueError):
    """A requested path resolves outside the untrusted source_root."""


def _sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def resolve_source_root(source_root: Any) -> Path:
    """Absolute, lexically-normalized source_root (no realpath: symlink/disk
    independence mirrors the loader's _norm contract)."""
    return Path(os.path.normpath(os.path.abspath(str(source_root))))


def ensure_within_source(path: Any, source_root: Any) -> Path:
    """Lexical containment: `path` must stay inside source_root. Rejects `..`
    escape and absolute paths outside the root. Does NOT resolve symlinks (the
    walker refuses to descend into symlinks, so lexical containment suffices)."""
    root = resolve_source_root(source_root)
    p = Path(os.path.normpath(os.path.abspath(str(path))))
    if p != root and root not in p.parents:
        raise SourceEscapeError(f"path escapes source_root: {p} not within {root}")
    return p


def iter_source_files(source_root: Any,
                      suffixes: Optional[set] = None,
                      all_files: bool = False) -> Tuple[List[Path], List[Dict[str, str]]]:
    """Walk source_root yielding regular files (data only). Returns (files,
    read_errors). Symlinks are NOT followed (a symlinked dir/file is recorded as
    an error rather than silently traversed out of the root). Unreadable entries
    are recorded, never silently dropped.

    WP-05: ``all_files=True`` enumerates EVERY regular file (no suffix whitelist)
    so binary resources / project assets are not silently omitted from the
    manifest; the default (False) preserves the historical suffix-scoped walk."""
    root = resolve_source_root(source_root)
    suffixes = SOURCE_SUFFIXES if suffixes is None else suffixes
    files: List[Path] = []
    errors: List[Dict[str, str]] = []
    if not root.is_dir():
        errors.append({"code": "SOURCE_ROOT_MISSING", "detail": str(root)})
        return files, errors
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        # prune skip dirs in-place; refuse symlinked dirs (record, do not follow)
        kept = []
        for d in dirnames:
            full = Path(dirpath) / d
            if d in SKIP_DIRS:
                continue
            if full.is_symlink():
                errors.append({"code": "SOURCE_SYMLINK_DIR", "detail": str(full)})
                continue
            kept.append(d)
        dirnames[:] = kept
        for fn in filenames:
            full = Path(dirpath) / fn
            if full.is_symlink():
                errors.append({"code": "SOURCE_SYMLINK_FILE", "detail": str(full)})
                continue
            if not all_files and suffixes is not None and full.suffix.lower() not in suffixes:
                continue
            files.append(full)
    files.sort()
    return files, errors


def build_source_manifest(source_root: Any,
                          files: Optional[List[Path]] = None,
                          all_files: bool = False) -> Dict[str, Any]:
    """Deterministic manifest of the untrusted source: per-file relpath/sha256/
    size + an aggregate digest. `files` may be a pre-enumerated subset (e.g. the
    exact files a checker scanned); otherwise the whole source tree is hashed.

    WP-05: ``all_files=True`` hashes EVERY regular file (full ordinary-file
    manifest, explicit SKIP_DIRS exclusions) and records each file's permission
    mode so a mode-only mutation during the scan window is detectable. The digest
    canon (path:sha256:size) is unchanged so historical digests are preserved."""
    root = resolve_source_root(source_root)
    if files is None:
        files, walk_errors = iter_source_files(root, all_files=all_files)
    else:
        walk_errors = []
        files = sorted(files)
    entries: List[Dict[str, Any]] = []
    read_errors: List[Dict[str, str]] = list(walk_errors)
    for f in files:
        try:
            p = ensure_within_source(f, root)
        except SourceEscapeError as exc:
            read_errors.append({"code": "SOURCE_ESCAPE", "detail": str(exc)})
            continue
        rel = os.path.relpath(str(p), str(root))
        try:
            data = p.read_bytes()
        except OSError as exc:
            read_errors.append({"code": "SOURCE_READ_FAILED", "detail": f"{rel}: {exc}"})
            continue
        entry: Dict[str, Any] = {"path": rel.replace(os.sep, "/"),
                                 "sha256": _sha256_bytes(data), "size": len(data)}
        if all_files:
            try:
                entry["mode"] = p.stat().st_mode & 0o7777
            except OSError:
                entry["mode"] = None
        entries.append(entry)
    entries.sort(key=lambda e: e["path"])
    canon = "\n".join(f"{e['path']}:{e['sha256']}:{e['size']}" for e in entries)
    digest = _sha256_bytes(canon.encode("utf-8"))
    return {
        "source_root": str(root),
        "file_count": len(entries),
        "files": entries,
        "manifest_digest": digest,
        "read_errors": read_errors,
        "all_files": all_files,
    }


def scan_integrity_block(*, trusted_core_sha: Optional[str],
                         source_commit_sha: Optional[str],
                         source_root: Any, project_id: str,
                         manifest: Dict[str, Any],
                         scan_count: int,
                         scan_status: str,
                         repository_id: Optional[str] = None,
                         base_sha: Optional[str] = None,
                         pr_number: Optional[str] = None) -> Dict[str, Any]:
    """Additive scan-integrity identity for an artifact report. Does NOT alter
    the frozen Artifact Contract required fields; the source Gate verifies these
    separately. scan_status is the checker's own execution status.

    WP-04: repository_id / base_sha / pr_number bind the artifact to the trusted
    PR identity (additive; default None preserves historical callers)."""
    return {
        "trusted_core_sha": trusted_core_sha,
        "source_commit_sha": source_commit_sha,
        "source_root": str(resolve_source_root(source_root)),
        "project_id": project_id,
        "source_manifest_digest": manifest.get("manifest_digest"),
        "source_file_count": manifest.get("file_count"),
        "checker_scan_count": scan_count,
        "scan_status": scan_status,
        "repository_id": repository_id,
        "base_sha": base_sha,
        "pr_number": pr_number,
    }


def assess_source_scan(manifest: Dict[str, Any], scan_count: int) -> Dict[str, Any]:
    """Fail-closed assessment of whether a real, non-empty, readable PR source
    scan occurred. Empty source / zero scan / read failures / escape attempts
    must yield BLOCKED or UNKNOWN — never a false PASS."""
    reasons: List[Dict[str, str]] = []
    if manifest.get("file_count", 0) == 0:
        reasons.append({"code": "SOURCE_EMPTY",
                        "detail": "no source files enumerated under source_root"})
    if scan_count == 0:
        reasons.append({"code": "ZERO_SCAN",
                        "detail": "checker scanned zero files"})
    for err in manifest.get("read_errors", []):
        code = err.get("code", "")
        if code in ("SOURCE_ESCAPE", "SOURCE_SYMLINK_DIR", "SOURCE_SYMLINK_FILE"):
            reasons.append({"code": "SOURCE_CONTAINMENT_VIOLATION", "detail": err.get("detail", "")})
        elif code == "SOURCE_READ_FAILED":
            reasons.append({"code": "SOURCE_READ_FAILED", "detail": err.get("detail", "")})
        elif code == "SOURCE_ROOT_MISSING":
            reasons.append({"code": "SOURCE_ROOT_MISSING", "detail": err.get("detail", "")})
    if reasons:
        # containment / missing root are hard BLOCKED; pure read failures UNKNOWN
        hard = any(r["code"] in ("SOURCE_CONTAINMENT_VIOLATION", "SOURCE_ROOT_MISSING",
                                 "SOURCE_EMPTY", "ZERO_SCAN") for r in reasons)
        return {"ok": False, "status": "BLOCKED" if hard else "UNKNOWN", "reasons": reasons}
    return {"ok": True, "status": "COMPLETED", "reasons": []}
