#!/usr/bin/env python3
"""AEGIS WP-05 Trusted Runner CLI (runner-side tooling).

Subcommands:
    init-ledger   Initialize the protected consumption ledger (outside project,
                  permission + owner checked).
    gen-bundle    Generate the PUBLIC trust bundle into a protected file.
    attest        Compute the HMAC attestation of a bundle (reuses the engine's
                  compute_attestation). Reads the secret from an env var only.
    diagnose      Secret-safe trust diagnostics (presence/provenance/reason,
                  perms, owner, ledger writability). Never prints secrets.
    run-local     DEV-ONLY: prepare an attested local injection and run the
                  aegis gate with it. NOT a production trusted approval
                  endpoint — see docs/trusted-runner-manual.md.

Secret handling contract:
    * the runner secret is NEVER accepted as a command-line argument (argv is
      visible to other processes); it is read from an env var (--secret-env);
    * the private approval seed is NEVER an input to this tool — approvers are
      PUBLIC keys only;
    * no output (stdout/stderr/JSON) ever contains the runner secret; child
      process output is redacted against it as defence in depth.

Exit codes: 0 ok; 1 usage/input error; 2 trust setup refused (fail-closed);
run-local forwards the aegis gate exit code (0/2/3/4).
"""
import argparse
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

AEGIS_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AEGIS_ROOT))

from core.trust import runner as tr  # noqa: E402

DEV_ONLY_BANNER = ("AEGIS_TRUST_RUNNER: DEVELOPMENT-VERIFICATION ONLY — "
                   "not a production trusted approval endpoint.")


class _UsageError(Exception):
    pass


def _out(data: dict) -> None:
    print(json.dumps(data, ensure_ascii=False, sort_keys=True))


def _fail(code: str, message: str) -> int:
    print(json.dumps({"ok": False, "code": code, "error": message},
                     ensure_ascii=False), file=sys.stderr)
    return 2


