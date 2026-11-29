#!/usr/bin/env python3
"""debt-check — historical-issue & technical-debt governance checker (WP-E).

Opt-in domain checker over the project's technical-debt registry
(``<project_root>/.aegis/governance/registries/debt.yaml`` or ``--registry``).
Operationalizes EQ-16 (debt lifecycle) and EQ-15 (bounded exceptions):

  * registry structure validation (safe YAML, ids, enums, dates, duplicates);
  * lifecycle validation (legal status transitions, resolution evidence,
    overdue review dates);
  * reintroduction detection (a resolved debt's code pattern reappearing in
    the current tree — migration/refactoring cannot hide it);
  * exception expiry (expired active exception = blocking finding);
  * linkage integrity (finding ids / commits / files / tests / ADR ids are
    verified against reality; unverifiable is UNKNOWN, never PASS).

History preservation: the checker is READ-ONLY on the registry. Every item —
including resolved debts and closed exceptions — is emitted as an informational
record in the artifact, so historical issues never silently disappear from a
scan. Recording a detected reintroduction (status -> reintroduced) is the
lifecycle owner's action, keeping the resolved history intact.

Frozen-contract reuse (never reimplemented):
  core.loader.load_config_or_raise / _AegisSafeLoader (safe config + YAML)
  core.finding.identity (afid1 finding ids, path normalization)

Exit codes (domain checker contract):
  0  COMPLETED / COMPLETED_WITH_FINDINGS / SKIPPED (registry absent)
  2  blocking findings present (invalid transition, missing resolution
     evidence, reintroduction, expired exception, broken linkage)
  3  UNKNOWN findings present and no blocking findings (unverifiable links)
  4  BLOCKED (config invalid, registry malformed, registry path escape)

Usage:
  python3 scripts/debt-check.py scan --config PATH_TO_aegis-project.yaml \
      [--registry PATH] [--json]
"""

from __future__ import annotations

import argparse
import datetime
import json
import sys
from pathlib import Path

VERSION = "1.1.0-wpe"
CHECKER = "debt-check"
DEFAULT_REGISTRY_RELPATH = ".aegis/governance/registries/debt.yaml"

# ---- Bootstrap: project root comes from the CONFIG FILE, never cwd ----------
AEGIS_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AEGIS_DIR))

from core.loader import load_config_or_raise  # noqa: E402
from core.errors import ConfigValidationError  # noqa: E402
from core.engine.artifact_paths import ARTIFACT_RELPATHS  # noqa: E402
ARTIFACT_RELPATH = ARTIFACT_RELPATHS["debt"]
from core.finding.identity import (  # noqa: E402  (frozen identity — reuse)
    build_logical_key,
    finding_id_from_logical_key,
    normalize_rel_path,
)
from core.debt import (  # noqa: E402
    check_debt_lifecycle,
    check_exception_debt_link,
    check_exception_lifecycle,
    check_linkage,
    detect_reintroduction,
    load_debt_registry,
    scan_scope,
)


def _finding_id(project_id: str, rule_id: str, kind: str, target: str,
                anchor: dict, resource_path=None) -> str:
    """Canonical afid1 id via the FROZEN identity model (no reimplementation)."""
    key = build_logical_key(
        project_id=project_id,
        checker_id="debt", rule_id=rule_id, finding_kind=kind,
        module_id=None, resource_path=resource_path,
        semantic_anchor=anchor, target_entity=target, operation=None)
    return finding_id_from_logical_key(key)


def _base_report(project_root, project_id, registry_path) -> dict:
    return {
        "version": VERSION,
        "checker": CHECKER,
        "execution_status": None,
        "reasons": [],
        "project_root": str(project_root),
        "project_id": project_id,
        "registry_path": str(registry_path) if registry_path else None,
        "as_of": datetime.date.today().isoformat(),
        "summary": {},
        "findings": [],
    }


def _write_artifact(project_root: Path, report: dict) -> Path:
    from core.engine.artifact import finalize_artifact
    return finalize_artifact(project_root, ARTIFACT_RELPATH, report,
                             checker_id="debt")


def _emit(report: dict, as_json: bool) -> None:
    if as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return
    s = report["summary"]
    print(f"[{CHECKER}] {report['execution_status']} "
          f"(registry: {report['registry_path'] or 'absent'})")
    if report["reasons"]:
        for r in report["reasons"][:10]:
            print(f"  reason: {r}")
    if s:
        print(f"  debts={s.get('debts_total', 0)} "
              f"exceptions={s.get('exceptions_total', 0)} "
              f"findings={s.get('findings_count', 0)} "
              f"blocking={s.get('blocking_count', 0)} "
              f"review={s.get('review_count', 0)} "
              f"unknown={s.get('unknown_count', 0)} "
              f"scanned_files={s.get('scanned_files', 0)}")


