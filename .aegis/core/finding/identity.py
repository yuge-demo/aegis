"""Deterministic Finding Identity algorithm (AEGIS P2-E.1, task §4/§5/§7/§8/§9).

Guarantees (task §4):
  1. deterministic canonical serialization (sorted-key compact JSON, not string
     concatenation — field separators cannot be ambiguous);
  2. explicit ``identity_version``;
  3. SHA-256;
  4. Unicode NFC normalization of every string component;
  5. project-relative POSIX paths;
  6. filesystem case semantics preserved (paths are NOT lower-cased);
  7. independent of finding input order (collision resolution is order-free);
  8. independent of unrelated code edits (line/column/file-hash/evidence excluded);
  9. independent of the scan working directory (no cwd / absolute machine path);
 10. same project + same problem -> same ID;
 11. different project_id -> isolated IDs.

Forbidden identity inputs (task §4): line number, column, timestamp, cwd, machine
absolute path, whole-file hash, evidence_digest, checker run duration. None of
these enter ``logical_key``.

Identity is computed ONLY for EXACT / DERIVED quality. AMBIGUOUS / UNKNOWN keep a
logical_key for human review but get ``finding_id = None`` so they can never be
auto-matched (task §8). ``relocation_fingerprint`` is the logical_key WITHOUT the
resource path: a MOVED-candidate aid, never a finding_id, never an auto-merge (§7).
"""

from __future__ import annotations

import hashlib
import os
import posixpath
import re
import unicodedata
from dataclasses import replace
from pathlib import PureWindowsPath
from typing import Any, Callable, Optional

from ..models import thaw
from .model import (
    IDENTITY_VERSION,
    QUALITY_AMBIGUOUS,
    QUALITY_DERIVED,
    QUALITY_EXACT,
    QUALITY_UNKNOWN,
    CanonicalFinding,
    CollisionRecord,
)

_ID_PREFIX = "afid1:"
_RELOC_PREFIX = "areloc1:"

# Components that participate in identity, in a fixed conceptual order. The
# serialization sorts keys, so insertion order does not matter; this tuple is the
# authoritative whitelist of what MAY enter an identity.
IDENTITY_COMPONENTS = (
    "identity_version",
    "project_id",
    "checker_id",
    "rule_id",
    "finding_kind",
    "module_id",
    "resource_path",
    "semantic_anchor",
    "target_entity",
    "operation",
)


