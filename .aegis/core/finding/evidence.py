"""Semantic Evidence Digest (AEGIS P2-E.1, task §6 / AD-4).

The evidence digest is SEPARATE from the finding identity:
  * it is computed from the *semantic* evidence of a finding (the dependency
    symbol, the SQL statement / table / operation, the health signals, the asset
    reference / deletion provenance) — never from a whole-file hash;
  * it never contains an absolute machine path or a run timestamp;
  * the evidence is normalized (NFC + whitespace collapse + volatile line-number
    prefixes stripped) so unrelated edits do not change the digest, while a real
    change to the violating content does;
  * when no reliable semantic evidence exists, ``evidence_status = UNKNOWN`` and
    ``evidence_digest = None`` — there is NO whole-file-hash fallback (AD-4).

Because the digest is not part of ``logical_key``, changing evidence updates the
digest without changing the finding_id (task §13.5), and a semantic violation
change updates the digest (task §13.6).
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from typing import Any, Optional

from .identity import canonical_json
from .model import EVIDENCE_KNOWN, EVIDENCE_UNKNOWN

_EV_PREFIX = "aev1:"

# A leading "line 12:" / "L12:" / "[12]" style prefix is volatile display info, not
# semantic evidence; strip it so moving a violation within a file keeps the digest.
_LINE_PREFIX = re.compile(r"^\s*(?:line\s+\d+|L\d+|\[\d+\])\s*[:\]]?\s*", re.IGNORECASE)
_WS = re.compile(r"\s+")


def normalize_evidence_text(text: Optional[str]) -> Optional[str]:
    if text is None:
        return None
    if not isinstance(text, str):
        text = str(text)
    t = unicodedata.normalize("NFC", text)
    t = _LINE_PREFIX.sub("", t)
    t = _WS.sub(" ", t).strip()
    return t or None


def normalize_evidence(value: Any) -> Any:
    """Recursively normalize a semantic-evidence structure: strings are NFC +
    whitespace-collapsed + line-prefix-stripped; mappings/lists keep their shape.
    Numbers/booleans/None pass through (they are semantic signal values)."""
    if isinstance(value, str):
        return normalize_evidence_text(value)
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            nv = normalize_evidence(v)
            if nv is not None:          # a None-valued key carries no evidence
                out[k] = nv
        return out
    if isinstance(value, (list, tuple)):
        return [normalize_evidence(v) for v in value]
    return value


def evidence_digest(evidence: Any) -> Optional[str]:
    """SHA-256 over the canonical normalized semantic evidence. None when there is
    no reliable evidence (caller sets evidence_status=UNKNOWN). Never a file hash."""
    if evidence is None:
        return None
    if isinstance(evidence, (dict, list, tuple)) and len(evidence) == 0:
        return None
    if isinstance(evidence, str) and not evidence.strip():
        return None
    return _EV_PREFIX + hashlib.sha256(canonical_json(evidence).encode("utf-8")).hexdigest()


def has_reliable_evidence(evidence: Any) -> bool:
    if evidence is None:
        return False
    if isinstance(evidence, str):
        return bool(evidence.strip())
    if isinstance(evidence, (dict, list, tuple)):
        return len(evidence) > 0
    return True


def evidence_status_for(evidence: Any) -> str:
    return EVIDENCE_KNOWN if has_reliable_evidence(evidence) else EVIDENCE_UNKNOWN
