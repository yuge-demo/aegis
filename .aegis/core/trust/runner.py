"""WP-05 Trusted Runner toolkit — bundle generation, attestation, protected
ledger initialization, env injection and secret-safe diagnostics.

Layering (EQ-04/05): this module is the RUNNER side of the F1 trust boundary.
It does NOT own verification or ledger semantics — those stay single-owned by
``core.engine.approval_trust``:

    * HMAC attestation        -> reuses ``compute_attestation``
    * protected ledger        -> reuses ``ApprovalLedger`` (atomic SQLite)
    * authoritative verdict   -> ``load_trust_context`` (fail-closed)
    * key/bundle format rules -> reuses ``_parse_keys`` (no duplicate validation)

Security contract enforced here (card WP-05 §6):
    * a trust bundle carries PUBLIC keys only — never a private seed;
    * the runner secret is read from a protected source, never printed, never
      accepted on the command line, and redacted from any diagnostic/output;
    * protected stores (bundle file, ledger dir/file) must live OUTSIDE the
      project workspace, must not be group/world-writable, and must be owned by
      the trusted uid — checked explicitly, fail-closed on any violation;
    * ordinary project env vars are NOT a trust source: only an attested
      injection accepted by ``load_trust_context`` is authoritative.

DEV-ONLY WARNING: ``prepare_local_run`` (CLI ``run-local``) is a
development-verification helper. On a developer machine the same OS user owns
the secret, the bundle and the agent process, so step isolation is advisory
only. It is NOT a production trusted approval endpoint. Production trust must
come from a protected CI environment or an external approval service — see
docs/trusted-runner-manual.md.
"""
from __future__ import annotations

import json
import os
import secrets as _secrets
import stat
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from ..engine.approval_trust import (
    ApprovalLedger,
    TrustContext,
    _inside,
    _parse_keys,
    compute_attestation,
    load_trust_context,
)

# Error codes (machine-readable; CLI maps them to exit 2).
BUNDLE_INVALID = "BUNDLE_INVALID"
SECRET_MISSING = "SECRET_MISSING"
LEDGER_IN_PROJECT = "LEDGER_IN_PROJECT"
LEDGER_PERMISSION = "LEDGER_PERMISSION"
LEDGER_OWNER = "LEDGER_OWNER"
LEDGER_UNAVAILABLE = "LEDGER_UNAVAILABLE"
BUNDLE_IN_PROJECT = "BUNDLE_IN_PROJECT"
BUNDLE_PERMISSION = "BUNDLE_PERMISSION"
BUNDLE_OWNER = "BUNDLE_OWNER"
WORKDIR_IN_PROJECT = "WORKDIR_IN_PROJECT"

_REDACTED = "[REDACTED]"
# Never redact trivially short values (would corrupt unrelated text).
_MIN_REDACT_LEN = 8


class TrustRunnerError(Exception):
    """Runner-side setup failure; ``code`` is one of the constants above."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _canonical_json(data: Any) -> str:
    # Same canonical form the engine attests over (sort_keys, compact, unicode).
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _normalize_approvers(approvers: Mapping[str, Any]) -> Dict[str, Dict[str, str]]:
    out: Dict[str, Dict[str, str]] = {}
    for kid, v in dict(approvers).items():
        pub = v if isinstance(v, str) else (v.get("public_key") if isinstance(v, dict) else None)
        # Non-str keys become "" and fail the engine's hex validation (fail-closed).
        out[str(kid)] = {"public_key": pub if isinstance(pub, str) else ""}
    return out


def _validate_bundle(bundle: Mapping[str, Any]) -> None:
    """Validate via the ENGINE's format rules (single owner, EQ-05)."""
    try:
        _parse_keys(dict(bundle))
    except ValueError as exc:
        raise TrustRunnerError(BUNDLE_INVALID, f"invalid trust bundle: {exc}") from exc
    for field in ("source_identity", "trusted_run_id"):
        v = bundle.get(field)
        if not isinstance(v, str) or not v.strip():
            raise TrustRunnerError(BUNDLE_INVALID, f"{field} must be a non-empty string")
    if not bundle.get("ledger_path"):
        raise TrustRunnerError(BUNDLE_INVALID,
                               "ledger_path must reference a protected ledger")


