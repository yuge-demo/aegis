#!/usr/bin/env python3
"""AEGIS unified governance CLI (WP-H §1 unified entry).

One entry point over the unified engine. Subcommands:

    aegis run      Run governance (full or incremental), emit gate + evidence.
    aegis gate     Print the aggregated gate state for a config.
    aegis status   Show registered checkers and their applicability.
    aegis history  List, archive or restore trace visibility.
    aegis workspace  Preview or run local repositories.
    aegis dashboard  Export an offline history snapshot.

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

from core.baseline.model import AEGIS_VERSION  # noqa: E402
from core.engine.workspace import load_workspace, preview, workspace_report  # noqa: E402
from core.loader import load_config_or_raise  # noqa: E402
from core.engine.runtime_paths import validate_report_path  # noqa: E402
from core.engine.run import run_governance  # noqa: E402
from core.engine.dashboard import render_dashboard
from core.engine.history import history
from core.engine.evidence import write_evidence  # noqa: E402
from core.engine.approval import ApprovalRecord  # noqa: E402
from core.errors import ConfigValidationError  # noqa: E402


def _load_approval(path: str) -> ApprovalRecord:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("approval file must contain a JSON object")
    return ApprovalRecord.from_dict(data)


def _read_lines(path: str) -> list:
    content = Path(path).read_text(encoding="utf-8")
    if "\0" in content:
        return [name for name in content.split("\0") if name]
    return [ln.split("#", 1)[0].strip()
            for ln in content.splitlines()
            if ln.split("#", 1)[0].strip()]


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
        except (OSError, UnicodeError) as exc:
            print(f"AEGIS_CHANGED_FILES_ERROR: {exc}", file=sys.stderr)
            return 1
    diff_text = ""
    if getattr(args, "diff_file", None):
        try:
            diff_text = Path(args.diff_file).read_text(encoding="utf-8")
        except (OSError, UnicodeError) as exc:
            print(f"AEGIS_DIFF_ERROR: {exc}", file=sys.stderr)
            return 1
    try:
        if args.evidence:
            config = load_config_or_raise(Path(args.config))
            try:
                validate_report_path(config, Path(args.evidence))
            except (OSError, RuntimeError, ValueError) as exc:
                print(f"AEGIS_EVIDENCE_ERROR: {exc}", file=sys.stderr)
                return 3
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
            scope=getattr(args, "scope", "") or "", agent=args.agent,
            jobs=args.jobs, cache_dir=args.cache_dir)
    except (ConfigValidationError, OSError, ValueError, RuntimeError) as exc:
        print(f"AEGIS_CONFIG_ERROR: {exc}", file=sys.stderr)
        return 1
    if args.evidence:
        try:
            write_evidence(result.evidence, Path(args.evidence))
        except OSError as exc:
            print(f"AEGIS_EVIDENCE_ERROR: {exc}", file=sys.stderr)
            return 3
    if args.json:
        print(json.dumps(result.to_dict(), indent=2, ensure_ascii=False))
    else:
        print(f"AEGIS_GATE: {result.overall}")
        print(f"AEGIS_RISK: {result.risk_tier}")
        for o in result.outcomes:
            extra = f" ({o.reason})" if o.reason else ""
            print(f"  {o.checker_id:10s} {o.state:8s}{extra}")
        gaps = result.evidence.get("coverage", {}).get("asset", {}).get("test_scope_gaps")
        if gaps:
            print("AEGIS_TEST_SCOPE_GAPS: " + json.dumps(gaps, sort_keys=True))
        if result.approval_required and not result.approval_satisfied:
            print("AEGIS_APPROVAL: REQUIRED_NOT_SATISFIED")
        if result.issues:
            print("AEGIS_ISSUES: " + "; ".join(result.issues))
        if args.evidence:
            print(f"AEGIS_EVIDENCE: {args.evidence}")
    return result.exit_code


def cmd_workspace(args) -> int:
    try:
        result = workspace_report(args.workspace, args.action, project_jobs=args.project_jobs,
                                  jobs=args.jobs, mode=args.mode, cache_dir=args.cache_dir)
    except (ConfigValidationError, OSError, ValueError, RuntimeError) as exc:
        print(f"AEGIS_WORKSPACE_ERROR: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for project in result["projects"]:
            print(project["project_id"], project.get("overall", ""), project.get("run_id", ""))
            for check in project.get("checkers", []):
                print("  ", check["checker_id"], check.get("state") or check["action"], check["reason"] or "")
        if "overall" in result:
            print("AEGIS_WORKSPACE_GATE:", result["overall"])
    return result["exit_code"]


def cmd_dashboard(args) -> int:
    try:
        configs = load_workspace(args.workspace) if args.workspace else [load_config_or_raise(Path(args.config))]
        count = render_dashboard(configs, args.out, include_archived=args.all, title=args.title)
    except (ConfigValidationError, OSError, ValueError, RuntimeError) as exc:
        print(f"AEGIS_DASHBOARD_ERROR: {exc}", file=sys.stderr)
        return 1
    print(f"AEGIS_DASHBOARD: {args.out} ({count} runs)")
    return 0


def cmd_history(args) -> int:
    try:
        result = history(load_config_or_raise(Path(args.config)), include_archived=args.all,
                         action=args.action, keep=args.keep, run_id=args.run_id, apply=args.apply)
    except (ConfigValidationError, OSError, ValueError, RuntimeError) as exc:
        print(f"AEGIS_HISTORY_ERROR: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.action == "list":
        for row in result["runs"]:
            print(row["generated_at"], row["run_id"], row["overall_gate"],
                  "archived" if row["archived"] else "active")
        print(f"{len(result['runs'])} runs, {result['invalid']} invalid records")
    else:
        print(args.action, "applied" if args.apply else "preview", *result["selected"])
    return 0


def cmd_status(args) -> int:
    """Preview the same decisions as run without starting checkers or writing state."""
    try:
        cfg = load_config_or_raise(Path(args.config))
    except ConfigValidationError as exc:
        print(f"AEGIS_CONFIG_ERROR: {exc}", file=sys.stderr)
        return 1
    plans = preview(cfg)
    if args.json:
        print(json.dumps({"project_id": cfg.project_id, "checkers": [p.to_dict() for p in plans]},
                         indent=2, ensure_ascii=False))
        return 0
    print(f"AEGIS_PROJECT: {cfg.project_id}")
    for plan in plans:
        spec = plan.spec
        req = "required" if plan.effective_required else "optional"
        extra = f" ({plan.reason})" if plan.reason else ""
        print(f"  {spec.checker_id:10s} {req:8s} applicable={plan.applicable}  "
              f"{plan.action}{extra}  {spec.description}")
    return 0


def _baseline_module():
    """Load scripts/baseline-check.py as a module (hyphenated filename). Additive
    WP-02 adapter — the lifecycle logic lives in core.baseline.proposal, not here."""
    import importlib.util
    path = AEGIS_ROOT / "scripts" / "baseline-check.py"
    spec = importlib.util.spec_from_file_location("aegis_baseline_check", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load baseline-check module: {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def cmd_baseline(args) -> int:
    mod = _baseline_module()
    action = args.baseline_cmd
    if action == "propose":
        return mod.propose_baseline(args.config, getattr(args, "baseline_id", "baseline"),
                                    getattr(args, "out", None))
    if action == "review":
        return mod.review_proposal_cli(args.config, getattr(args, "proposal", None),
                                       getattr(args, "action", "submit"), getattr(args, "actor", "human"),
                                       getattr(args, "reason", ""), getattr(args, "adjust", None))
    if action == "approve":
        return mod.approve_proposal_cli(args.config, getattr(args, "proposal", None),
                                        getattr(args, "approval", None), getattr(args, "actor", "human"))
    if action in ("apply", "recover"):
        return mod.apply_proposal_cli(args.config, args.proposal, args.actor, recover=action == "recover")
    if action == "compare":
        return mod.compare_baseline(args.config, getattr(args, "manifest", None))
    if action == "init":
        return 0 if mod.init_baseline() else 3
    print(f"AEGIS_BASELINE_UNKNOWN_ACTION: {action}", file=sys.stderr)
    return 2


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="aegis", description="AEGIS unified governance")
    p.add_argument("--version", action="version", version=f"AEGIS {AEGIS_VERSION}")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, *, inherit=False):
        sp.add_argument("--config", default=argparse.SUPPRESS if inherit else str(_default_config()))
        sp.add_argument("--json", action="store_true", default=argparse.SUPPRESS if inherit else False)

    def scheduling(sp):
        sp.add_argument("--mode", choices=["full", "incremental"], default="full")
        sp.add_argument("--jobs", type=int, default=1, help="parallel checkers per run (1-16)")
        sp.add_argument("--cache-dir", type=Path, help="private external cache for local incremental health scans")

    for name, description in (("run", "run governance checks"), ("gate", "aggregate gate state")):
        run = sub.add_parser(name, help=description)
        common(run)
        scheduling(run)
        run.add_argument("--only", default=None, help="comma-separated checker ids")
        run.add_argument("--tier", default="LOW", help="proposed risk tier (a floor)")
        run.add_argument("--trigger", action="append", help="hard-trigger key (repeatable)")
        run.add_argument("--principal", default="AI", choices=["AI", "HUMAN"])
        run.add_argument("--evidence", default=None, help="write evidence bundle to path")
        run.add_argument("--approval", default=None, help="validated ApprovalRecord JSON file")
        run.add_argument("--agent", default="aegis", help="trace attribution only")
        run.add_argument("--task-id", default="", help="task id the approval is bound to")
        run.add_argument("--scope", default="", help="operation scope the approval is bound to")
        run.add_argument("--changed-files", default=None, help="file of changed paths (auto risk)")
        run.add_argument("--diff-file", default=None, help="file with unified diff (auto risk)")
        run.set_defaults(func=cmd_run)

    workspace = sub.add_parser("workspace", help="plan or run a local project set")
    workspace.add_argument("action", choices=("status", "run"))
    workspace.add_argument("--workspace", type=Path, required=True)
    workspace.add_argument("--project-jobs", type=int, default=1, help="concurrent projects (1-8)")
    workspace.add_argument("--json", action="store_true")
    scheduling(workspace)
    workspace.set_defaults(func=cmd_workspace)

    dashboard = sub.add_parser("dashboard", help="write an offline HTML snapshot of run history")
    target = dashboard.add_mutually_exclusive_group()
    target.add_argument("--config", default=str(_default_config()))
    target.add_argument("--workspace", type=Path)
    dashboard.add_argument("--out", type=Path, required=True)
    dashboard.add_argument("--title", default="工程质量总览")
    dashboard.add_argument("--all", action="store_true", help="include archived runs")
    dashboard.set_defaults(func=cmd_dashboard)

    hist = sub.add_parser("history", help="list completed runs or preview reversible archiving")
    common(hist)
    hist.add_argument("action", nargs="?", default="list", choices=("list", "archive", "restore"))
    hist.add_argument("--all", action="store_true", help="include archived records")
    hist.add_argument("--keep", type=int, default=20, help="keep newest N runs active")
    hist.add_argument("--run-id", default="", help="archived run to restore")
    hist.add_argument("--apply", action="store_true", help="change visibility, preserving evidence")
    hist.set_defaults(func=cmd_history)

    status = sub.add_parser("status", help="show checkers and applicability")
    common(status)
    status.set_defaults(func=cmd_status)

    # WP-02 (P2-E.3): approval-gated Baseline lifecycle. Additive registration only;
    # delegates to scripts/baseline-check.py -> core.baseline.proposal.
    baseline = sub.add_parser("baseline", help="baseline lifecycle (propose/review/approve/apply/recover/compare/init)")
    common(baseline)
    bsub = baseline.add_subparsers(dest="baseline_cmd", required=True)

    bp = bsub.add_parser("propose", help="generate a Baseline Proposal from the real scan")
    bp.add_argument("--baseline-id", dest="baseline_id", default="baseline")
    bp.add_argument("--out", default=None, help="proposal output path")
    bp.set_defaults(func=cmd_baseline)

    br = bsub.add_parser("review", help="submit/reject/adjust a proposal")
    br.add_argument("--proposal", default=None)
    br.add_argument("--action", default="submit", choices=["submit", "reject", "adjust"])
    br.add_argument("--actor", default="human")
    br.add_argument("--reason", default="")
    br.add_argument("--adjust", default=None, help="JSON list of adjustments")
    br.set_defaults(func=cmd_baseline)

    ba = bsub.add_parser("approve", help="trusted HUMAN approval of a proposal")
    ba.add_argument("--proposal", default=None)
    ba.add_argument("--approval", default=None, help="signed ApprovalRecord YAML/JSON file")
    ba.add_argument("--actor", default="human")
    ba.set_defaults(func=cmd_baseline)

    for action, help_text in (("apply", "apply an approved proposal to the formal baseline"),
                              ("recover", "finish an interrupted publication with the original approval")):
        bap = bsub.add_parser(action, help=help_text)
        bap.add_argument("--proposal", default=None)
        bap.add_argument("--actor", default="human")
        bap.set_defaults(func=cmd_baseline)

    bc = bsub.add_parser("compare", help="read-only lifecycle compare")
    bc.add_argument("--manifest", default=None)
    bc.set_defaults(func=cmd_baseline)

    bi = bsub.add_parser("init", help="approval-gated init (no formal write; AD-2 flow is propose)")
    bi.set_defaults(func=cmd_baseline)

    # Each action accepts --config/--json after the action word (argparse subparsers
    # do not inherit parent options), e.g. `aegis baseline propose --config <path>`.
    for _action_parser in bsub.choices.values():
        common(_action_parser, inherit=True)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
