#!/usr/bin/env python3
"""business-check.py — AEGIS v1.1 WP-B business-invariant domain checker.

Evaluates the project's OPT-IN Business Invariant Registry against the
shared domain-checker contract consumed by the unified engine
(core/engine/scheduler.py) and the frozen gate classifier
(scripts/gate-check.py). This script is CLI + I/O orchestration only; all
governance logic lives in core/business (ADR-0005).

CLI:
    python3 scripts/business-check.py scan --config <aegis-project.yaml> \
        [--registry <path>] [--json] [--changed-files <file>]

Registry resolution:
- ``--registry`` given: that exact path; missing file -> BLOCKED (explicit
  intent, missing input is an error, fail-closed).
- otherwise ``<project_root>/.aegis/governance/registries/business.yaml``;
  missing file -> SKIPPED exit 0 (domain not adopted; never blocks).
- present but malformed -> BLOCKED exit 4 (never partially evaluated).

Artifact:
    <project_root>/.aegis/assessments/business/business-scan.json
    {"execution_status", "summary": {"scanned_files", "findings_count",
     "unknown_count", ...}, "findings": [{"id", "severity", "category",
     "message", "location"}], "impact": {...}, ...}

Exit codes (shared contract):
    0  COMPLETED / COMPLETED_WITH_FINDINGS (advisory-only) / SKIPPED
    2  blocking violations (gate FAIL)
    3  UNKNOWN — uncertain findings present (fail-closed, never PASS)
    4  BLOCKED — malformed registry, config failure, or I/O error

``--json`` prints the artifact JSON to stdout; otherwise a short summary.
``--changed-files`` (one project-relative path per line, '#' comments
allowed — e.g. ``git diff --name-only`` output) adds the change-impact
section listing invariants whose code_paths intersect the changed files.
Impact is informational and never changes the exit code.

GENERIC: no business-project hardcoding. Nothing in the registry or the
project config is ever executed (EQ-11); only existence probes and text
reads of linked files are performed.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

AEGIS_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AEGIS_DIR))

from core.errors import ConfigValidationError  # noqa: E402
from core.loader import load_config_or_raise  # noqa: E402
from core.business import (  # noqa: E402
    blocked_report,
    evaluate_registry,
    parse_registry,
    skipped_report,
)

DEFAULT_CONFIG_RELPATH = ".aegis/aegis-project.yaml"
REGISTRY_RELPATH = ".aegis/governance/registries/business.yaml"
ARTIFACT_RELPATH = ".aegis/assessments/business/business-scan.json"


def _relpath(target: Path, project_root: Path) -> str:
    try:
        return target.resolve().relative_to(project_root.resolve()).as_posix()
    except ValueError:
        return str(target)


def _write_artifact(project_root: Path, report: dict) -> Path:
    artifact = project_root / ARTIFACT_RELPATH
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return artifact


def _emit(report: dict, as_json: bool, artifact: Optional[Path]) -> None:
    if as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return
    summary = report["summary"]
    print(f"BUSINESS_SCAN: {report['execution_status']}")
    for reason in report.get("reasons", []):
        print(f"  reason: {reason}")
    if report.get("registry_path"):
        print(f"  registry: {report['registry_path']}")
    print(
        "  invariants={invariant_count} scanned_files={scanned_files} "
        "findings={findings_count} (blocking={blocking_count} "
        "advisory={advisory_count} unknown={unknown_count})".format(**summary)
    )
    if report["impact"]["impact_count"]:
        print(f"  change-impact: {report['impact']['impact_count']} invariant(s) touched")
    if artifact is not None:
        print(f"  artifact: {artifact}")


def _read_changed_files(path: Path) -> List[str]:
    entries: List[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            entries.append(line)
    return entries


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="business-check.py",
        description="AEGIS WP-B business-invariant checker (opt-in registry).",
    )
    parser.add_argument("mode", nargs="?", default="scan", choices=["scan"])
    parser.add_argument("--config", default=None,
                        help="path to aegis-project.yaml "
                             f"(default: <cwd>/{DEFAULT_CONFIG_RELPATH})")
    parser.add_argument("--registry", default=None,
                        help="explicit business invariant registry path "
                             f"(default: <project_root>/{REGISTRY_RELPATH})")
    parser.add_argument("--json", action="store_true",
                        help="print the full artifact JSON to stdout")
    parser.add_argument("--changed-files", default=None,
                        help="file with one changed path per line for the "
                             "change-impact section (informational)")
    args = parser.parse_args(argv)

    config_path = Path(args.config) if args.config \
        else Path.cwd() / DEFAULT_CONFIG_RELPATH

    # --- config (single authority: core.loader) -------------------------
    try:
        cfg = load_config_or_raise(config_path)
    except ConfigValidationError as exc:
        # Canonical layout: <root>/.aegis/aegis-project.yaml. Fall back to
        # that root so the BLOCKED artifact is still discoverable.
        fallback_root = config_path.resolve().parent.parent
        report = blocked_report(
            fallback_root, None,
            [f"CONFIG: {issue.code}: {issue.message} ({issue.field})"
             for issue in exc.issues],
        )
        try:
            artifact = _write_artifact(fallback_root, report)
        except OSError as write_exc:
            print(f"BUSINESS_SCAN: BLOCKED (artifact write failed: {write_exc})",
                  file=sys.stderr)
            return 4
        _emit(report, args.json, artifact)
        return report["exit_code"]

    project_root: Path = cfg.project_root
    declared_module_ids = [m.module_id for m in cfg.modules]

    # --- registry resolution (opt-in) ------------------------------------
    if args.registry:
        registry_path = Path(args.registry)
        if not registry_path.is_file():
            report = blocked_report(
                project_root, str(registry_path),
                [f"REGISTRY_NOT_FOUND: explicit --registry path does not exist: "
                 f"{registry_path}"],
            )
            artifact = _write_artifact(project_root, report)
            _emit(report, args.json, artifact)
            return report["exit_code"]
    else:
        registry_path = project_root / REGISTRY_RELPATH
        if not registry_path.is_file():
            report = skipped_report(
                project_root,
                "business invariant registry not adopted "
                f"(no {REGISTRY_RELPATH}); domain checker is opt-in",
            )
            artifact = _write_artifact(project_root, report)
            _emit(report, args.json, artifact)
            return report["exit_code"]

    registry_relpath = _relpath(registry_path, project_root)

    # --- changed files (optional, informational) --------------------------
    changed_files: Optional[List[str]] = None
    if args.changed_files:
        cf_path = Path(args.changed_files)
        try:
            changed_files = _read_changed_files(cf_path)
        except (OSError, UnicodeDecodeError) as exc:
            report = blocked_report(
                project_root, registry_relpath,
                [f"CHANGED_FILES_READ_ERROR: {exc}"],
            )
            artifact = _write_artifact(project_root, report)
            _emit(report, args.json, artifact)
            return report["exit_code"]

    # --- registry read + parse (fail-closed) ------------------------------
    try:
        text = registry_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        report = blocked_report(
            project_root, registry_relpath,
            [f"REGISTRY_READ_ERROR: {exc}"],
        )
        artifact = _write_artifact(project_root, report)
        _emit(report, args.json, artifact)
        return report["exit_code"]

    registry = parse_registry(text)
    report = evaluate_registry(
        registry, project_root, declared_module_ids, registry_relpath,
        changed_files=changed_files,
    )
    try:
        artifact = _write_artifact(project_root, report)
    except OSError as exc:
        print(f"BUSINESS_SCAN: BLOCKED (artifact write failed: {exc})",
              file=sys.stderr)
        return 4
    _emit(report, args.json, artifact)
    return report["exit_code"]


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # fail-closed: never crash into a fake PASS
        print(f"BUSINESS_SCAN: BLOCKED (unexpected error: {exc})", file=sys.stderr)
        sys.exit(4)