def nfc(value: Any) -> Any:
    """Recursively Unicode-NFC-normalize every string in a JSON-like structure."""
    if isinstance(value, str):
        return unicodedata.normalize("NFC", value)
    if isinstance(value, dict):
        return {nfc(k): nfc(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [nfc(v) for v in value]
    return value


def _clean_relative(rel: str) -> Optional[str]:
    """Lexically normalize a project-relative POSIX path, preserving case (F-53).

    Returns None when the path escapes above the project root (``..``), is empty,
    or is absolute. A syntactically legal path is NOT proof of project containment.
    """
    rel = rel.replace("\\", "/")
    norm = posixpath.normpath(rel)
    if norm in (".", ""):
        return None
    if norm.startswith("/") or norm == ".." or norm.startswith("../"):
        return None
    return norm


def _resolve_real_no_loop(path: str) -> Optional[str]:
    """Fully resolve an ABSOLUTE path's symlinks (nested + parent-dir links),
    cwd-independent (F-58 §4). Returns None on a symlink loop. Non-existent
    components resolve lexically, so containment of plain relative artifact
    paths under a concrete root stays deterministic and historical IDs stable.
    """
    if not os.path.isabs(path):
        return None
    resolved = "/"
    pending = list(reversed([c for c in path.split("/") if c]))
    seen_links: set = set()
    hops = 0
    while pending:
        comp = pending.pop()
        if comp in (".", ""):
            continue
        if comp == "..":
            resolved = os.path.dirname(resolved.rstrip("/")) or "/"
            continue
        candidate = os.path.join(resolved, comp)
        if os.path.islink(candidate):
            if candidate in seen_links:
                return None                      # symlink loop -> UNKNOWN
            seen_links.add(candidate)
            hops += 1
            if hops > 256:
                return None                      # pathological chain -> UNKNOWN
            target = os.readlink(candidate)
            if os.path.isabs(target):
                resolved = "/"
            pending.extend(reversed([c for c in target.replace("\\", "/").split("/") if c]))
            continue
        resolved = candidate
    return os.path.normpath(resolved)


def _anchor_absolute_root(root: Optional[str], root_anchor: Optional[str]) -> Optional[str]:
    """Return a TRUSTED absolute real project root, or None (F-58 §3).

    Never uses os.getcwd(). An absolute root is resolved directly. A relative
    root is anchored ONLY through an explicit verified ``root_anchor`` (e.g. the
    config-file directory); without one it cannot be reliably anchored -> None.
    A machine environment is never used to infer project identity.
    """
    if not root:
        return None
    if os.path.isabs(root):
        return _resolve_real_no_loop(root)
    if root_anchor and os.path.isabs(root_anchor):
        anchor = _resolve_real_no_loop(root_anchor)
        if anchor is None:
            return None
        return _resolve_real_no_loop(os.path.normpath(os.path.join(anchor, root)))
    return None                                  # relative root, no verified anchor


def _contained(real_root: str, real_p: str) -> bool:
    """Component-aware containment — NOT a bare string startswith (F-58 §4.7/8).

    ``/project-other`` is NOT inside ``/project``; different drives never match.
    """
    if real_p == real_root:
        return False
    try:
        return os.path.commonpath([real_root, real_p]) == real_root
    except ValueError:
        return False


def _windows_drive_relative(path_slashed: str, root: Optional[str]) -> Optional[str]:
    """Windows drive containment via native path semantics (F-58 §5).

    Pure path semantics use PureWindowsPath: drive-letter comparison is
    case-insensitive (Windows filesystem semantics), path components keep their
    case, a different drive is never merged, and drive-root paths are handled.
    On a native Windows host (os.name == 'nt') real symlink / Junction targets
    are verified with realpath; on POSIX that real-target check is NOT_VERIFIED
    and only lexical drive semantics apply — never claimed as native verification.
    """
    pw = PureWindowsPath(path_slashed)
    if not pw.drive or not root:
        return None
    pr = PureWindowsPath(root)
    if not pr.drive:
        return None                              # POSIX root cannot contain a drive path
    if pw.drive.lower() != pr.drive.lower():
        return None                              # different drive
    if os.name == "nt":                          # native: verify real symlink/Junction target
        real_root = os.path.realpath(root)
        real_p = os.path.realpath(path_slashed)
        if not _contained(real_root, real_p):
            return None
    try:
        rel = pw.relative_to(pr)
    except ValueError:
        return None                              # not lexically under root
    return _clean_relative(rel.as_posix())


def _windows_contained(real_root: str, real_p: str) -> bool:
    """Component-aware Windows containment after native realpath resolution
    (F-59). Windows filesystem semantics are case-insensitive, so components are
    compared case-folded and the drive letter case-insensitively; this is NOT a
    bare string startswith (``C:/project-other`` is not inside ``C:/project``)
    and different drives never match. Used ONLY on a native Windows host.
    """
    pr = PureWindowsPath(real_root)
    pp = PureWindowsPath(real_p)
    if pr.drive.lower() != pp.drive.lower():
        return False
    rparts = [c.casefold() for c in pr.parts]
    pparts = [c.casefold() for c in pp.parts]
    if pparts == rparts:
        return False
    return pparts[:len(rparts)] == rparts


def _windows_root_relative(path_slashed: str, root: str) -> Optional[str]:
    """Normalize a RELATIVE artifact path under a Windows-drive project_root
    (F-59). The four checkers emit project-relative artifact paths, so a drive
    root such as ``C:/work/project`` must contain ``src/A.java`` rather than be
    unconditionally rejected.

    Lexical containment uses PureWindowsPath: the drive letter compares
    case-insensitively, components keep their case, ``relative_to`` (not a string
    prefix) enforces containment, and a ``..`` escape above the root is rejected.
    On a native Windows host (os.name == 'nt') the real symlink / Junction target
    is resolved with Windows-native ``os.path.realpath`` and containment verified
    with Windows component semantics — the POSIX ``_resolve_real_no_loop``
    resolver is NEVER used for a drive root. On POSIX only lexical drive semantics
    apply and real-target verification is NOT_VERIFIED (never claimed as native).
    The returned identity path stays project-relative POSIX format.
    """
    pr = PureWindowsPath(root)
    if not pr.drive or pr.drive.startswith("//"):
        return None                              # not a drive root / UNC namespace
    if path_slashed.startswith("/"):
        return None                              # POSIX absolute cannot sit under a drive root
    full = pr / path_slashed                     # PureWindowsPath join of a relative path
    try:
        rel = full.relative_to(pr)
    except ValueError:
        return None                              # not lexically under the root
    relposix = _clean_relative(rel.as_posix())
    if relposix is None:
        return None                              # .. escape / empty
    if os.name == "nt":                          # native: verify real symlink/Junction target
        real_root = os.path.realpath(root)
        real_full = os.path.realpath(str(full))
        if not _windows_contained(real_root, real_full):
            return None                          # external symlink / Junction escape
    return relposix


def normalize_rel_path(path: Optional[str], project_root: Optional[str] = None,
                       *, root_anchor: Optional[str] = None) -> Optional[str]:
    """Strict cross-platform project-relative POSIX normalization (F-53 / F-58 / F-59).

    Returns a case-preserved, NFC, project-root-relative POSIX path, or None
    (UNKNOWN) whenever project containment cannot be CONFIRMED:
      * absolute path outside the project root        -> None
      * ``..`` escaping above the project root          -> None
      * symlink (file/dir/nested) leaving the root      -> None
      * symlink loop                                    -> None
      * relative project_root with no verified anchor   -> None (never cwd-guessed)
      * Windows Drive-relative path (``C:foo``)          -> None (cwd-dependent)
      * Windows drive path not under the root drive     -> None
      * UNC path (``\\\\server\\share``)                  -> None (external namespace)
      * absolute path with no project_root to anchor    -> None

    A RELATIVE artifact path under a Windows-drive project_root (e.g.
    ``src/A.java`` under ``C:/work/project``) is contained via Windows path
    semantics (F-59); real symlink / Junction targets are verified only on a
    native Windows host, otherwise lexical PureWindowsPath semantics apply and
    real-target verification is NOT_VERIFIED.

    Containment is component-aware (os.path.commonpath), never a bare string
    startswith, so ``/project-other`` is not mistaken for ``/project``. Legal
    INTERNAL symlinks keep their lexical project-relative path (historical
    finding_id unchanged). Machine absolute paths never enter the logical_key.
    ``root_anchor`` is an optional verified absolute directory used to anchor a
    relative project_root; os.getcwd() is never consulted.
    """
    if not path or not isinstance(path, str):
        return None
    p = unicodedata.normalize("NFC", path)
    slashed = p.replace("\\", "/")

    # UNC path: //server/share/... — external namespace, containment unconfirmable.
    if slashed.startswith("//"):
        return None

    # Windows Drive-relative paths (for example ``C:foo``) are NOT ordinary
    # project-relative paths. Their meaning depends on the process' per-drive
    # current directory, so accepting them would make identity host/session
    # dependent. Reject them before either the absolute-drive or relative-root
    # routing branch. A drive-absolute path (``C:/foo``) remains valid.
    if re.match(r"^[A-Za-z]:(?!/)", slashed):
        return None

    root = None
    if project_root:
        root = unicodedata.normalize("NFC", str(project_root)).replace("\\", "/").rstrip("/")

    # Windows drive absolute: C:/...
    if re.match(r"^[A-Za-z]:/", slashed):
        return _windows_drive_relative(slashed, root)
    # Windows-drive project_root: a RELATIVE artifact path is contained via
    # Windows path semantics (F-59), not unconditionally rejected. A POSIX
    # absolute path cannot belong to a drive root (different namespace).
    if root and re.match(r"^[A-Za-z]:/", root):
        if slashed.startswith("/"):
            return None
        return _windows_root_relative(slashed, root)

    # POSIX absolute: /...
    if slashed.startswith("/"):
        real_root = _anchor_absolute_root(root, root_anchor)
        if real_root is None:
            return None
        real_p = _resolve_real_no_loop(slashed)
        if real_p is None or not _contained(real_root, real_p):
            return None                          # outside root / external symlink / loop
        if root and slashed.startswith(root + "/"):
            return _clean_relative(slashed[len(root) + 1:])
        return _clean_relative(os.path.relpath(real_p, real_root).replace("\\", "/"))

    # Relative path.
    if root is None:
        return _clean_relative(slashed)          # no root: lexical only, no containment claim
    real_root = _anchor_absolute_root(root, root_anchor)
    if real_root is None:
        return None                              # relative root unanchorable -> UNKNOWN (F-58 A)
    real_joined = _resolve_real_no_loop(os.path.join(real_root, slashed))
    if real_joined is None or not _contained(real_root, real_joined):
        return None                              # external / nested symlink escape / loop
    return _clean_relative(slashed)


def canonical_json(value: Any) -> str:
    """Deterministic, separator-safe serialization: NFC + sorted keys + compact.

    This is a *structured* serialization (JSON), so a field value containing ':'
    or '|' cannot be confused with a field boundary — unlike naive string joins.
    """
    import json
    return json.dumps(nfc(thaw(value)), sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def build_logical_key(
    *,
    project_id: str,
    checker_id: str,
    rule_id: Optional[str],
    finding_kind: str,
    module_id: Optional[str],
    resource_path: Optional[str],
    semantic_anchor: Any,
    target_entity: Optional[str],
    operation: Optional[str],
) -> dict:
    """Assemble the whitelisted identity components. ``semantic_anchor`` is a
    checker-specific structured mapping (never a line number)."""
    return {
        "identity_version": IDENTITY_VERSION,
        "project_id": project_id,
        "checker_id": checker_id,
        "rule_id": rule_id,
        "finding_kind": finding_kind,
        "module_id": module_id,
        "resource_path": resource_path,
        "semantic_anchor": nfc(semantic_anchor if semantic_anchor is not None else {}),
        "target_entity": target_entity,
        "operation": operation,
    }


def _sha256(payload: str) -> str:
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def finding_id_from_logical_key(logical_key: dict, digest: Callable[[str], str] = _sha256) -> str:
    """finding_id = prefix + digest(canonical_json(logical_key)).

    ``digest`` defaults to the production SHA-256 and is injectable ONLY so tests
    can force a controlled digest collision (F-56); the production algorithm is
    never altered to satisfy a test.
    """
    return _ID_PREFIX + digest(canonical_json(logical_key))


def relocation_fingerprint_from_logical_key(logical_key: dict) -> str:
    """Identity minus the resource path: stable across a file move (§7)."""
    reloc = {k: v for k, v in logical_key.items() if k != "resource_path"}
    return _RELOC_PREFIX + _sha256(canonical_json(reloc))


def assign_identity(finding: CanonicalFinding, digest: Callable[[str], str] = _sha256) -> CanonicalFinding:
    """Compute logical_key / finding_id / relocation_fingerprint for one draft.

    The adapter has already set ``identity.logical_key`` (the components) and a
    proposed ``identity_quality``. EXACT/DERIVED receive a finding_id; AMBIGUOUS/
    UNKNOWN keep finding_id=None. relocation_fingerprint is always computed when a
    logical_key exists, because it is only a candidate aid. ``digest`` is the
    injectable hash (default production SHA-256, F-56).
    """
    lk = finding.identity.logical_key
    if lk is None:
        return finding
    lk_dict = dict(lk)
    quality = finding.identity.identity_quality
    fid = finding_id_from_logical_key(lk_dict, digest) if quality in (QUALITY_EXACT, QUALITY_DERIVED) else None
    reloc = relocation_fingerprint_from_logical_key(lk_dict)
    new_identity = replace(finding.identity, finding_id=fid, logical_key=lk_dict)
    return replace(finding, identity=new_identity, relocation_fingerprint=reloc)


def _raw_signature(finding: CanonicalFinding) -> str:
    return canonical_json(finding.raw)


def resolve_collisions(findings: list, digest: Callable[[str], str] = _sha256) -> tuple:
    """Two-phase, order-independent identity registration (F-56, task §9).

    Phase 1 — semantic: group drafts by canonical logical_key.
      * Identical raw findings sharing a key are duplicate input (§9-A) and
        collapse to one (they ARE the same finding; no silent loss).
      * Distinct semantic objects sharing a key are a SEMANTIC_ANCHOR_COLLISION:
        EVERY member is downgraded to AMBIGUOUS / finding_id=None, all raw payloads
        retained, a CollisionRecord emitted. Nothing is merged (§9-G).
    Phase 2 — digest: recompute finding_id for every EXACT/DERIVED survivor with
    the (injectable) digest. Distinct logical_keys yielding the same finding_id are
    a SHA256_COLLISION: EVERY involved member is downgraded uniformly. No registry
    member is silently overwritten and the later arrival is never singled out —
    all participants degrade together.

    Returns ``(resolved_findings, collision_records)``. Independent of input order.
    """
    by_key: dict = {}
    no_key: list = []
    for f in findings:
        if f.identity.logical_key is None:
            no_key.append(f)
            continue
        by_key.setdefault(canonical_json(f.identity.logical_key), []).append(f)

    survivors: list = []
    collisions: list = []
    for key in sorted(by_key):
        members = sorted(by_key[key], key=lambda f: (_raw_signature(f), f.identity.identity_quality))
        signatures = {_raw_signature(f) for f in members}
        if len(signatures) == 1:
            survivors.append(members[0])           # single finding or identical duplicates
            continue
        lk = dict(members[0].identity.logical_key)
        collisions.append(CollisionRecord(
            logical_key=lk,
            finding_id_attempted=finding_id_from_logical_key(lk, digest),
            collision_type="SEMANTIC_ANCHOR_COLLISION",
            members=tuple(f.raw for f in members),
            checker_id=members[0].identity.checker_id,
            project_id=members[0].identity.project_id,
        ))
        for f in members:
            survivors.append(replace(f, identity=replace(
                f.identity, identity_quality=QUALITY_AMBIGUOUS, finding_id=None)))

    # Phase 2: recompute ids with the injectable digest; detect digest collisions.
    phase2: list = []
    by_id: dict = {}
    for f in survivors:
        if f.identity.identity_quality in (QUALITY_EXACT, QUALITY_DERIVED) and f.identity.logical_key is not None:
            fid = finding_id_from_logical_key(dict(f.identity.logical_key), digest)
            f = replace(f, identity=replace(f.identity, finding_id=fid))
            by_id.setdefault(fid, []).append(f)
        phase2.append(f)

    collided_ids = set()
    for fid in sorted(by_id):
        group = by_id[fid]
        keys = {canonical_json(f.identity.logical_key) for f in group}
        if len(keys) > 1:
            collisions.append(CollisionRecord(
                logical_key=None,
                finding_id_attempted=fid,
                collision_type="SHA256_COLLISION",
                members=tuple(f.raw for f in group),
                checker_id=group[0].identity.checker_id,
                project_id=group[0].identity.project_id,
            ))
            collided_ids.add(fid)

    resolved: list = []
    for f in phase2:
        if f.identity.finding_id is not None and f.identity.finding_id in collided_ids:
            resolved.append(replace(f, identity=replace(
                f.identity, identity_quality=QUALITY_AMBIGUOUS, finding_id=None)))
        else:
            resolved.append(f)
    resolved.extend(no_key)

    # order-free output: sort by (checker, logical_key canonical, raw signature)
    resolved.sort(key=lambda f: (
        f.identity.checker_id,
        canonical_json(f.identity.logical_key) if f.identity.logical_key is not None else "",
        _raw_signature(f),
    ))
    return tuple(resolved), tuple(collisions)


def relocation_candidates(before: list, after: list) -> tuple:
    """MOVED-candidate evidence ONLY (task §7 / AD-3).

    Pairs a before-finding and an after-finding that share a relocation_fingerprint
    but differ in resource_path. This NEVER merges, NEVER rewrites an old ID, and
    NEVER changes a finding_id — it only surfaces candidate associations for human
    confirmation in P2-E.2/E.3. Unconfirmable findings stay independent.
    """
    before_by_fp: dict = {}
    for f in before:
        if f.relocation_fingerprint:
            before_by_fp.setdefault(f.relocation_fingerprint, []).append(f)
    candidates = []
    for a in after:
        if not a.relocation_fingerprint:
            continue
        for b in before_by_fp.get(a.relocation_fingerprint, []):
            bp = b.location.file
            ap = a.location.file
            if bp != ap:
                candidates.append({
                    "relocation_fingerprint": a.relocation_fingerprint,
                    "before_finding_id": b.identity.finding_id,
                    "after_finding_id": a.identity.finding_id,
                    "before_path": bp,
                    "after_path": ap,
                    "checker_id": a.identity.checker_id,
                    "project_id": a.identity.project_id,
                    "status": "CANDIDATE_UNCONFIRMED",
                })
    candidates.sort(key=lambda c: (c["relocation_fingerprint"], str(c["before_path"]), str(c["after_path"])))
    return tuple(candidates)
