"""External approval trust root + protected consumption ledger.

F1 (FINAL TRUST BOUNDARY HARDENING): the AUTHORITATIVE trust source is a
``TrustContext`` injected by a TRUSTED RUNNER — never plain project config and
never an unattested agent-set environment variable. The runner provides a trust
bundle (public keys + source identity + trusted run id + ledger reference) plus an
HMAC attestation keyed by a protected runner secret. The engine verifies the
attestation AND the source constraints (path outside the project, restrictive file
permissions, trusted owner uid). A forged inline root, an agent-owned file, an
in-project path, a swapped ledger reference or a missing/unverifiable attestation
all fail closed (``ok=False``) so HIGH/CRITICAL stay BLOCKED. The ledger reference
is taken FROM the attested bundle, so the agent cannot independently point the
ledger at a store it controls.

    AEGIS_TRUST_PROVIDER_FILE        protected trust-bundle file (outside project)
    AEGIS_TRUST_PROVIDER             inline trust bundle (CI protected secret)
    AEGIS_TRUST_RUNNER_SECRET        protected runner secret (CI protected variable)
    AEGIS_TRUST_PROVIDER_ATTESTATION hex HMAC-SHA256(secret, canonical(bundle))
    AEGIS_TRUST_OWNER_UID            trusted owner uid for the bundle file (default 0)

The boundary rests on the runner protecting its secret / bundle file from the
agent (CI protected variables, root-owned read-only files). The engine ENFORCES
verification and fails closed; it never holds an approval private seed.

F2: the consumption / revocation ledger is SQLite-backed so check-and-consume is
ATOMIC across processes (BEGIN IMMEDIATE + UNIQUE constraints). A plain
project-workspace JSON file is rejected as a backing store (agent-modifiable).

Legacy ``load_trust_root`` / ``load_ledger`` remain as low-level primitives (used
by isolated unit tests); ``run_governance`` uses the attested ``load_trust_context``.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import sqlite3
import stat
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
    """Low-level EXTERNAL trust-root primitive (legacy; not the run authority).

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


