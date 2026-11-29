#!/usr/bin/env python3
"""AEGIS install / upgrade CLI (WP-I, ADR-0011).

Adoption entry for OTHER projects — a thin adapter over core.install (the
scaffold/doctor/lock/upgrade logic lives there, not here). This is NOT a
scheduled governance checker and is not registered in the engine.

Subcommands:
    init          Scaffold .aegis/ into --target; NEVER overwrites existing
                  files (AGENTS.md, config, hooks, CI, lock) — skip-with-report.
    validate      Validate --config via core.loader/core.validator (reused,
                  never reimplemented); structured issues, exit 0/1.
    doctor        Environment diagnosis: OK/MISSING per item, never crashes.
    version-lock  Read (default) or --write the AEGIS version lock in --target.
    upgrade       Migrate --target's config. DRY-RUN by default; --apply
                  backs up first, validates, and rolls back on any failure.
    rollback      Restore the latest (or --backup) upgrade backup.

Exit codes:
    0  success (init/doctor/validate ok; upgrade applied or up-to-date;
       dry-run plan computed)
    1  controlled failure (invalid config, missing required tool, missing
       config/lock/backup, upgrade rolled back, usage error)
"""
import argparse
import json
import sys
from pathlib import Path

AEGIS_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AEGIS_ROOT))

from core.install import (  # noqa: E402
    InitError, UpgradeError, apply_upgrade, compute_upgrade, doctor,
    init_project, read_lock, rollback, write_lock,
)
from core.loader import load_config  # noqa: E402


def _print_json(payload) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def cmd_init(args) -> int:
    report = init_project(args.target, project_id=args.project_id,
                          project_name=args.project_name,
                          git_hook=args.git_hook)
    if args.json:
        _print_json(report)
    else:
        for a in report["actions"]:
            print(f"AEGIS_INIT: {a['action']} {a['path']}")
        print(f"AEGIS_INIT: OK project_id={report['project_id']} "
              f"created={report['created']} skipped={report['skipped']}")
    return 0


def cmd_validate(args) -> int:
    result = load_config(args.config, check_environment=args.check_environment)
    if args.json:
        _print_json(result.to_dict())
    else:
        print(f"AEGIS_VALIDATE: {'OK' if result.ok else 'INVALID'} "
              f"config={args.config}")
        for i in result.issues:
            print(f"  [{i.category}/{i.code}] {i.field}: {i.message}")
    return 0 if result.ok else 1


def cmd_doctor(args) -> int:
    report = doctor()
    if args.json:
        _print_json(report)
    else:
        print(f"AEGIS_DOCTOR: {'OK' if report['ok'] else 'DEGRADED'}")
        for item in report["items"]:
            req = "required" if item["required"] else "optional"
            print(f"  {item['item']:16s} {item['status']:8s} ({req}) "
                  f"{item['detail']}")
    return 0 if report["ok"] else 1


def cmd_version_lock(args) -> int:
    if args.write:
        lock = write_lock(args.target, AEGIS_ROOT)
        if args.json:
            _print_json(lock)
        else:
            print(f"AEGIS_VERSION_LOCK: WRITTEN "
                  f"{args.target}/.aegis/state/aegis-version.lock")
            print(f"  aegis_version={lock['aegis_version']}")
        return 0
    lock = read_lock(args.target)
    if lock is None:
        print(f"AEGIS_VERSION_LOCK: MISSING "
              f"{args.target}/.aegis/state/aegis-version.lock", file=sys.stderr)
        return 1
    if args.json:
        _print_json(lock)
    else:
        print(f"AEGIS_VERSION_LOCK: OK aegis_version={lock['aegis_version']} "
              f"installed_at={lock['installed_at']}")
        print(f"  aegis_home={lock['aegis_home']}")
    return 0


def _plan_payload(plan):
    """Structured plan without the full file texts (diff carries the delta)."""
    return {k: v for k, v in plan.items()
            if k not in ("original_text", "migrated_text")}