def _resolve_approvers(args) -> dict:
    out: dict = {}
    for spec in getattr(args, "approver", None) or []:
        kid, sep, pub = spec.partition("=")
        if not sep or not kid.strip() or not pub.strip():
            raise _UsageError(f"--approver expects KEY_ID=PUBLIC_HEX, got {spec!r}")
        out[kid.strip()] = pub.strip()
    if getattr(args, "approvers_file", None):
        try:
            data = json.loads(Path(args.approvers_file).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise _UsageError(f"cannot read approvers file: {exc}") from exc
        if not isinstance(data, dict):
            raise _UsageError("approvers file must contain a JSON object")
        out.update(data)
    env_name = getattr(args, "approvers_env", None)
    if env_name:
        raw = os.environ.get(env_name)
        if raw:
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise _UsageError(f"${env_name} is not valid JSON: {exc}") from exc
            if not isinstance(data, dict):
                raise _UsageError(f"${env_name} must contain a JSON object")
            out.update(data)
    if not out:
        raise _UsageError("no trusted approvers provided: use --approver KEY_ID=HEX, "
                          "--approvers-file or --approvers-env (PUBLIC keys only)")
    return out


def _read_secret(secret_env: str, *, allow_ephemeral: bool = False):
    """Return (secret, source). Never prints the value."""
    secret = os.environ.get(secret_env)
    if secret:
        return secret, "env"
    if allow_ephemeral:
        import secrets as _s
        return _s.token_hex(32), "ephemeral-dev"
    raise tr.TrustRunnerError(
        tr.SECRET_MISSING,
        f"runner secret not found in ${secret_env}; set it from your protected "
        "secret store (never pass secrets on the command line)")


def cmd_init_ledger(args) -> int:
    ledger = tr.init_protected_ledger(args.path, args.project_root,
                                      expected_uid=args.owner_uid)
    p = Path(ledger.path)
    parent = p.parent
    info = {
        "ok": True,
        "path": str(p),
        "provenance": ledger.provenance,
        "dir_mode": oct(stat.S_IMODE(parent.stat().st_mode)),
        "dir_owner_uid": parent.stat().st_uid,
        "file_mode": oct(stat.S_IMODE(p.stat().st_mode)),
    }
    ledger._close()  # release the probe connection; the engine reopens on demand
    _out(info)
    return 0


def cmd_gen_bundle(args) -> int:
    approvers = _resolve_approvers(args)
    bundle = tr.generate_bundle(
        approvers, source_identity=args.source_identity,
        trusted_run_id=args.run_id, ledger_path=args.ledger,
        revoked_approval_ids=args.revoked or [])
    path = tr.write_protected_bundle(bundle, args.out, args.project_root,
                                     expected_uid=args.owner_uid)
    _out({"ok": True, "path": str(path),
          "source_identity": bundle["source_identity"],
          "trusted_run_id": bundle["trusted_run_id"],
          "approver_key_ids": sorted(bundle["trusted_approvers"]),
          "ledger_path": bundle["ledger_path"],
          "revoked_approval_ids": bundle["revoked_approval_ids"]})
    return 0


def cmd_attest(args) -> int:
    try:
        bundle = json.loads(Path(args.bundle).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise _UsageError(f"cannot read bundle: {exc}") from exc
    secret, _source = _read_secret(args.secret_env)
    attestation = tr.attest_bundle(bundle, secret)  # public HMAC; safe to print
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(attestation + "\n", encoding="utf-8")
        os.chmod(out, 0o600)
    _out({"ok": True, "attestation": attestation, "out": args.out})
    return 0


def cmd_diagnose(args) -> int:
    report = tr.diagnose(project_root=args.project_root)
    _out(report)
    return 0  # diagnostics report facts; the gate verdict lives in trust_context.ok


def _default_project_root(config: Path) -> Path:
    # Convention: <project>/.aegis/aegis-project.yaml
    if config.parent.name == ".aegis":
        return config.parent.parent
    return config.parent


def cmd_run_local(args) -> int:
    print(DEV_ONLY_BANNER, file=sys.stderr)
    approvers = _resolve_approvers(args)
    config = Path(args.config)
    project_root = Path(args.project_root) if args.project_root \
        else _default_project_root(config)
    secret, secret_source = _read_secret(args.secret_env, allow_ephemeral=True)
    setup = tr.prepare_local_run(
        approvers, project_root=project_root, workdir=args.workdir,
        source_identity=args.source_identity, trusted_run_id=args.run_id,
        secret=secret, expected_uid=args.owner_uid)
    summary = {
        "dev_only": True,
        "source_identity": setup.source_identity,
        "trusted_run_id": setup.trusted_run_id,
        "workdir": str(setup.workdir),
        "bundle_file": str(setup.bundle_file),
        "ledger_path": str(setup.ledger_path),
        "secret_source": secret_source,  # presence only; NEVER the value
    }
    print("AEGIS_TRUST_RUNNER: " + json.dumps(summary, ensure_ascii=False,
                                              sort_keys=True), file=sys.stderr)

    # Clean child env: drop any stale trust injection, then apply ONLY the
    # attested setup. The child is the deterministic engine (aegis.py), never
    # an agent step.
    child_env = {k: v for k, v in os.environ.items()
                 if not k.startswith("AEGIS_TRUST_")
                 and not k.startswith("AEGIS_APPROVAL_TRUST_ROOT")
                 and k != "AEGIS_APPROVAL_LEDGER"}
    child_env.update(setup.env)

    cmd = [sys.executable, str(AEGIS_ROOT / "scripts" / "aegis.py"), "run",
           "--config", str(config)]
    for flag, val in (("--mode", args.mode), ("--only", args.only),
                      ("--tier", args.tier), ("--principal", args.principal),
                      ("--approval", args.approval),
                      ("--changed-files", args.changed_files),
                      ("--diff-file", args.diff_file),
                      ("--task-id", args.task_id), ("--scope", args.scope),
                      ("--evidence", args.evidence)):
        if val:
            cmd += [flag, val]
    for t in args.trigger or []:
        cmd += ["--trigger", t]
    if args.json:
        cmd.append("--json")
    cmd += list(args.aegis_args or [])

    proc = subprocess.run(cmd, env=child_env, capture_output=True, text=True)
    protected = [secret]
    sys.stdout.write(tr.redact_secrets(proc.stdout, protected))
    sys.stderr.write(tr.redact_secrets(proc.stderr, protected))
    return proc.returncode


def _add_approver_args(sp, *, with_env_default=True):
    sp.add_argument("--approver", action="append", metavar="KEY_ID=PUBLIC_HEX",
                    help="trusted approver PUBLIC key (repeatable; never a private seed)")
    sp.add_argument("--approvers-file", default=None,
                    help="JSON object of approver PUBLIC keys (protected source)")
    sp.add_argument("--approvers-env",
                    default="AEGIS_TRUST_APPROVER_PUBLIC_KEYS" if with_env_default else None,
                    metavar="NAME",
                    help="env var holding the approver PUBLIC-key JSON (protected source)")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="aegis-trusted-runner",
        description="AEGIS WP-05 trusted-runner tooling (local runner is DEV-ONLY)")
    sub = p.add_subparsers(dest="cmd", required=True)

    il = sub.add_parser("init-ledger", help="initialize the protected ledger")
    il.add_argument("--path", required=True)
    il.add_argument("--project-root", default=os.getcwd())
    il.add_argument("--owner-uid", type=int, default=None)
    il.set_defaults(func=cmd_init_ledger)

    gb = sub.add_parser("gen-bundle", help="generate the public trust bundle file")
    _add_approver_args(gb)
    gb.add_argument("--source-identity", required=True)
    gb.add_argument("--run-id", required=True)
    gb.add_argument("--ledger", required=True, help="protected ledger path (outside project)")
    gb.add_argument("--out", required=True, help="protected bundle file path (outside project)")
    gb.add_argument("--project-root", default=os.getcwd())
    gb.add_argument("--owner-uid", type=int, default=None)
    gb.add_argument("--revoked", action="append", metavar="APPROVAL_ID")
    gb.set_defaults(func=cmd_gen_bundle)

    at = sub.add_parser("attest", help="HMAC-attest a bundle (secret from env only)")
    at.add_argument("--bundle", required=True)
    at.add_argument("--secret-env", default="AEGIS_TRUST_RUNNER_SECRET", metavar="NAME")
    at.add_argument("--out", default=None, help="write the raw attestation hex to this file")
    at.set_defaults(func=cmd_attest)

    dg = sub.add_parser("diagnose", help="secret-safe trust diagnostics")
    dg.add_argument("--project-root", default=os.getcwd())
    dg.set_defaults(func=cmd_diagnose)

    rl = sub.add_parser("run-local",
                        help="DEV-ONLY: attested local injection + aegis gate run")
    _add_approver_args(rl)
    rl.add_argument("--config", required=True)
    rl.add_argument("--project-root", default=None)
    rl.add_argument("--workdir", default=None,
                    help="protected workdir OUTSIDE the project (default: fresh OS-temp dir)")
    rl.add_argument("--source-identity", default="local-dev-trusted-runner")
    rl.add_argument("--run-id", default=None)
    rl.add_argument("--secret-env", default="AEGIS_TRUST_RUNNER_SECRET", metavar="NAME")
    rl.add_argument("--owner-uid", type=int, default=None)
    rl.add_argument("--mode", default=None)
    rl.add_argument("--only", default=None)
    rl.add_argument("--tier", default=None)
    rl.add_argument("--principal", default=None)
    rl.add_argument("--trigger", action="append")
    rl.add_argument("--approval", default=None)
    rl.add_argument("--changed-files", default=None)
    rl.add_argument("--diff-file", default=None)
    rl.add_argument("--task-id", default=None)
    rl.add_argument("--scope", default=None)
    rl.add_argument("--evidence", default=None)
    rl.add_argument("--json", action="store_true")
    rl.add_argument("aegis_args", nargs="*",
                    help="extra args forwarded to `aegis run` (after --)")
    rl.set_defaults(func=cmd_run_local)

    args = p.parse_args(argv)
    try:
        return args.func(args)
    except _UsageError as exc:
        print(f"AEGIS_TRUST_RUNNER_USAGE: {exc}", file=sys.stderr)
        return 1
    except tr.TrustRunnerError as exc:
        return _fail(exc.code, str(exc))


if __name__ == "__main__":
    sys.exit(main())