def _info_record(item: dict, kind: str, rule_id: str, project_root: Path,
                 project_id: str, extra_anchor: dict) -> dict:
    """Informational record preserving one registry item in scan history."""
    target = item["id"]
    anchor = {kind.lower() + "_id": target, "status": item.get("status")}
    anchor.update(extra_anchor)
    anchor = {k: v for k, v in anchor.items() if v is not None}
    resource = None
    for rel in (item.get("links") or {}).get("files", []):
        resource = normalize_rel_path(rel, str(project_root))
        if resource:
            break
    classification = ("DEBT_" + str(item.get("status", "unknown")).upper()
                      if kind == "DEBT"
                      else "EXCEPTION_" + str(item.get("status", "unknown")).upper())
    return {
        "finding_id": _finding_id(project_id, rule_id, kind + "_RECORD", target,
                                  anchor, resource),
        "rule_id": rule_id,
        "classification": classification,
        "severity": "info",
        "debt_id": target if kind == "DEBT" else item.get("debt_id"),
        "exception_id": target if kind == "EXCEPTION" else None,
        "detail": (f"{kind.lower()} '{target}' recorded with status "
                   f"'{item.get('status')}' (history preserved)"),
        "file": resource,
        "line": None,
    }


def _problem_finding(problem: dict, item: dict, rule_id: str,
                     project_root: Path, project_id: str) -> dict:
    target = problem.get("debt_id") or problem.get("exception_id") or item["id"]
    anchor = {"debt_id": problem.get("debt_id"),
              "exception_id": problem.get("exception_id"),
              "code": problem["code"]}
    anchor = {k: v for k, v in anchor.items() if v is not None}
    resource = problem.get("file")
    if resource:
        resource = normalize_rel_path(resource, str(project_root)) or resource
    return {
        "finding_id": _finding_id(project_id, rule_id, problem["code"], target,
                                  anchor, resource),
        "rule_id": rule_id,
        "classification": problem["code"],
        "severity": problem["severity"],
        "debt_id": problem.get("debt_id"),
        "exception_id": problem.get("exception_id"),
        "detail": problem["detail"],
        "file": problem.get("file"),
        "line": problem.get("line"),
    }


