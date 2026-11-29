"""External approval trust root + protected consumption ledger (R1-B TRUST ROOT).

The trust root (trusted approver PUBLIC keys) and the anti-replay / revocation
ledger MUST live OUTSIDE the agent-modifiable project workspace. They are injected
by a trusted runner — CI Protected Variables/Secrets, an OS-protected key store, an
external KMS or an independent approval service — via environment configuration:

    AEGIS_APPROVAL_TRUST_ROOT        inline JSON/YAML trust root (CI secret)
    AEGIS_APPROVAL_TRUST_ROOT_FILE   path to a protected trust-root file (outside project)
    AEGIS_APPROVAL_LEDGER            path to a protected consumption/revocation ledger
    AEGIS_APPROVAL_MAX_VALIDITY_SECONDS   policy: max approval lifetime (default 86400)
    AEGIS_APPROVAL_CLOCK_SKEW_SECONDS     policy: allowed clock skew (default 60)

AEGIS Core only VERIFIES signatures against these public keys; it never holds a
private seed. The project's ``approval-trust.yaml`` may remain as a public-key
DECLARATION / key-id hint, but it is never the authority: an agent that can edit
project config cannot grant itself a trusted approver. Missing, corrupt, in-project
or otherwise unverifiable trust root / ledger => HIGH/CRITICAL stay BLOCKED.

This is deliberately one general injection interface plus reliable implementations
(env-injected secret and protected file); it is not a plugin framework for many
backends. External services that are not yet connected are reported as unavailable
so the caller fails closed rather than pretending approval is verifiable.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple

from ..loader import RegistryParseError, load_yaml_file

DEFAULT_MAX_VALIDITY_SECONDS = 86400   # 24h
DEFAULT_CLOCK_SKEW_SECONDS = 60


def _is_hex_pubkey(value: Any) -> bool:
    if not isinstance(value, str) or len(value) != 64:
        return False
    try:
        bytes.fromhex(value)
        return True
    except ValueError:
        return False


def _inside(path: Path, root: Optional[Path]) -> bool:
    if root is None:
        return False
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _parse_keys(data: Any) -> Tuple[Dict[str, str], Tuple[str, ...]]:
    """Extract key_id->pubkey and revoked approval_ids; raise on malformed keys."""
    if not isinstance(data, dict):
        raise ValueError("trust root must be a mapping")
    raw = data.get("trusted_approvers") or data.get("keys") or {}
    if not isinstance(raw, dict) or not raw:
        raise ValueError("trust root has no trusted_approvers")
    keys: Dict[str, str] = {}
    for kid, v in raw.items():
        pub = v if isinstance(v, str) else (v.get("public_key") if isinstance(v, dict) else None)
        if not _is_hex_pubkey(pub):
            raise ValueError(f"invalid public key for {kid}")
        keys[str(kid)] = str(pub)
    revoked = data.get("revoked_approval_ids") or []
    if not isinstance(revoked, (list, tuple)):
        raise ValueError("revoked_approval_ids must be a list")
    return keys, tuple(str(r) for r in revoked)


@dataclass(frozen=True)
class TrustRoot:
    keys: Dict[str, str] = field(default_factory=dict)
    provenance: str = "absent"
    ok: bool = False
    revoked: Tuple[str, ...] = ()


def load_trust_root(env: Optional[Mapping[str, str]] = None,
                    project_root: Optional[Any] = None) -> TrustRoot:
    """Load the EXTERNAL trust root. Never reads project config for authority.

    ok=False (fail-closed) when absent, corrupt, or pointed inside the project
    workspace (agent-modifiable). provenance records why, for audit/diagnostics.
    """
    env = os.environ if env is None else env
    root = Path(project_root) if project_root is not None else None
    inline = env.get("AEGIS_APPROVAL_TRUST_ROOT")
    file_path = env.get("AEGIS_APPROVAL_TRUST_ROOT_FILE")
    try:
        if inline:
            data = json.loads(inline)
            keys, revoked = _parse_keys(data)
            return TrustRoot(keys, "env-inline", True, revoked)
        if file_path:
            p = Path(file_path)
            if _inside(p, root):
                return TrustRoot({}, "in-project-rejected", False, ())
            if not p.is_file():
                return TrustRoot({}, "absent", False, ())
            data = load_yaml_file(p)
            keys, revoked = _parse_keys(data)
            return TrustRoot(keys, "protected-file", True, revoked)
    except (ValueError, RegistryParseError, OSError, json.JSONDecodeError):
        return TrustRoot({}, "corrupt", False, ())
    return TrustRoot({}, "absent", False, ())


class LedgerError(Exception):
    """Raised when the protected ledger cannot be read or written."""


class ApprovalLedger:
    """Protected consumption / revocation ledger (anti-replay), outside project.

    Stores consumed approval_ids + nonces (with an audit record) and a revocation
    list. If the backing protected store is unavailable the ledger reports
    ``available=False`` so the verifier fails closed — replay/revocation cannot be
    checked, therefore HIGH/CRITICAL must not proceed. A plain project-workspace
    JSON file is rejected as a backing store (agent-modifiable).
    """

    def __init__(self, path: Optional[Any], project_root: Optional[Any] = None):
        self.path: Optional[Path] = Path(path) if path else None
        self.available = False
        self.provenance = "absent"
        self._data: Dict[str, Any] = {"consumed": {}, "revoked": [], "nonces": []}
        if self.path is None:
            return
        root = Path(project_root) if project_root is not None else None
        if _inside(self.path, root):
            self.provenance = "in-project-rejected"
            return
        try:
            if self.path.exists():
                with open(self.path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                if not isinstance(data, dict):
                    self.provenance = "corrupt"
                    return
                self._data = {
                    "consumed": data.get("consumed") or {},
                    "revoked": list(data.get("revoked") or []),
                    "nonces": list(data.get("nonces") or []),
                }
            parent = self.path.parent
            if not parent.is_dir() or not os.access(parent, os.W_OK):
                self.provenance = "unwritable"
                return
            self.available = True
            self.provenance = "protected-file"
        except (OSError, ValueError, json.JSONDecodeError):
            self.provenance = "corrupt"
            self.available = False

    def is_revoked(self, approval_id: str) -> bool:
        return bool(approval_id) and approval_id in self._data["revoked"]

    def is_consumed(self, approval_id: str, nonce: str) -> bool:
        return (bool(approval_id) and approval_id in self._data["consumed"]) or \
               (bool(nonce) and nonce in self._data["nonces"])

    def consume(self, approval_id: str, nonce: str, action: str,
                change_digest: str, approver: str, now: float) -> None:
        """Record consumption atomically, preserving the audit trail."""
        if not self.available or self.path is None:
            raise LedgerError("protected approval ledger unavailable")
        self._data["consumed"][approval_id] = {
            "nonce": nonce, "action": action, "change_digest": change_digest,
            "approver": approver, "consumed_at": now,
        }
        if nonce and nonce not in self._data["nonces"]:
            self._data["nonces"].append(nonce)
        tmp = None
        try:
            fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), prefix=".ledger-")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self._data, fh, ensure_ascii=False, sort_keys=True)
            os.replace(tmp, self.path)
        except OSError as exc:
            if tmp and os.path.exists(tmp):
                os.unlink(tmp)
            raise LedgerError(f"cannot write ledger: {exc}") from exc


def load_ledger(env: Optional[Mapping[str, str]] = None,
                project_root: Optional[Any] = None) -> ApprovalLedger:
    env = os.environ if env is None else env
    return ApprovalLedger(env.get("AEGIS_APPROVAL_LEDGER"), project_root)


@dataclass(frozen=True)
class ApprovalPolicy:
    max_validity_seconds: int = DEFAULT_MAX_VALIDITY_SECONDS
    clock_skew_seconds: int = DEFAULT_CLOCK_SKEW_SECONDS


def load_approval_policy(env: Optional[Mapping[str, str]] = None) -> ApprovalPolicy:
    env = os.environ if env is None else env

    def _int(name: str, default: int) -> int:
        try:
            v = int(env.get(name, ""))
            return v if v > 0 else default
        except (ValueError, TypeError):
            return default

    return ApprovalPolicy(
        max_validity_seconds=_int("AEGIS_APPROVAL_MAX_VALIDITY_SECONDS",
                                  DEFAULT_MAX_VALIDITY_SECONDS),
        clock_skew_seconds=_int("AEGIS_APPROVAL_CLOCK_SKEW_SECONDS",
                                DEFAULT_CLOCK_SKEW_SECONDS),
    )