def generate_bundle(approvers: Mapping[str, Any], *, source_identity: str,
                    trusted_run_id: str, ledger_path: Any,
                    revoked_approval_ids: Any = ()) -> Dict[str, Any]:
    """Build the PUBLIC trust bundle a trusted runner injects.

    ``approvers`` maps key_id -> public hex key (or {"public_key": hex}). Only
    PUBLIC keys are accepted here by contract: the private seed stays with the
    independent Approval Issuer and is never an input to the runner.
    """
    if not isinstance(approvers, Mapping) or not approvers:
        raise TrustRunnerError(BUNDLE_INVALID, "at least one trusted approver is required")
    if isinstance(revoked_approval_ids, (str, bytes)):
        raise TrustRunnerError(BUNDLE_INVALID, "revoked_approval_ids must be a list")
    bundle = {
        "trusted_approvers": _normalize_approvers(approvers),
        "revoked_approval_ids": [str(r) for r in (revoked_approval_ids or [])],
        "source_identity": source_identity,
        "trusted_run_id": trusted_run_id,
        "ledger_path": str(ledger_path) if ledger_path is not None else "",
    }
    _validate_bundle(bundle)
    return bundle


def attest_bundle(bundle: Mapping[str, Any], secret: str) -> str:
    """HMAC-SHA256 attestation over the canonical bundle (reuses the engine's
    ``compute_attestation`` — the runner identity is unforgeable without the
    protected secret). The secret is never logged or returned."""
    if not isinstance(secret, str) or not secret:
        raise TrustRunnerError(SECRET_MISSING, "runner secret is missing or empty")
    return compute_attestation(dict(bundle), secret)


def _check_dir(dir_path: Path, expected_uid: int, code_perm: str,
               code_owner: str) -> Dict[str, Any]:
    """Explicit permission + owner check on a protected directory (fail-closed).
    Group/world-writable => agent-modifiable => rejected regardless of uid."""
    st = dir_path.stat()
    if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise TrustRunnerError(code_perm,
                               f"protected dir {dir_path} is group/world-writable "
                               f"(mode {oct(stat.S_IMODE(st.st_mode))})")
    if st.st_uid != expected_uid:
        raise TrustRunnerError(code_owner,
                               f"protected dir {dir_path} owned by uid {st.st_uid}, "
                               f"trusted uid is {expected_uid}")
    # Tighten to owner-only when we own it (best effort; never loosen).
    if stat.S_IMODE(st.st_mode) != 0o700:
        os.chmod(dir_path, 0o700)
    return {"mode": oct(stat.S_IMODE(dir_path.stat().st_mode)),
            "owner_uid": dir_path.stat().st_uid}


def init_protected_ledger(path: Any, project_root: Optional[Any] = None, *,
                          expected_uid: Optional[int] = None) -> ApprovalLedger:
    """Initialize the protected consumption ledger (reuses ``ApprovalLedger``).

    Checks BEFORE creating anything: path outside the project; parent dir not
    group/world-writable and owned by the trusted uid (default: current euid).
    After the engine opens the SQLite store, the ledger file is tightened to
    0600. Any violation raises TrustRunnerError (fail-closed).
    """
    p = Path(path)
    root = Path(project_root) if project_root is not None else None
    uid = os.geteuid() if expected_uid is None else int(expected_uid)
    if _inside(p, root):
        raise TrustRunnerError(LEDGER_IN_PROJECT,
                               f"ledger path {p} is inside the project workspace")
    parent = p.parent
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _check_dir(parent, uid, LEDGER_PERMISSION, LEDGER_OWNER)
    if p.exists():
        st = p.stat()
        if st.st_uid != uid:
            raise TrustRunnerError(LEDGER_OWNER,
                                   f"ledger file {p} owned by uid {st.st_uid}, "
                                   f"trusted uid is {uid}")
        if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            raise TrustRunnerError(LEDGER_PERMISSION,
                                   f"ledger file {p} is group/world-writable")
    ledger = ApprovalLedger(p, root)
    if not ledger.available:
        raise TrustRunnerError(LEDGER_UNAVAILABLE,
                               f"protected ledger unavailable: {ledger.provenance}")
    # Tighten the store (and WAL sidecars) to owner-only.
    for suffix in ("", "-wal", "-shm"):
        f = Path(str(p) + suffix)
        if f.exists():
            os.chmod(f, 0o600)
    return ledger