# --------------------------------------------------------------------------- #
# F1 — Trusted-runner Trust Provider (attested injection boundary)
# --------------------------------------------------------------------------- #
def _canonical_bundle(bundle: Any) -> str:
    return json.dumps(bundle, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_attestation(bundle: Any, secret: str) -> str:
    """HMAC-SHA256 over the canonical trust bundle, keyed by the runner secret.

    The trusted runner computes this; the engine recomputes and compares. An agent
    that cannot read the protected runner secret cannot forge a valid attestation
    for a bundle it controls.
    """
    return hmac.new(secret.encode("utf-8"),
                    _canonical_bundle(bundle).encode("utf-8"),
                    hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class TrustContext:
    keys: Dict[str, str] = field(default_factory=dict)
    source_identity: str = ""
    trusted_run_id: str = ""
    ledger_path: Optional[str] = None
    provenance: str = "absent"
    ok: bool = False
    revoked: Tuple[str, ...] = ()
    reason: str = "absent"


def load_trust_context(env: Optional[Mapping[str, str]] = None,
                       project_root: Optional[Any] = None) -> TrustContext:
    """Load the ATTESTED trust context injected by a trusted runner (F1).

    Fail-closed (ok=False) unless ALL hold: a provider source is present; a runner
    secret + attestation are present and the HMAC matches; source_identity and
    trusted_run_id are non-empty; for a file source the path is outside the project,
    the file is not group/world-writable and is owned by the trusted uid. The ledger
    reference is read from the attested bundle (not a separate agent-set variable).
    """
    env = os.environ if env is None else env
    root = Path(project_root) if project_root is not None else None
    inline = env.get("AEGIS_TRUST_PROVIDER")
    file_path = env.get("AEGIS_TRUST_PROVIDER_FILE")
    secret = env.get("AEGIS_TRUST_RUNNER_SECRET")
    attestation = env.get("AEGIS_TRUST_PROVIDER_ATTESTATION")

    def fail(reason: str, prov: str = "absent") -> TrustContext:
        return TrustContext({}, "", "", None, prov, False, (), reason)

    if not inline and not file_path:
        return fail("absent")
    if not secret or not attestation:
        return fail("attestation-missing", "unverified")
    try:
        if file_path:
            p = Path(file_path)
            if _inside(p, root):
                return fail("in-project-rejected", "in-project-rejected")
            if not p.is_file():
                return fail("absent")
            st = p.stat()
            if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
                return fail("permission-rejected", "permission-rejected")
            owner = env.get("AEGIS_TRUST_OWNER_UID")
            try:
                trusted_uid = int(owner) if owner else 0
            except (ValueError, TypeError):
                return fail("owner-rejected", "owner-rejected")
            if st.st_uid != trusted_uid:
                return fail("owner-rejected", "owner-rejected")
            data = load_yaml_file(p)
        else:
            data = json.loads(inline or "")
    except (ValueError, RegistryParseError, OSError, json.JSONDecodeError):
        return fail("corrupt", "corrupt")
    if not isinstance(data, dict):
        return fail("corrupt", "corrupt")
    expected = compute_attestation(data, secret)
    if not hmac.compare_digest(expected, str(attestation)):
        return fail("attestation-invalid", "unverified")
    source_identity = data.get("source_identity")
    trusted_run_id = data.get("trusted_run_id")
    if (not isinstance(source_identity, str) or not source_identity.strip()
            or not isinstance(trusted_run_id, str) or not trusted_run_id.strip()):
        return fail("source-unidentified", "unverified")
    try:
        keys, revoked = _parse_keys(data)
    except ValueError:
        return fail("corrupt", "corrupt")
    ledger_path = data.get("ledger_path")
    ledger_path = str(ledger_path) if ledger_path else None
    return TrustContext(keys, source_identity, trusted_run_id, ledger_path,
                        "trusted-runner", True, revoked, "ok")


# WP-06: distinct, machine-readable ledger failure semantics. Callers can branch on
# LedgerError.code instead of parsing prose. Messages are unchanged for compatibility.
LEDGER_UNAVAILABLE = "UNAVAILABLE"          # protected store absent / unwritable / corrupt
LEDGER_REVOKED = "REVOKED"                  # credential revoked before consumption
LEDGER_ALREADY_CONSUMED = "ALREADY_CONSUMED"  # approval_id single-use already spent
LEDGER_NONCE_REUSED = "NONCE_REUSED"        # anti-replay nonce already seen
LEDGER_WRITE_FAILED = "WRITE_FAILED"        # transaction / integrity / IO failure


class LedgerError(Exception):
    """Raised when the protected ledger cannot be read/written or a credential is replayed.

    ``code`` is one of the LEDGER_* semantics above (WP-06); defaults to WRITE_FAILED
    so legacy ``LedgerError(message)`` call sites keep working.
    """

    def __init__(self, message: str, code: str = LEDGER_WRITE_FAILED):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class PublicationIntent:
    """The one recoverable publication for a target. No signature or source data."""
    target: str
    credential_digest: str
    baseline_digest: str
    created_at: str
    completed: bool = False


class ApprovalLedger:
    """Protected SQLite consumption / revocation ledger (F2 atomic cross-process).

    Check-and-consume runs in a single ``BEGIN IMMEDIATE`` transaction with UNIQUE
    constraints on approval_id and nonce, so concurrent processes racing the same
    credential have exactly ONE winner. Revocation is checked before consumption.
    A write failure / corrupt / read-only / in-project store fails closed
    (``available=False`` or ``LedgerError``). Audit rows are preserved.
    """

    def __init__(self, path: Optional[Any], project_root: Optional[Any] = None):
        self.path: Optional[Path] = Path(path) if path else None
        self.available = False
        self.provenance = "absent"
        self._data: Dict[str, Any] = {"revoked": []}
        self._db: Optional[sqlite3.Connection] = None
        if self.path is None:
            return
        root = Path(project_root) if project_root is not None else None
        if _inside(self.path, root):
            self.provenance = "in-project-rejected"
            return
        parent = self.path.parent
        if not parent.is_dir() or not os.access(parent, os.W_OK):
            self.provenance = "unwritable"
            return
        try:
            self._db = sqlite3.connect(str(self.path), timeout=30)
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(
                "CREATE TABLE IF NOT EXISTS consumed("
                "approval_id TEXT PRIMARY KEY, nonce TEXT, action TEXT,"
                "change_digest TEXT, approver TEXT, consumed_at REAL);"
                "CREATE TABLE IF NOT EXISTS nonces(nonce TEXT PRIMARY KEY);"
                "CREATE TABLE IF NOT EXISTS revoked(approval_id TEXT PRIMARY KEY);"
                "CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY AUTOINCREMENT,"
                "approval_id TEXT, nonce TEXT, action TEXT, change_digest TEXT,"
                "approver TEXT, consumed_at REAL, event TEXT);"
                "CREATE TABLE IF NOT EXISTS baseline_publications("
                "target TEXT PRIMARY KEY, approval_id TEXT UNIQUE NOT NULL,"
                "credential_digest TEXT NOT NULL, baseline_digest TEXT NOT NULL,"
                "created_at TEXT NOT NULL, completed INTEGER NOT NULL DEFAULT 0);")
            # Probe writeability: a read-only / locked store must fail closed.
            self._db.execute("BEGIN IMMEDIATE")
            self._db.execute("ROLLBACK")
            self._data["revoked"] = [
                r[0] for r in self._db.execute("SELECT approval_id FROM revoked")]
            self.available = True
            self.provenance = "protected-sqlite"
        except sqlite3.DatabaseError:
            self.provenance = "corrupt"
            self.available = False
            self._close()
        except OSError:
            self.provenance = "unwritable"
            self.available = False
            self._close()

    def _close(self) -> None:
        if self._db is not None:
            try:
                self._db.close()
            except sqlite3.Error as exc:
                logging.getLogger(__name__).warning("Ledger close failed (%s), discarding connection",
                                                    type(exc).__name__)
            self._db = None

    def _rollback(self) -> None:
        if self._db is not None:
            try:
                self._db.execute("ROLLBACK")
            except sqlite3.Error as exc:
                logging.getLogger(__name__).error("Ledger rollback failed (%s), closing connection",
                                                  type(exc).__name__)
                self.available = False
                self._close()

    def is_revoked(self, approval_id: str) -> bool:
        if not approval_id:
            return False
        if approval_id in self._data["revoked"]:
            return True
        if self._db is not None:
            try:
                return self._db.execute(
                    "SELECT 1 FROM revoked WHERE approval_id=?",
                    (approval_id,)).fetchone() is not None
            except sqlite3.DatabaseError:
                return False
        return False

    def is_consumed(self, approval_id: str, nonce: str) -> bool:
        if self._db is None:
            return False
        try:
            if approval_id and self._db.execute(
                    "SELECT 1 FROM consumed WHERE approval_id=?",
                    (approval_id,)).fetchone():
                return True
            if nonce and self._db.execute(
                    "SELECT 1 FROM nonces WHERE nonce=?", (nonce,)).fetchone():
                return True
        except sqlite3.DatabaseError:
            return False
        return False

    def revoke(self, approval_id: str) -> None:
        """Record a revocation (takes priority over any later consumption)."""
        if not self.available or self._db is None or not approval_id:
            raise LedgerError("protected approval ledger unavailable", LEDGER_UNAVAILABLE)
        try:
            self._db.execute("INSERT OR IGNORE INTO revoked VALUES(?)", (approval_id,))
            self._db.execute(
                "INSERT INTO audit(approval_id,event,consumed_at) VALUES(?,?,?)",
                (approval_id, "revoke", 0.0))
            self._db.commit()
            if approval_id not in self._data["revoked"]:
                self._data["revoked"].append(approval_id)
        except sqlite3.DatabaseError as exc:
            raise LedgerError(f"cannot write ledger: {exc}", LEDGER_WRITE_FAILED) from exc

    def consume(self, approval_id: str, nonce: str, action: str,
                change_digest: str, approver: str, now: float, *,
                publication: Optional[PublicationIntent] = None) -> None:
        """Atomically check-and-consume; exactly one concurrent caller succeeds.

        Raises LedgerError on replay (duplicate approval_id / nonce), revocation,
        or any write failure — the caller fails closed. The audit trail is preserved.
        """
        if not self.available or self._db is None:
            raise LedgerError("protected approval ledger unavailable", LEDGER_UNAVAILABLE)
        try:
            self._db.execute("BEGIN IMMEDIATE")
            if self._db.execute("SELECT 1 FROM revoked WHERE approval_id=?", (approval_id,)).fetchone():
                self._rollback()
                raise LedgerError("approval revoked", LEDGER_REVOKED)
            if approval_id and self._db.execute(
                    "SELECT 1 FROM consumed WHERE approval_id=?",
                    (approval_id,)).fetchone():
                self._rollback()
                raise LedgerError("approval already consumed", LEDGER_ALREADY_CONSUMED)
            if nonce and self._db.execute(
                    "SELECT 1 FROM nonces WHERE nonce=?", (nonce,)).fetchone():
                self._rollback()
                raise LedgerError("nonce already used", LEDGER_NONCE_REUSED)
            self._db.execute(
                "INSERT INTO consumed VALUES(?,?,?,?,?,?)",
                (approval_id, nonce, action, change_digest, approver, now))
            if nonce:
                self._db.execute("INSERT OR IGNORE INTO nonces VALUES(?)", (nonce,))
            self._db.execute(
                "INSERT INTO audit(approval_id,nonce,action,change_digest,approver,"
                "consumed_at,event) VALUES(?,?,?,?,?,?,?)",
                (approval_id, nonce, action, change_digest, approver, now, "consume"))
            if publication is not None:
                # Only the latest authorized operation for this physical target can
                # resume. The original consumed, nonce and audit rows are permanent.
                self._db.execute(
                    "INSERT INTO baseline_publications(target, approval_id, credential_digest,"
                    "baseline_digest, created_at) VALUES(?,?,?,?,?) "
                    "ON CONFLICT(target) DO UPDATE SET approval_id=excluded.approval_id,"
                    "credential_digest=excluded.credential_digest, baseline_digest=excluded.baseline_digest,"
                    "created_at=excluded.created_at, completed=0",
                    (publication.target, approval_id, publication.credential_digest,
                     publication.baseline_digest, publication.created_at))
            self._db.execute("COMMIT")
        except sqlite3.IntegrityError as exc:
            self._rollback()
            if "nonces.nonce" in str(exc):
                code = LEDGER_NONCE_REUSED
            elif "consumed.approval_id" in str(exc):
                code = LEDGER_ALREADY_CONSUMED
            else:
                code = LEDGER_WRITE_FAILED
            raise LedgerError(f"ledger constraint failure: {exc}", code) from exc
        except sqlite3.DatabaseError as exc:
            self._rollback()
            raise LedgerError(f"cannot write ledger: {exc}", LEDGER_WRITE_FAILED) from exc

    def publication_intent(self, target: str, approval_id: str,
                           credential_digest: str) -> Optional[PublicationIntent]:
        """Require the exact consumed credential, never just a matching nonce."""
        if not self.available or self._db is None:
            raise LedgerError("protected approval ledger unavailable", LEDGER_UNAVAILABLE)
        try:
            row = self._db.execute(
                "SELECT p.baseline_digest, p.created_at, p.completed FROM baseline_publications p "
                "JOIN consumed c ON p.approval_id=c.approval_id "
                "WHERE p.target=? AND p.approval_id=? AND p.credential_digest=? "
                "AND NOT EXISTS (SELECT 1 FROM revoked WHERE approval_id=p.approval_id)",
                (target, approval_id, credential_digest)).fetchone()
        except sqlite3.DatabaseError as exc:
            raise LedgerError("cannot verify publication", LEDGER_UNAVAILABLE) from exc
        if row is None:
            return None
        return PublicationIntent(target, credential_digest, row[0], row[1], bool(row[2]))

    def complete_publication(self, target: str, approval_id: str) -> None:
        """Close the recovery window once the exact authorized snapshot is on disk."""
        if not self.available or self._db is None:
            raise LedgerError("protected approval ledger unavailable", LEDGER_UNAVAILABLE)
        try:
            with self._db:
                updated = self._db.execute(
                    "UPDATE baseline_publications SET completed=1 WHERE target=? AND approval_id=?",
                    (target, approval_id))
                if updated.rowcount != 1:
                    raise LedgerError("publication was superseded")
        except sqlite3.DatabaseError as exc:
            raise LedgerError("cannot confirm publication", LEDGER_WRITE_FAILED) from exc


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
