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
import unicodedata
from dataclasses import replace
from typing import Any, Optional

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


def normalize_rel_path(path: Optional[str], project_root: Optional[str] = None) -> Optional[str]:
    """Project-relative POSIX path, case preserved (task §4.5/§4.6).

    Accepts an already-relative artifact path or an absolute path under
    ``project_root``. Backslashes become '/', a leading './' is dropped, redundant
    separators collapse. Case is NEVER changed. Returns None for empty input.
    """
    if not path or not isinstance(path, str):
        return None
    p = unicodedata.normalize("NFC", path).replace("\\", "/")
    if project_root:
        root = unicodedata.normalize("NFC", str(project_root)).replace("\\", "/").rstrip("/")
        if p == root:
            return None
        if p.startswith(root + "/"):
            p = p[len(root) + 1:]
    while p.startswith("./"):
        p = p[2:]
    # collapse duplicate separators without touching case or '..' semantics
    parts = [seg for seg in p.split("/") if seg != ""]
    p = "/".join(parts)
    return p or None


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


def finding_id_from_logical_key(logical_key: dict) -> str:
    return _ID_PREFIX + _sha256(canonical_json(logical_key))


def relocation_fingerprint_from_logical_key(logical_key: dict) -> str:
    """Identity minus the resource path: stable across a file move (§7)."""
    reloc = {k: v for k, v in logical_key.items() if k != "resource_path"}
    return _RELOC_PREFIX + _sha256(canonical_json(reloc))


def assign_identity(finding: CanonicalFinding) -> CanonicalFinding:
    """Compute logical_key / finding_id / relocation_fingerprint for one draft.

    The adapter has already set ``identity.logical_key`` (the components) and a
    proposed ``identity_quality``. EXACT/DERIVED receive a finding_id; AMBIGUOUS/
    UNKNOWN keep finding_id=None. relocation_fingerprint is always computed when a
    logical_key exists, because it is only a candidate aid.
    """
    lk = finding.identity.logical_key
    if lk is None:
        return finding
    lk_dict = dict(lk)
    quality = finding.identity.identity_quality
    fid = finding_id_from_logical_key(lk_dict) if quality in (QUALITY_EXACT, QUALITY_DERIVED) else None
    reloc = relocation_fingerprint_from_logical_key(lk_dict)
    new_identity = replace(finding.identity, finding_id=fid, logical_key=lk_dict)
    return replace(finding, identity=new_identity, relocation_fingerprint=reloc)


def _raw_signature(finding: CanonicalFinding) -> str:
    return canonical_json(finding.raw)


def resolve_collisions(findings: list) -> tuple:
    """Order-independent semantic collision resolution (task §9).

    Returns ``(resolved_findings, collision_records)``.

    * Identical raw findings sharing a logical_key are duplicate input (§9-A) and
      collapse to a single finding (no silent loss — they ARE the same finding).
    * Distinct raw findings sharing a logical_key are a SEMANTIC_ANCHOR_COLLISION:
      every member is downgraded to AMBIGUOUS with finding_id=None, all raw payloads
      are retained, and a CollisionRecord is emitted. Nothing is merged (§9-G).
    * Two different logical_keys hashing to the same finding_id (a true SHA-256
      collision) are reported separately as SHA256_COLLISION and also downgraded.

    The result does not depend on input order: grouping is by canonical key and
    the kept duplicate / collision members are chosen deterministically.
    """
    by_key: dict = {}
    for f in findings:
        if f.identity.logical_key is None:
            continue
        key = canonical_json(f.identity.logical_key)
        by_key.setdefault(key, []).append(f)

    resolved: list = []
    collisions: list = []
    emitted_ids: dict = {}

    # deterministic iteration over groups regardless of input order
    for key in sorted(by_key):
        group = by_key[key]
        # stable, order-free ordering of members within a group
        members = sorted(group, key=lambda f: (_raw_signature(f), f.identity.identity_quality))
        signatures = {_raw_signature(f) for f in members}
        if len(members) == 1:
            chosen = members[0]
            resolved.append(chosen)
            if chosen.identity.finding_id:
                emitted_ids.setdefault(chosen.identity.finding_id, []).append(chosen)
            continue
        if len(signatures) == 1:
            # duplicate input of the same finding -> keep one deterministically
            chosen = members[0]
            resolved.append(chosen)
            if chosen.identity.finding_id:
                emitted_ids.setdefault(chosen.identity.finding_id, []).append(chosen)
            continue
        # distinct raw findings, same logical key -> semantic anchor collision
        lk = dict(members[0].identity.logical_key)
        attempted = finding_id_from_logical_key(lk)
        collisions.append(CollisionRecord(
            logical_key=lk,
            finding_id_attempted=attempted,
            collision_type="SEMANTIC_ANCHOR_COLLISION",
            members=tuple(f.raw for f in members),
            checker_id=members[0].identity.checker_id,
            project_id=members[0].identity.project_id,
        ))
        for f in members:
            downgraded = replace(
                f,
                identity=replace(f.identity, identity_quality=QUALITY_AMBIGUOUS, finding_id=None),
            )
            resolved.append(downgraded)

    # true SHA-256 collision: different logical keys, identical finding_id
    for fid, group in emitted_ids.items():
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
