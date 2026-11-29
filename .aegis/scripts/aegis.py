#!/usr/bin/env python3
"""AEGIS unified governance CLI (WP-H §1 unified entry).

One entry point over the unified engine. Subcommands:

    aegis run      Run governance (full or incremental), emit gate + evidence.
    aegis gate     Print the aggregated gate state for a config.
    aegis status   Show registered checkers and their applicability.

This is a thin, real adapter over core.engine.run_governance — the execution
logic, fail-closed semantics, risk grading and approval all live in the engine,
not here. Exit codes mirror the gate contract:
    0  PASS / REVIEW / SKIPPED (nothing blocking)
    2  FAIL (confirmed blocking violation)
    3  BLOCKED / UNKNOWN (result not trustworthy)
    4  approval required but not satisfied
    1  configuration / usage error
"""
import argparse
import json
import sys
from pathlib import Path

AEGIS_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AEGIS_ROOT))

from core.engine import GateState, default_registry, full_registry  # noqa: E402
from core.engine.run import run_governance  # noqa: E402
from core.engine.evidence import write_evidence  # noqa: E402
from core.engine.approval import ApprovalRecord  # noqa: E402
from core.errors import ConfigValidationError  # noqa: E402


def _load_approval(path: str) -> ApprovalRecord:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("approval file must contain a JSON object")
    return ApprovalRecord.from_dict(data)


def _read_lines(path: str) -> list:
    return [ln.split("#", 1)[0].strip()
            for ln in Path(path).read_text(encoding="utf-8").splitlines()
            if ln.split("#", 1)[0].strip()]


def _exit_code(result) -> int:
    if result.approval_required and not result.approval_satisfied:
        return 4
    return {
        GateState.PASS: 0, GateState.REVIEW: 0, GateState.SKIPPED: 0,
        GateState.FAIL: 2, GateState.BLOCKED: 3, GateState.UNKNOWN: 3,
    }.get(result.overall, 3)


def _default_config() -> Path:
    return Path.cwd() / ".aegis" / "aegis-project.yaml"


def cmd_run(args) -> int:
    approval = None
    if getattr(args, "approval", None):
        try:
            approval = _load_approval(args.approval)
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            print(f"AEGIS_APPROVAL_ERROR: {exc}", file=sys.stderr)
            return 1
    changed_files = None
    if getattr(args, "changed_files", None):
        try:
            changed_files = _read_lines(args.changed_files)
        except OSError as exc:
            print(f"AEGIS_CHANGED_FILES_ERROR: {exc}", file=sys.stderr)
            return 1
    diff_text = ""
    if getattr(args, "diff_file", None):
        try:
            diff_text = Path(args.diff_file).read_text(encoding="utf-8")
        except OSError as exc:
            print(f"AEGIS_DIFF_ERROR: {exc}", file=sys.stderr)
            return 1
    try:
        result = run_governance(
            Path(args.config), mode=args.mode,
            only=args.only.split(",") if args.only else None,
            proposed_tier=args.tier,
            triggered_hard_triggers=args.trigger or [],
            acting_principal=args.principal,
            approval=approval,
            changed_files=changed_files,
            diff_text=diff_text,
            task_id=getattr(args, "task_id", "") or "",
            scope=getattr(args, "scope", "") or "",
            auto_risk=not getattr(args, "no_auto_risk", False))
    except ConfigValidationError as exc:
        print(f"AEGIS_CONFIG_ERROR: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    else:
        print(f"AEGIS_GATE: {result.overall}")
        print(f"AEGIS_RISK: {result.risk_tier}")
        for o in result.outcomes:
            extra = f" ({o.reason})" if o.reason else ""
            print(f"  {o.checker_id:10s} {o.state:8s}{extra}")
        if result.approval_required and not result.approval_satisfied:
            print("AEGIS_APPROVAL: REQUIRED_NOT_SATISFIED")
        if result.issues:
            print("AEGIS_ISSUES: " + "; ".join(result.issues))
    if args.evidence:
        out = Path(args.evidence)
        write_evidence(result.evidence, out)
        if not args.json:
            print(f"AEGIS_EVIDENCE: {out}")
    return _exit_code(result)


def cmd_gate(args) -> int:
    return cmd_run(args)


def cmd_status(args) -> int:
    try:
        from core.loader import load_config_or_raise
        cfg = load_config_or_raise(Path(args.config))
        tech = {k: {"enabled": (v.get("enabled", False) if hasattr(v, "get")
                                else getattr(v, "enabled", False))}
                for k, v in cfg.technology.items()}
    except ConfigValidationError as exc:
        print(f"AEGIS_CONFIG_ERROR: {exc}", file=sys.stderr)
        return 1
    reg = full_registry()
    print(f"AEGIS_PROJECT: {cfg.project_id}")
    for s in reg.all():
        applies = s.applicable(tech)
        req = "required" if s.required else "optional"
        print(f"  {s.checker_id:10s} {req:8s} applicable={applies}  {s.description}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="aegis", description="AEGIS unified governance")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("--config", default=str(_default_config()))
        sp.add_argument("--json", action="store_true")

    run = sub.add_parser("run", help="run governance checks")
    common(run)
    run.add_argument("--mode", choices=["full", "incremental"], default="full")
    run.add_argument("--only", default=None, help="comma-separated checker ids")
    run.add_argument("--tier", default="LOW", help="proposed risk tier (a floor)")
    run.add_argument("--trigger", action="append", help="hard-trigger key (repeatable)")
    run.add_argument("--principal", default="AI", choices=["AI", "HUMAN"])
    run.add_argument("--evidence", default=None, help="write evidence bundle to path")
    run.add_argument("--approval", default=None, help="validated ApprovalRecord JSON file")
    run.add_argument("--task-id", default="", help="task id the approval is bound to")
    run.add_argument("--scope", default="", help="operation scope the approval is bound to")
    run.add_argument("--changed-files", default=None, help="file of changed paths (auto risk)")
    run.add_argument("--diff-file", default=None, help="file with unified diff (auto risk)")
    run.add_argument("--no-auto-risk", action="store_true", help="disable automatic risk identification")
    run.set_defaults(func=cmd_run)

    gate = sub.add_parser("gate", help="aggregate gate state")
    common(gate)
    gate.add_argument("--mode", default="full")
    gate.add_argument("--only", default=None)
    gate.add_argument("--tier", default="LOW")
    gate.add_argument("--trigger", action="append")
    gate.add_argument("--principal", default="AI")
    gate.add_argument("--evidence", default=None)
    gate.set_defaults(func=cmd_gate)

    status = sub.add_parser("status", help="show checkers and applicability")
    common(status)
    status.set_defaults(func=cmd_status)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())