def evaluate(cfg, registry_path: Path, today: datetime.date) -> dict:
    """Evaluate a present registry; return the full artifact report."""
    project_root = cfg.project_root
    report = _base_report(project_root, cfg.project_id, registry_path)
    loaded = load_debt_registry(registry_path)
    if not loaded["ok"]:
        report["execution_status"] = "BLOCKED"
        report["reasons"] = [f"{e['code']} at {e['where']}: {e['detail']}"
                             for e in loaded["errors"]]
        report["summary"] = {
            "scanned_files": 0, "findings_count": 0, "unknown_count": 0,
            "blocking_count": 0, "review_count": 0,
            "debts_total": 0, "exceptions_total": 0,
            "registry_errors": len(loaded["errors"]),
        }
        return report

    debts = loaded["debts"]
    exceptions = loaded["exceptions"]
    debt_ids = {d["id"] for d in debts if d.get("id")}
    adr_dirs = [project_root / ".aegis/governance/adr",
                AEGIS_DIR / "governance/adr"]

    findings = []
    problems_all = []
    # Scan scope is computed only when a resolved debt declares patterns.
    needs_scan = any(d.get("status") == "resolved" and d.get("patterns")
                     for d in debts)
    files = scan_scope(project_root, cfg.modules) if needs_scan else []

    for item in debts:
        findings.append(_info_record(item, "DEBT", "EQ-16", project_root,
                                     cfg.project_id, {}))
        problems = check_debt_lifecycle(item, today)
        link_problems, _ = check_linkage(item, project_root, adr_dirs)
        problems.extend(link_problems)
        problems.extend(detect_reintroduction(item, files, project_root))
        problems_all.extend(problems)
        for p in problems:
            findings.append(_problem_finding(p, item, "EQ-16", project_root,
                                             cfg.project_id))

    for exc in exceptions:
        findings.append(_info_record(exc, "EXCEPTION", "EQ-15", project_root,
                                     cfg.project_id,
                                     {"debt_id": exc.get("debt_id")}))
        problems = check_exception_lifecycle(exc, today)
        link_problem = check_exception_debt_link(exc, debt_ids)
        if link_problem:
            problems.append(link_problem)
        problems_all.extend(problems)
        for p in problems:
            findings.append(_problem_finding(p, exc, "EQ-15", project_root,
                                             cfg.project_id))

    def count(severity=None, code=None):
        return sum(1 for p in problems_all
                   if (severity is None or p["severity"] == severity)
                   and (code is None or p["code"] == code))

    blocking = count("blocking")
    unknown = count("unknown")
    review = count("review")
    if unknown and not blocking:
        status = "UNKNOWN"
    elif blocking or review:
        status = "COMPLETED_WITH_FINDINGS"
    else:
        status = "COMPLETED"
    report["execution_status"] = status
    report["summary"] = {
        "scanned_files": len(files),
        "findings_count": len(findings),
        "unknown_count": unknown,
        "blocking_count": blocking,
        "review_count": review,
        "debts_total": len(debts),
        "exceptions_total": len(exceptions),
        "resolved_count": sum(1 for d in debts if d.get("status") == "resolved"),
        "reintroduced_status_count": sum(
            1 for d in debts if d.get("status") == "reintroduced"),
        "reintroduction_detected_count": count(code="DEBT_REINTRODUCTION_DETECTED"),
        "expired_exception_count": count(code="EXCEPTION_EXPIRED"),
        "overdue_review_count": count(code="DEBT_REVIEW_OVERDUE"),
        "broken_link_count": count(code="DEBT_LINK_BROKEN"),
    }
    report["findings"] = sorted(
        findings, key=lambda f: (f["severity"] != "info", f["classification"],
                                 f.get("debt_id") or "", f.get("exception_id") or "",
                                 f["detail"]))
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="AEGIS technical-debt & historical-issue governance checker")
    parser.add_argument("mode", choices=["scan"])
    parser.add_argument("--config", required=True,
                        help="path to the project's aegis-project.yaml")
    parser.add_argument("--registry", default=None,
                        help="explicit debt registry path (default: "
                             "<project_root>/.aegis/governance/registries/debt.yaml)")
    parser.add_argument("--json", action="store_true",
                        help="print the full artifact JSON to stdout")
    args = parser.parse_args(argv)

    # Config first: the project root is only trusted after validation.
    try:
        cfg = load_config_or_raise(Path(args.config))
    except (ConfigValidationError, FileNotFoundError, OSError) as exc:
        report = _base_report(None, None, None)
        report["execution_status"] = "BLOCKED"
        report["reasons"] = [f"config invalid: {exc}"]
        report["summary"] = {"scanned_files": 0, "findings_count": 0,
                             "unknown_count": 0}
        _emit(report, args.json)
        return 4
    project_root = cfg.project_root

    if args.registry:
        registry_path = Path(args.registry).resolve()
        try:
            registry_path.relative_to(project_root.resolve())
        except ValueError:
            report = _base_report(project_root, cfg.project_id, registry_path)
            report["execution_status"] = "BLOCKED"
            report["reasons"] = ["--registry path escapes the project root "
                                 "(fail-closed containment)"]
            report["summary"] = {"scanned_files": 0, "findings_count": 0,
                                 "unknown_count": 0}
            _write_artifact(project_root, report)
            _emit(report, args.json)
            return 4
        if not registry_path.is_file():
            report = _base_report(project_root, cfg.project_id, registry_path)
            report["execution_status"] = "BLOCKED"
            report["reasons"] = [f"explicit --registry file not found: "
                                 f"{registry_path}"]
            report["summary"] = {"scanned_files": 0, "findings_count": 0,
                                 "unknown_count": 0}
            _write_artifact(project_root, report)
            _emit(report, args.json)
            return 4
    else:
        registry_path = project_root / DEFAULT_REGISTRY_RELPATH
        if not registry_path.is_file():
            report = _base_report(project_root, cfg.project_id, None)
            report["execution_status"] = "SKIPPED"
            report["reasons"] = ["debt registry absent (opt-in checker): "
                                 f"{registry_path}"]
            report["summary"] = {"scanned_files": 0, "findings_count": 0,
                                 "unknown_count": 0, "blocking_count": 0,
                                 "review_count": 0, "debts_total": 0,
                                 "exceptions_total": 0}
            _write_artifact(project_root, report)
            _emit(report, args.json)
            return 0

    report = evaluate(cfg, registry_path, datetime.date.today())
    _write_artifact(project_root, report)
    _emit(report, args.json)
    if report["execution_status"] == "BLOCKED":
        return 4
    if report["summary"]["blocking_count"] > 0:
        return 2
    if report["summary"]["unknown_count"] > 0:
        return 3
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except OSError as exc:  # R2: artifact write failure -> BLOCKED, never PASS
        print(f"DEBT_SCAN: BLOCKED (artifact write failed: {exc})", file=sys.stderr)
        sys.exit(4)