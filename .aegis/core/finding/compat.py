"""Legacy baseline-check compatibility shim (AEGIS P2-E.1, task §10).

``baseline-check.py`` is FROZEN by this task (§12). Its original
``normalize_arch_findings()`` / ``arch_edge_id()`` / ``hash_file()`` behavior must
remain available to old callers, protected by regression tests. This module is a
faithful behavioral replica of those functions so new code can obtain the legacy
edge format without importing the cwd-bound script.

IMPORTANT — this is the LEGACY edge format, distinct from canonical identity:
  * the legacy ``id`` is ``rule:source:target:target_type`` (a coarse string join);
  * the legacy ``hash`` field is a WHOLE-FILE sha256[:16].
Neither is the new ``finding_id``. The canonical identity algorithm
(``identity.py``) deliberately excludes whole-file hashes and coarse joins; the
whole-file hash appears ONLY here, in the legacy ``hash`` field, to preserve old
caller behavior byte-for-byte. The regression test asserts equality against the
real ``baseline-check`` functions on identical input.

``root`` is injectable for tests; it defaults to ``os.getcwd()`` to match the
script's module-level ``ROOT = os.getcwd()``.
"""

from __future__ import annotations

import hashlib
import os
from typing import Optional


def arch_edge_id(finding: dict) -> str:
    """Exact replica of baseline-check.arch_edge_id (baseline-check.py:128-130)."""
    return (f"{finding.get('rule', 'UNKNOWN')}:{finding.get('source_module', '?')}"
            f":{finding.get('target_module', '?')}:{finding.get('target_type', '?')}")


def hash_file(filepath: str, root: Optional[str] = None) -> str:
    """Exact replica of baseline-check.hash_file (baseline-check.py:142-149)."""
    base = root if root is not None else os.getcwd()
    if not filepath or not os.path.exists(os.path.join(base, filepath)):
        return "MISSING"
    try:
        with open(os.path.join(base, filepath), "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()[:16]
    except Exception:
        return "UNREADABLE"


def normalize_arch_findings(findings: list, root: Optional[str] = None) -> list:
    """Exact replica of baseline-check.normalize_arch_findings (baseline-check.py:86-102).

    Preserves the legacy KeyError behavior for missing ``rule`` / ``classification``
    (the original indexes ``f["rule"]`` / ``f["classification"]`` directly), so old
    callers see identical success AND identical failure semantics.
    """
    base = root if root is not None else os.getcwd()
    edges = []
    for f in findings:
        edge = {
            "id": arch_edge_id(f),
            "rule": f["rule"],
            "source": f.get("source_module", "unknown"),
            "target": f.get("target_module", "unknown"),
            "file": f.get("file", ""),
            "target_type": f.get("target_type", ""),
            "classification": f["classification"],
            "status": f.get("status", "EXISTING"),
            "hash": hash_file(f.get("file", ""), base),
        }
        edges.append(edge)
    return edges


def normalize_asset_findings(asset_json: dict, root: Optional[str] = None) -> list:
    """Exact replica of baseline-check.normalize_asset_findings (baseline-check.py:105-125).

    Note: the legacy code reads ``mf['referenced_path']`` while current asset
    artifacts emit ``reference``; the replica reproduces the legacy behavior
    verbatim (including that mismatch) rather than 'fixing' it, because old-caller
    compatibility — not correctness of the legacy format — is the contract here.
    """
    base = root if root is not None else os.getcwd()
    edges = []
    for ref_path, consumers in asset_json.get("reverse_index", {}).items():
        edges.append({
            "id": f"ASSET:{ref_path}",
            "type": "test_reference",
            "path": ref_path,
            "consumers": consumers,
            "consumer_count": len(consumers),
            "exists": os.path.exists(os.path.join(base, ref_path)),
        })
    for mf in asset_json.get("missing_fixtures", []):
        edges.append({
            "id": f"MISSING:{mf['referenced_path']}",
            "type": "missing_fixture",
            "path": mf["referenced_path"],
            "consumers": mf.get("consumers", []),
            "status": mf.get("status", "EXISTING"),
        })
    return edges