def cmd_upgrade(args) -> int:
    plan = compute_upgrade(args.target)
    if not args.apply:
        if args.json:
            _print_json(_plan_payload(plan))
        else:
            print(f"AEGIS_UPGRADE: DRY_RUN status={plan['status']}")
            if plan.get("message"):
                print(f"  {plan['message']}")
            for i in plan.get("issues", []):
                print(f"  [{i['category']}/{i['code']}] {i['field']}: "
                      f"{i['message']}")
            if plan["status"] == "CHANGES_PLANNED":
                print(f"  migrations={','.join(plan['migrations_applied']) or '-'} "
                      f"config_changed={plan['config_changed']} "
                      f"lock_changed={plan['lock_changed']}")
                if plan["diff"]:
                    print(plan["diff"], end="")
                print("  (dry-run: nothing written; pass --apply to commit)")
        return 0 if plan["status"] in ("CHANGES_PLANNED", "UP_TO_DATE") else 1
    result = apply_upgrade(args.target, plan)
    if args.json:
        _print_json(result)
    else:
        print(f"AEGIS_UPGRADE: {result['status']}")
        if result["status"] == "APPLIED":
            print(f"  backup={result['backup_dir']}")
            for rel in result["changed"]:
                print(f"  CHANGED {rel}")
        elif result["status"] == "ROLLED_BACK":
            print(f"  error={result['error']}")
            print(f"  backup={result['backup_dir']} (restored)")
            for path in result.get("restored", []):
                print(f"  RESTORED {path}")
        else:
            print(f"  aegis_version={result['aegis_version']} (no changes needed)")
    return 0 if result["status"] in ("APPLIED", "UP_TO_DATE") else 1


def cmd_rollback(args) -> int:
    result = rollback(args.target, backup=args.backup)
    if args.json:
        _print_json(result)
    else:
        print(f"AEGIS_ROLLBACK: {result['status']} backup={result['backup_dir']}")
        for path in result["restored"]:
            print(f"  RESTORED {path}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(
        prog="aegis-install",
        description="AEGIS install / upgrade / engineering-delivery (WP-I)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("init", help="scaffold .aegis/ into a project (never overwrites)")
    sp.add_argument("--target", required=True, help="project directory")
    sp.add_argument("--project-id", default=None, help="slug id (default: target dir name)")
    sp.add_argument("--project-name", default=None, help="display name (default: dir name)")
    sp.add_argument("--git-hook", action="store_true",
                    help="also wire .git/hooks/pre-commit if absent (opt-in)")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_init)

    sp = sub.add_parser("validate", help="validate a project config (core.loader)")
    sp.add_argument("--config", default=str(Path.cwd() / ".aegis" / "aegis-project.yaml"))
    sp.add_argument("--check-environment", action="store_true",
                    help="also probe on-disk existence (roots, modules, profiles)")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_validate)

    sp = sub.add_parser("doctor", help="environment diagnosis (OK/MISSING, never crashes)")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_doctor)

    sp = sub.add_parser("version-lock", help="read (default) or write the AEGIS version lock")
    sp.add_argument("--target", required=True, help="project directory")
    sp.add_argument("--write", action="store_true", help="write/refresh the lock")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_version_lock)

    sp = sub.add_parser("upgrade", help="migrate a project (dry-run by default)")
    sp.add_argument("--target", required=True, help="project directory")
    sp.add_argument("--apply", action="store_true",
                    help="commit the migration (backup first, rollback on failure)")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_upgrade)

    sp = sub.add_parser("rollback", help="restore an upgrade backup (latest by default)")
    sp.add_argument("--target", required=True, help="project directory")
    sp.add_argument("--backup", default=None, help="specific backup directory")
    sp.add_argument("--json", action="store_true")
    sp.set_defaults(func=cmd_rollback)

    args = p.parse_args(argv)
    try:
        return args.func(args)
    except (InitError, UpgradeError, ValueError) as exc:
        # Controlled failures: structured message, non-zero exit, no traceback.
        print(f"AEGIS_INSTALL_ERROR: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 — never crash with a raw traceback
        print(f"AEGIS_INSTALL_ERROR: unexpected {type(exc).__name__}: {exc}",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())