def write_protected_bundle(bundle: Mapping[str, Any], path: Any,
                           project_root: Optional[Any] = None, *,
                           expected_uid: Optional[int] = None) -> Path:
    """Write the PUBLIC bundle to a protected file OUTSIDE the project.

    Refuses in-project paths, group/world-writable dirs/files and wrong owner.
    The file is created 0600. The bundle holds public keys only — writing it is
    safe to expose to the gate; the ATTESTATION (not the file) is what makes it
    authoritative.
    """
    _validate_bundle(bundle)
    p = Path(path)
    root = Path(project_root) if project_root is not None else None
    uid = os.geteuid() if expected_uid is None else int(expected_uid)
    if _inside(p, root):
        raise TrustRunnerError(BUNDLE_IN_PROJECT,
                               f"bundle path {p} is inside the project workspace")
    parent = p.parent
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    _check_dir(parent, uid, BUNDLE_PERMISSION, BUNDLE_OWNER)
    if p.exists():
        st = p.stat()
        if st.st_uid != uid:
            raise TrustRunnerError(BUNDLE_OWNER,
                                   f"bundle file {p} owned by uid {st.st_uid}, "
                                   f"trusted uid is {uid}")
        if st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            raise TrustRunnerError(BUNDLE_PERMISSION,
                                   f"bundle file {p} is group/world-writable")
    fd = os.open(str(p), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(_canonical_json(bundle))
    except BaseException:
        # Never leave a half-written trust artifact behind.
        try:
            p.unlink()
        except OSError:
            pass
        raise
    os.chmod(p, 0o600)  # umask may have stripped bits from the open mode
    return p


def build_injection_env(bundle: Mapping[str, Any], secret: str, *,
                        bundle_file: Optional[Any] = None,
                        owner_uid: Optional[int] = None) -> Dict[str, str]:
    """Build the env a trusted runner injects into the GATE step (engine only).

    Contains the runner secret BY DESIGN — the engine must recompute the HMAC.
    This dict must only ever be handed to the deterministic engine process,
    never to an agent-readable step, never printed. For a file source the
    trusted owner uid is pinned so the engine re-checks ownership.
    """
    _validate_bundle(bundle)
    attestation = attest_bundle(bundle, secret)
    env: Dict[str, str] = {
        "AEGIS_TRUST_RUNNER_SECRET": secret,
        "AEGIS_TRUST_PROVIDER_ATTESTATION": attestation,
        "AEGIS_APPROVAL_LEDGER": str(bundle["ledger_path"]),
    }
    if bundle_file is not None:
        env["AEGIS_TRUST_PROVIDER_FILE"] = str(bundle_file)
        env["AEGIS_TRUST_OWNER_UID"] = str(os.geteuid() if owner_uid is None
                                          else int(owner_uid))
    else:
        env["AEGIS_TRUST_PROVIDER"] = _canonical_json(bundle)
    return env


@dataclass(frozen=True)
class LocalRunSetup:
    """Result of a DEV-ONLY local trusted-run preparation. ``env`` contains the
    runner secret: pass it only to the engine subprocess, never print it."""
    env: Dict[str, str]
    bundle: Dict[str, Any]
    bundle_file: Path
    ledger_path: Path
    workdir: Path
    source_identity: str
    trusted_run_id: str


def prepare_local_run(approvers: Mapping[str, Any], *, project_root: Any,
                      workdir: Optional[Any] = None,
                      source_identity: str = "local-dev-trusted-runner",
                      trusted_run_id: Optional[str] = None,
                      secret: Optional[str] = None,
                      expected_uid: Optional[int] = None) -> LocalRunSetup:
    """DEV-ONLY end-to-end local setup: protected workdir + ledger + attested
    bundle + injection env. NOT a production trusted approval endpoint — the
    same OS user owns everything here, so isolation is advisory only.

    The workdir defaults to a fresh OS-temp dir (outside the project). A
    caller-supplied workdir inside the project is refused. If no secret is
    supplied, an ephemeral one is generated IN MEMORY (never written to disk,
    never printed).
    """
    root = Path(project_root)
    uid = os.geteuid() if expected_uid is None else int(expected_uid)
    if workdir is None:
        wd = Path(tempfile.mkdtemp(prefix="aegis-trust-dev-"))
    else:
        wd = Path(workdir)
    if _inside(wd, root):
        raise TrustRunnerError(WORKDIR_IN_PROJECT,
                               f"workdir {wd} is inside the project workspace")
    wd.mkdir(mode=0o700, parents=True, exist_ok=True)
    _check_dir(wd, uid, LEDGER_PERMISSION, LEDGER_OWNER)
    run_id = trusted_run_id or ("local-" + uuid.uuid4().hex)
    dev_secret = secret if secret else _secrets.token_hex(32)
    ledger = init_protected_ledger(wd / "ledger.db", root, expected_uid=uid)
    assert ledger.path is not None  # available=True implies a concrete path
    ledger_path = Path(ledger.path)
    ledger._close()  # release the probe connection; the engine reopens on demand
    bundle = generate_bundle(approvers, source_identity=source_identity,
                             trusted_run_id=run_id, ledger_path=ledger_path)
    bundle_file = write_protected_bundle(bundle, wd / "trust-bundle.json", root,
                                         expected_uid=uid)
    env = build_injection_env(bundle, dev_secret, bundle_file=bundle_file,
                              owner_uid=uid)
    return LocalRunSetup(env, bundle, bundle_file, ledger_path, wd,
                         source_identity, run_id)


def redact_secrets(text: str, values: Any) -> str:
    """Replace every occurrence of any protected value with [REDACTED].
    Used on diagnostics and on child-process output (defence in depth)."""
    out = text
    for v in values or ():
        if isinstance(v, str) and len(v) >= _MIN_REDACT_LEN:
            out = out.replace(v, _REDACTED)
    return out


def _protected_values(env: Mapping[str, str]) -> List[str]:
    """Values that must never appear in diagnostic output."""
    vals = [env.get("AEGIS_TRUST_RUNNER_SECRET", "")]
    return [v for v in vals if v]


def _file_facts(p: Path, root: Optional[Path],
                expected_uid: Optional[int]) -> Dict[str, Any]:
    facts: Dict[str, Any] = {"path": str(p), "exists": p.exists(),
                             "inside_project": _inside(p, root)}
    if p.exists():
        st = p.stat()
        facts.update({
            "mode": oct(stat.S_IMODE(st.st_mode)),
            "owner_uid": st.st_uid,
            "expected_owner_uid": expected_uid,
            "group_or_world_writable": bool(st.st_mode & (stat.S_IWGRP | stat.S_IWOTH)),
        })
    return facts


def diagnose(env: Optional[Mapping[str, str]] = None,
             project_root: Optional[Any] = None) -> Dict[str, Any]:
    """Secret-safe trust diagnostics.

    Reports the authoritative ``load_trust_context`` verdict (ok / provenance /
    reason), provider source facts (path, mode, owner, writability), ledger
    facts and presence-only flags for the secret/attestation. It NEVER echoes
    the runner secret, the attestation value or any private key material; as a
    final safeguard every string leaf is redacted against the protected values.
    Read-only: an absent ledger file is reported, never created.
    """
    env = os.environ if env is None else env
    root = Path(project_root) if project_root is not None else None
    ctx: TrustContext = load_trust_context(env, project_root=root)
    protected = _protected_values(env)

    report: Dict[str, Any] = {
        "trust_context": {
            "ok": ctx.ok,
            "provenance": ctx.provenance,
            "reason": ctx.reason,
            "source_identity": ctx.source_identity,
            "trusted_run_id": ctx.trusted_run_id,
            "approver_key_ids": sorted(ctx.keys),
            "ledger_path": ctx.ledger_path,
        },
        "runner_secret": {"present": bool(env.get("AEGIS_TRUST_RUNNER_SECRET"))},
        "attestation": {"present": bool(env.get("AEGIS_TRUST_PROVIDER_ATTESTATION"))},
        "provider": {"source": "absent"},
        "ledger": {"path": None},
        "warnings": [],
    }

    file_path = env.get("AEGIS_TRUST_PROVIDER_FILE")
    inline = env.get("AEGIS_TRUST_PROVIDER")
    expected_uid: Optional[int] = None
    owner_raw = env.get("AEGIS_TRUST_OWNER_UID")
    if owner_raw:
        try:
            expected_uid = int(owner_raw)
        except (ValueError, TypeError):
            report["warnings"].append("AEGIS_TRUST_OWNER_UID is not an integer")
    if file_path:
        p = Path(file_path)
        report["provider"] = {"source": "file",
                              "file": _file_facts(p, root, expected_uid)}
        if expected_uid is None:
            report["warnings"].append(
                "file source without AEGIS_TRUST_OWNER_UID: engine defaults to uid 0")
    elif inline:
        prov: Dict[str, Any] = {"source": "inline"}
        try:
            data = json.loads(inline)
            if isinstance(data, dict):
                keys, _ = _parse_keys(data)
                prov["key_ids"] = sorted(keys)
                prov["source_identity"] = data.get("source_identity", "")
                prov["trusted_run_id"] = data.get("trusted_run_id", "")
                prov["parse"] = "ok"
            else:
                prov["parse"] = "corrupt"
        except (ValueError, json.JSONDecodeError):
            prov["parse"] = "corrupt"  # never echo the raw inline content
        report["provider"] = prov

    ledger_path = ctx.ledger_path or env.get("AEGIS_APPROVAL_LEDGER")
    if ledger_path:
        lp = Path(ledger_path)
        facts: Dict[str, Any] = {"path": str(lp), "exists": lp.exists(),
                                 "inside_project": _inside(lp, root)}
        parent = lp.parent
        if parent.is_dir():
            st = parent.stat()
            facts["dir"] = {
                "mode": oct(stat.S_IMODE(st.st_mode)),
                "owner_uid": st.st_uid,
                "writable": os.access(parent, os.W_OK),
                "group_or_world_writable": bool(st.st_mode & (stat.S_IWGRP | stat.S_IWOTH)),
            }
        if lp.exists():
            # Opening an EXISTING store is read-safe; an absent one is never created.
            led = ApprovalLedger(lp, root)
            facts["available"] = led.available
            facts["provenance"] = led.provenance
            led._close()
        else:
            facts["available"] = False
            facts["provenance"] = "absent"
        report["ledger"] = facts

    if not ctx.ok:
        report["warnings"].append(
            f"trust context NOT ok ({ctx.reason}): HIGH/CRITICAL actions stay BLOCKED")

    # Defence in depth: no protected value may survive in any string leaf.
    def _scrub(node: Any) -> Any:
        if isinstance(node, str):
            return redact_secrets(node, protected)
        if isinstance(node, dict):
            return {k: _scrub(v) for k, v in node.items()}
        if isinstance(node, (list, tuple)):
            return [_scrub(v) for v in node]
        return node

    return _scrub(report)
