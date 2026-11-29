#!/usr/bin/env python3
"""contract-check.py — AEGIS WP-C Interface & Contract Governance checker.

Rule: UER-08 (API and Compatibility). Generic, registry-driven, fail-closed.

CLI (shared domain-checker contract):
    python3 scripts/contract-check.py scan --config PATH_TO_aegis-project.yaml
            [--registry PATH] [--json]
    python3 scripts/contract-check.py compare --previous OLD --current NEW
            [--kind KIND] [--config PATH] [--consumers a,b] [--json]

Registry is OPT-IN at <project_root>/.aegis/governance/registries/contract.yaml
(or --registry):
    absent     -> SKIPPED, exit 0
    malformed  -> BLOCKED, exit 4
    present    -> evaluate contracts (breaking changes, consumer impact,
                  version/compatibility metadata, traceability links)

Artifact (always written):
    <project_root>/.aegis/assessments/contract/contract-scan.json
    keys: execution_status (COMPLETED|COMPLETED_WITH_FINDINGS|SKIPPED|
          BLOCKED|UNKNOWN), summary{scanned_files,findings_count,
          unknown_count,...}, findings[{id,severity,category,message,
          location,...}], consumer_impact[...]

Exit codes: 0 = COMPLETED / COMPLETED_WITH_FINDINGS / SKIPPED;
            2 = blocking violations; 3 = UNKNOWN; 4 = BLOCKED.
Blocking dominates UNKNOWN; uncertain findings are never dropped and never
counted as PASS. --json prints the artifact to stdout.

Frozen-consumer notes: this script is registered in the unified engine as
    checker_id='contract', required=False, requires_technology=None,
    scan_checker=False (registry presence, not file count, gates the scan).
gate-check.classify_gate remains the classification authority; no frozen
file is modified by WP-C.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, List, Optional, Tuple

AEGIS_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AEGIS_DIR))

from core.loader import load_config_or_raise  # noqa: E402
from core.errors import ConfigValidationError  # noqa: E402
from core.contract import (  # noqa: E402
    ADDITIVE,
    BREAKING,
    RELAXATION,
    UNKNOWN,
    Change,
    ContractEntry,
    compare_specs,
    load_registry,
    parse_semver,
)
from core.contract.specs import (  # noqa: E402
    FORMAT_DB_SCHEMA,
    FORMAT_JSON_SCHEMA,
    FORMAT_OPENAPI,
    detect_format,
    read_spec_file,
)
from core.finding.identity import (  # noqa: E402
    build_logical_key,
    finding_id_from_logical_key,
)

VERSION = "1.1.0-wpc"
CHECKER_ID = "contract"
RULE_ID = "UER-08"
DEFAULT_REGISTRY_RELPATH = ".aegis/governance/registries/contract.yaml"
ARTIFACT_RELPATH = ".aegis/assessments/contract/contract-scan.json"

EXIT_OK = 0
EXIT_BLOCKING = 2
EXIT_UNKNOWN = 3
EXIT_BLOCKED = 4

_FORMAT_KIND = {
    FORMAT_OPENAPI: "rest_api",
    FORMAT_DB_SCHEMA: "db_schema",
    FORMAT_JSON_SCHEMA: "dto",
}
_KIND_FORMATS = {
    "rest_api": {FORMAT_OPENAPI},
    "db_schema": {FORMAT_DB_SCHEMA},
    "dto": {FORMAT_JSON_SCHEMA},
    "message_event": {FORMAT_JSON_SCHEMA},
    "file_format": {FORMAT_JSON_SCHEMA},
    "rpc": {FORMAT_OPENAPI, FORMAT_JSON_SCHEMA},
    "third_party": {FORMAT_OPENAPI, FORMAT_JSON_SCHEMA, FORMAT_DB_SCHEMA},
}


# ---------------------------------------------------------------------------
# artifact / output plumbing
# ---------------------------------------------------------------------------

def _fallback_root(config_path: Path) -> Path:
    """Artifact root when the config itself cannot be loaded: the directory
    that contains the .aegis dir (never cwd)."""
    parent = config_path.resolve().parent
    return parent.parent if parent.name == ".aegis" else parent


def _write_artifact(root: Path, artifact: dict) -> Optional[Path]:
    path = root / ARTIFACT_RELPATH
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(artifact, indent=2, ensure_ascii=False)
                        + "\n", encoding="utf-8")
        return path
    except OSError as exc:
        print(f"contract-check: cannot write artifact {path}: {exc}",
              file=sys.stderr)
        return None


def _exit_code(status: str, findings: List[dict]) -> int:
    if status == "BLOCKED":
        return EXIT_BLOCKED
    if any(f["blocking"] for f in findings):
        return EXIT_BLOCKING
    if status == "UNKNOWN":
        return EXIT_UNKNOWN
    return EXIT_OK


def _finish(root: Path, artifact: dict, as_json: bool) -> int:
    findings = artifact["findings"]
    code = _exit_code(artifact["execution_status"], findings)
    path = _write_artifact(root, artifact)
    if as_json:
        print(json.dumps(artifact, indent=2, ensure_ascii=False))
    else:
        s = artifact["summary"]
        print(f"AEGIS contract-check {VERSION} — {artifact['mode']}")
        print(f"status: {artifact['execution_status']} (exit {code})")
        for reason in artifact.get("reasons", []):
            print(f"reason: {reason}")
        print(f"summary: scanned_files={s['scanned_files']} "
              f"findings={s['findings_count']} unknown={s['unknown_count']} "
              f"blocking={s['breaking_count']} advisory={s['advisory_count']}")
        for f in findings:
            print(f"  [{f['id']}] {f['severity']} {f['category']}: "
                  f"{f['message']} ({f['location']})")
        for impact in artifact.get("consumer_impact", []):
            consumers = ", ".join(impact["consumers"]) or "(none declared)"
            print(f"consumer impact: {impact['contract_id']} -> {consumers}; "
                  f"breaking={len(impact['breaking_change_ids'])} "
                  f"additive={len(impact['additive_change_ids'])} "
                  f"unknown={len(impact['unknown_change_ids'])}")
        if path is not None:
            print(f"artifact: {path}")
    return code


def _base_artifact(mode: str, root: Path, status: str,
                   findings: List[dict], reasons: List[str],
                   scanned_files: int, contracts_evaluated: int,
                   registry_path: Optional[str],
                   project_id: Optional[str],
                   consumer_impact: List[dict]) -> dict:
    return {
        "version": VERSION,
        "checker": "contract-check",
        "checker_id": CHECKER_ID,
        "rule_id": RULE_ID,
        "mode": mode,
        "execution_status": status,
        "reasons": reasons,
        "project_root": str(root),
        "registry_path": registry_path,
        "config": {"project_id": project_id} if project_id else None,
        "summary": {
            "scanned_files": scanned_files,
            "findings_count": len(findings),
            "unknown_count": sum(1 for f in findings if f["unknown"]),
            "contracts_evaluated": contracts_evaluated,
            "breaking_count": sum(1 for f in findings if f["blocking"]),
            "advisory_count": sum(1 for f in findings
                                  if not f["blocking"] and not f["unknown"]),
        },
        "findings": findings,
        "consumer_impact": consumer_impact,
    }


def _status_for(findings: List[dict]) -> str:
    if any(f["blocking"] for f in findings):
        return "COMPLETED_WITH_FINDINGS"
    if any(f["unknown"] for f in findings):
        return "UNKNOWN"
    if findings:
        return "COMPLETED_WITH_FINDINGS"
    return "COMPLETED"


def _finding(fid: str, severity: str, category: str, message: str,
             location: str, *, blocking: bool = False, unknown: bool = False,
             contract_id: Optional[str] = None,
             change_type: Optional[str] = None,
             consumers: Optional[Tuple[str, ...]] = None) -> dict:
    f = {"id": fid, "severity": severity, "category": category,
         "message": message, "location": location,
         "blocking": blocking, "unknown": unknown}
    if contract_id is not None:
        f["contract_id"] = contract_id
    if change_type is not None:
        f["change_type"] = change_type
    if consumers is not None:
        f["consumers"] = list(consumers)
    return f


def _stable_id(project_id: str, finding_kind: str,
               module_id: Optional[str], resource_path: Optional[str],
               anchor: dict, target: Optional[str]) -> str:
    """EQ-05: delegate finding identity to the shared core.finding.identity
    algorithm (afid1) — same problem, same id across runs."""
    lk = build_logical_key(
        project_id=project_id, checker_id=CHECKER_ID, rule_id=RULE_ID,
        finding_kind=finding_kind, module_id=module_id,
        resource_path=resource_path, semantic_anchor=anchor,
        target_entity=target, operation=None)
    return finding_id_from_logical_key(lk)


# ---------------------------------------------------------------------------
# scan mode
# ---------------------------------------------------------------------------

def _load_specref(ref, project_root: Path, scanned: set
                  ) -> Tuple[Optional[Any], Optional[str], Optional[str]]:
    """(document, project-relative location, error)."""
    if ref.inline is not None:
        return ref.inline, "(inline)", None
    path = project_root / ref.file
    doc, err = read_spec_file(path)
    if err is None:
        scanned.add(str(path.resolve()))
        return doc, ref.file, None
    return None, ref.file, err


def _change_to_finding(change: Change, entry: ContractEntry, project_id: str,
                       spec_rel: Optional[str],
                       consumers: Tuple[str, ...]) -> dict:
    if change.classification == BREAKING:
        severity, blocking, unknown = "high", True, False
        category = "breaking_change"
        affected = (f"; affects consumers: {', '.join(consumers)}"
                    if consumers else "; no declared consumers")
        message = change.message + affected
    elif change.classification == UNKNOWN:
        severity, blocking, unknown = "medium", False, True
        category = "spec_unknown"
        message = change.message
    else:  # ADDITIVE / RELAXATION
        severity, blocking, unknown = "info", False, False
        category = "additive_change"
        message = change.message
    fid = _stable_id(
        project_id, change.change_type, entry.producer, spec_rel,
        {"contract_id": entry.id, "location": change.location}, entry.id)
    location = f"{spec_rel}:{change.location}" if spec_rel else change.location
    return _finding(fid, severity, category, message, location,
                    blocking=blocking, unknown=unknown, contract_id=entry.id,
                    change_type=change.change_type, consumers=consumers)


def _metadata_findings(entry: ContractEntry, project_id: str,
                       breaking_changes: List[Change],
                       project_root: Path) -> List[dict]:
    """Version/compatibility metadata + traceability link validation."""
    out: List[dict] = []
    registry_rel = DEFAULT_REGISTRY_RELPATH
    strategy = entry.compatibility.get("strategy")
    cur_semver = parse_semver(entry.version)

    def fid(kind: str, anchor: dict) -> str:
        return _stable_id(project_id, kind, entry.producer, registry_rel,
                          dict(anchor, contract_id=entry.id), entry.id)

    if strategy == "semver" and cur_semver is None:
        out.append(_finding(
            fid("version_not_semver", {"version": entry.version}),
            "medium", "compatibility",
            f"contract {entry.id}: compatibility.strategy is semver but "
            f"version {entry.version!r} is not MAJOR.MINOR.PATCH",
            f"{registry_rel}#contracts[{entry.index}].version",
            contract_id=entry.id))
    if breaking_changes and strategy == "semver":
        prev_semver = (parse_semver(entry.previous_version)
                       if entry.previous_version else None)
        if entry.previous_version is None:
            out.append(_finding(
                fid("bump_unverifiable", {"reason": "no_previous_version"}),
                "medium", "compatibility",
                f"contract {entry.id}: breaking change(s) detected but no "
                f"previous_version declared; semver bump cannot be verified",
                f"{registry_rel}#contracts[{entry.index}]",
                contract_id=entry.id))
        elif prev_semver is None or cur_semver is None:
            out.append(_finding(
                fid("bump_unverifiable", {"reason": "unparseable_semver"}),
                "medium", "compatibility",
                f"contract {entry.id}: breaking change(s) detected but "
                f"version/previous_version is not parseable semver; bump "
                f"cannot be verified",
                f"{registry_rel}#contracts[{entry.index}].version",
                contract_id=entry.id))
        else:
            if prev_semver[0] == 0:
                bumped = cur_semver[1] > prev_semver[1]
                need = "minor bump (0.x series)"
            else:
                bumped = cur_semver[0] > prev_semver[0]
                need = "major bump"
            if not bumped:
                out.append(_finding(
                    fid("major_not_bumped",
                        {"previous": entry.previous_version,
                         "current": entry.version}),
                    "high", "compatibility",
                    f"contract {entry.id}: breaking change(s) affect "
                    f"consumers {', '.join(entry.consumers) or '(none)'} "
                    f"but version {entry.previous_version} -> "
                    f"{entry.version} lacks the required {need} (semver)",
                    f"{registry_rel}#contracts[{entry.index}].version",
                    blocking=True, contract_id=entry.id,
                    consumers=entry.consumers))
    if entry.compatibility.get("deprecated") is True:
        out.append(_finding(
            fid("deprecated", {}),
            "medium", "deprecation",
            f"contract {entry.id} is deprecated; consumers "
            f"{', '.join(entry.consumers) or '(none)'} need a migration "
            f"plan"
            + (f" (sunset {entry.compatibility['sunset']})"
               if entry.compatibility.get("sunset") else ""),
            f"{registry_rel}#contracts[{entry.index}].compatibility",
            contract_id=entry.id, consumers=entry.consumers))

    for rel in entry.links.get("tests", ()):
        if not (project_root / rel).exists():
            out.append(_finding(
                fid("test_link_missing", {"path": rel}),
                "medium", "traceability",
                f"contract {entry.id}: linked test {rel!r} does not exist "
                f"in the project",
                f"{registry_rel}#contracts[{entry.index}].links.tests",
                contract_id=entry.id))
    adr_dir = project_root / ".aegis" / "governance" / "adr"
    for adr in entry.links.get("adrs", ()):
        if not re.fullmatch(r"ADR-\d{4}", adr):
            out.append(_finding(
                fid("adr_id_invalid", {"adr": adr}),
                "medium", "traceability",
                f"contract {entry.id}: ADR id {adr!r} does not match "
                f"ADR-NNNN",
                f"{registry_rel}#contracts[{entry.index}].links.adrs",
                contract_id=entry.id))
            continue
        if not adr_dir.is_dir() or not any(
                adr in p.name for p in adr_dir.iterdir() if p.is_file()):
            out.append(_finding(
                fid("adr_link_missing", {"adr": adr}),
                "low", "traceability",
                f"contract {entry.id}: linked ADR {adr} not found under "
                f".aegis/governance/adr/",
                f"{registry_rel}#contracts[{entry.index}].links.adrs",
                contract_id=entry.id))
    return out


def _evaluate_entry(entry: ContractEntry, project_id: str,
                    project_root: Path, module_ids: set, scanned: set,
                    findings: List[dict], impact: List[dict]) -> None:
    registry_rel = DEFAULT_REGISTRY_RELPATH
    consumers = entry.consumers

    # producer ownership (third_party producers may be external systems)
    if entry.kind != "third_party" and entry.producer not in module_ids:
        findings.append(_finding(
            _stable_id(project_id, "producer_undeclared", entry.producer,
                       registry_rel, {"contract_id": entry.id}, entry.id),
            "high", "registry",
            f"contract {entry.id}: producer module {entry.producer!r} is "
            f"not declared in aegis-project.yaml modules",
            f"{registry_rel}#contracts[{entry.index}].producer",
            blocking=True, contract_id=entry.id))

    # current spec
    cur_doc, cur_rel, cur_err = _load_specref(entry.spec, project_root,
                                              scanned)
    breaking_changes: List[Change] = []
    change_findings: List[dict] = []
    if cur_err is not None:
        findings.append(_finding(
            _stable_id(project_id, "spec_unreadable", entry.producer,
                       cur_rel, {"contract_id": entry.id, "spec": "current"},
                       entry.id),
            "medium", "spec_unknown",
            f"contract {entry.id}: current spec {cur_rel!r} cannot be "
            f"evaluated: {cur_err}",
            f"{registry_rel}#contracts[{entry.index}].spec",
            unknown=True, contract_id=entry.id))
    else:
        changes: List[Change] = []
        if entry.previous_spec is not None:
            prev_doc, prev_rel, prev_err = _load_specref(
                entry.previous_spec, project_root, scanned)
            if prev_err is not None:
                findings.append(_finding(
                    _stable_id(project_id, "spec_unreadable", entry.producer,
                               prev_rel,
                               {"contract_id": entry.id, "spec": "previous"},
                               entry.id),
                    "medium", "spec_unknown",
                    f"contract {entry.id}: previous spec {prev_rel!r} "
                    f"cannot be evaluated: {prev_err}",
                    f"{registry_rel}#contracts[{entry.index}].previous_spec",
                    unknown=True, contract_id=entry.id))
            else:
                changes = compare_specs(prev_doc, cur_doc, entry.kind)
        else:
            fmt = detect_format(cur_doc)
            allowed = _KIND_FORMATS.get(entry.kind, set())
            if fmt not in allowed:
                changes = [Change(
                    "kind_format_mismatch", "(root)",
                    f"contract {entry.id}: kind {entry.kind!r} expects "
                    f"{'/'.join(sorted(allowed))} document, got {fmt!r}; "
                    f"compatibility indeterminate", UNKNOWN)]
        changes = sorted(changes,
                         key=lambda c: (c.location, c.change_type, c.message))
        breaking_changes = [c for c in changes
                            if c.classification == BREAKING]
        for change in changes:
            f = _change_to_finding(change, entry, project_id, cur_rel,
                                   consumers)
            change_findings.append(f)
            findings.append(f)

    # consumer impact listing (which consumers each breaking change affects)
    if change_findings:
        impact.append({
            "contract_id": entry.id,
            "producer": entry.producer,
            "version": entry.version,
            "consumers": list(consumers),
            "internal_consumers": [c for c in consumers if c in module_ids],
            "external_consumers": [c for c in consumers
                                   if c not in module_ids],
            "breaking_change_ids": [f["id"] for f in change_findings
                                    if f["blocking"]],
            "additive_change_ids": [f["id"] for f in change_findings
                                    if f["category"] == "additive_change"],
            "unknown_change_ids": [f["id"] for f in change_findings
                                   if f["unknown"]],
        })

    findings.extend(_metadata_findings(entry, project_id, breaking_changes,
                                       project_root))


def _run_scan(args) -> int:
    config_path = Path(args.config)
    try:
        cfg = load_config_or_raise(config_path)
    except ConfigValidationError as exc:
        root = _fallback_root(config_path)
        findings = [
            _finding(f"CT-CFG-{i:03d}", "high", "config", str(issue),
                     str(config_path.resolve()), blocking=True)
            for i, issue in enumerate(exc.issues)
        ]
        artifact = _base_artifact(
            "scan", root, "BLOCKED", findings,
            [f"aegis-project.yaml failed validation: {len(exc.issues)} "
             f"issue(s)"], 0, 0, None, None, [])
        return _finish(root, artifact, args.json)
    project_root = cfg.project_root
    project_id = cfg.project_id
    module_ids = {m.module_id for m in cfg.modules}

    registry_path = (Path(args.registry).resolve() if args.registry
                     else project_root / DEFAULT_REGISTRY_RELPATH)
    registry_rel = str(registry_path)
    if not registry_path.is_file():
        artifact = _base_artifact(
            "scan", project_root, "SKIPPED", [],
            [f"contract registry not present at {registry_path}; contract "
             f"governance is opt-in"], 0, 0, registry_rel, project_id, [])
        return _finish(project_root, artifact, args.json)

    result = load_registry(registry_path, project_root)
    if not result.ok:
        findings = [
            _finding(
                _stable_id(project_id, "registry:" + issue.code, None,
                           DEFAULT_REGISTRY_RELPATH,
                           {"location": issue.location, "code": issue.code},
                           None),
                "high", "registry", issue.message, issue.location,
                blocking=True)
            for issue in result.issues
        ]
        artifact = _base_artifact(
            "scan", project_root, "BLOCKED", findings,
            [f"contract registry is malformed: {len(result.issues)} "
             f"structural issue(s); fail-closed, nothing evaluated"],
            0, 0, registry_rel, project_id, [])
        return _finish(project_root, artifact, args.json)

    scanned: set = set()
    findings: List[dict] = []
    impact: List[dict] = []
    for entry in result.entries:
        _evaluate_entry(entry, project_id, project_root, module_ids,
                        scanned, findings, impact)

    status = _status_for(findings)
    reasons: List[str] = []
    if status == "UNKNOWN":
        reasons.append(
            f"{sum(1 for f in findings if f['unknown'])} indeterminate "
            f"finding(s); fail-closed (never PASS on uncertainty)")
    elif any(f["blocking"] for f in findings):
        reasons.append(
            f"{sum(1 for f in findings if f['blocking'])} blocking "
            f"finding(s)")
    artifact = _base_artifact(
        "scan", project_root, status, findings, reasons, len(scanned),
        len(result.entries), registry_rel, project_id, impact)
    return _finish(project_root, artifact, args.json)


# ---------------------------------------------------------------------------
# compare mode (standalone previous-vs-current spec diff)
# ---------------------------------------------------------------------------

def _run_compare(args) -> int:
    prev_path = Path(args.previous).resolve()
    cur_path = Path(args.current).resolve()

    project_id = None
    if args.config:
        config_path = Path(args.config)
        try:
            cfg = load_config_or_raise(config_path)
        except ConfigValidationError as exc:
            root = _fallback_root(config_path)
            findings = [
                _finding(f"CT-CFG-{i:03d}", "high", "config", str(issue),
                         str(config_path.resolve()), blocking=True)
                for i, issue in enumerate(exc.issues)
            ]
            artifact = _base_artifact(
                "compare", root, "BLOCKED", findings,
                [f"aegis-project.yaml failed validation: "
                 f"{len(exc.issues)} issue(s)"], 0, 0, None, None, [])
            return _finish(root, artifact, args.json)
        root = cfg.project_root
        project_id = cfg.project_id
    else:
        root = Path.cwd()

    findings: List[dict] = []
    scanned: set = set()
    prev_doc, prev_err = read_spec_file(prev_path)
    if prev_err is None:
        scanned.add(str(prev_path))
    cur_doc, cur_err = read_spec_file(cur_path)
    if cur_err is None:
        scanned.add(str(cur_path))
    if prev_err is not None or cur_err is not None:
        for label, path, err in (("previous", prev_path, prev_err),
                                 ("current", cur_path, cur_err)):
            if err is not None:
                findings.append(_finding(
                    f"CT-CMP-{len(findings):03d}", "high", "spec_input",
                    f"{label} spec {path}: {err}", str(path), blocking=True))
        artifact = _base_artifact(
            "compare", root, "BLOCKED", findings,
            ["spec input unreadable; comparison cannot run"],
            len(scanned), 0, None, project_id, [])
        return _finish(root, artifact, args.json)

    kind = args.kind or _FORMAT_KIND.get(detect_format(cur_doc))
    consumers = tuple(x.strip() for x in (args.consumers or "").split(",")
                      if x.strip())
    if kind is None:
        findings.append(_finding(
            "CT-CMP-000", "medium", "spec_unknown",
            "cannot infer contract kind from the current spec; pass --kind "
            "(rest_api|rpc|dto|message_event|db_schema|file_format|"
            "third_party)", str(cur_path), unknown=True))
        changes: List[Change] = []
    else:
        changes = sorted(compare_specs(prev_doc, cur_doc, kind),
                         key=lambda c: (c.location, c.change_type, c.message))

    change_findings: List[dict] = []
    for i, change in enumerate(changes):
        if change.classification == BREAKING:
            severity, blocking, unknown = "high", True, False
            category = "breaking_change"
            affected = (f"; affects consumers: {', '.join(consumers)}"
                        if consumers else
                        "; no consumers declared (pass --consumers)")
            message = change.message + affected
        elif change.classification == UNKNOWN:
            severity, blocking, unknown = "medium", False, True
            category, message = "spec_unknown", change.message
        else:
            severity, blocking, unknown = "info", False, False
            category, message = "additive_change", change.message
        f = _finding(f"CT-CMP-{i:03d}", severity, category, message,
                     f"{cur_path.name}:{change.location}",
                     blocking=blocking, unknown=unknown,
                     change_type=change.change_type, consumers=consumers)
        change_findings.append(f)
        findings.append(f)

    impact: List[dict] = []
    if change_findings:
        impact.append({
            "contract_id": "compare",
            "producer": None,
            "version": None,
            "consumers": list(consumers),
            "internal_consumers": [],
            "external_consumers": list(consumers),
            "breaking_change_ids": [f["id"] for f in change_findings
                                    if f["blocking"]],
            "additive_change_ids": [f["id"] for f in change_findings
                                    if f["category"] == "additive_change"],
            "unknown_change_ids": [f["id"] for f in change_findings
                                   if f["unknown"]],
        })
    status = _status_for(findings)
    reasons: List[str] = []
    if status == "UNKNOWN":
        reasons.append("indeterminate comparison; fail-closed")
    artifact = _base_artifact(
        "compare", root, status, findings, reasons, len(scanned), 1,
        None, project_id, impact)
    return _finish(root, artifact, args.json)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="contract-check.py",
        description="AEGIS WP-C interface & contract governance (UER-08)")
    sub = ap.add_subparsers(dest="mode", required=True)

    p_scan = sub.add_parser("scan", help="evaluate the project contract "
                            "registry (opt-in)")
    p_scan.add_argument("--config", required=True,
                        help="path to aegis-project.yaml")
    p_scan.add_argument("--registry", default=None,
                        help="override registry path (default: <root>/"
                             ".aegis/governance/registries/contract.yaml)")
    p_scan.add_argument("--json", action="store_true",
                        help="print the artifact JSON to stdout")

    p_cmp = sub.add_parser("compare", help="diff two spec files directly")
    p_cmp.add_argument("--previous", required=True, help="previous spec file")
    p_cmp.add_argument("--current", required=True, help="current spec file")
    p_cmp.add_argument("--kind", default=None,
                       choices=["rest_api", "rpc", "dto", "message_event",
                                "db_schema", "file_format", "third_party"],
                       help="contract kind (default: infer from document)")
    p_cmp.add_argument("--config", default=None,
                       help="optional aegis-project.yaml (artifact root)")
    p_cmp.add_argument("--consumers", default=None,
                       help="comma-separated consumer names for impact "
                            "listing")
    p_cmp.add_argument("--json", action="store_true",
                       help="print the artifact JSON to stdout")

    args = ap.parse_args(argv)
    try:
        if args.mode == "scan":
            return _run_scan(args)
        return _run_compare(args)
    except Exception as exc:  # fail-closed: never PASS on a crash
        root = Path.cwd()
        artifact = _base_artifact(
            args.mode, root, "UNKNOWN",
            [_finding("CT-ERR-000", "medium", "execution",
                      f"unexpected checker failure: {exc}",
                      str(AEGIS_DIR), unknown=True)],
            [f"unexpected checker failure: {exc}"], 0, 0, None, None, [])
        return _finish(root, artifact, getattr(args, "json", False))


if __name__ == "__main__":
    sys.exit(main())
