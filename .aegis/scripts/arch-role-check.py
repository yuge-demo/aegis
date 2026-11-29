#!/usr/bin/env python3
"""AEGIS v1.1 WP-A — Project-aware Architecture ROLE Checker (arch-role-check).

Generic module-role governance over the DECLARED module graph. Complements
arch-check.py (ARCH-001/002/003 over real source imports) WITHOUT duplicating
it: this checker adjudicates role direction, cycles, responsibility declarations,
public-interface exposure, drift and ADR linkage using the opt-in role registry
and a role dependency policy. Module roles are NOT part of the frozen Module
model / project schema (ADR-0012).

CLI contract:
    python3 scripts/arch-role-check.py scan --config PATH_TO_aegis-project.yaml
                                        [--registry PATH] [--json]

Inputs (all project-root-relative unless absolute):
    registry  <project_root>/.aegis/governance/registries/architecture.yaml
              (opt-in; --registry overrides). Absent -> SKIPPED.
    policy    registry `role_policy` override, else the shipped generic
              AEGIS governance/role-policy.yaml.
    snapshot  registry `snapshot` override, else
              .aegis/assessments/architecture/architecture-snapshot.yaml
              (optional; drift detection only).

Artifact (written for every run with a loadable config, incl. SKIPPED/BLOCKED):
    <project_root>/.aegis/assessments/architecture/architecture-scan.json
    {execution_status, summary{scanned_files, findings_count, unknown_count},
     findings[{id, severity, category, message, location}], ...}
    summary.scanned_files counts successfully loaded input files
    (config + registry + policy + snapshot). Locations are project-root-relative.

Execution status / exit codes:
    COMPLETED                 exit 0  clean evaluation
    COMPLETED_WITH_FINDINGS   exit 0  advisory-only findings
    COMPLETED_WITH_FINDINGS   exit 2  blocking violations present (dominate)
    SKIPPED                   exit 0  registry absent (opt-in not adopted)
    UNKNOWN                   exit 3  uncertain findings, no blocking ones
    BLOCKED                   exit 4  malformed/missing required input,
                                      config load failure, artifact write failure

Fail-closed (EQ-08): uncertain role/edge evaluation produces UNKNOWN findings
that are never dropped and never count as PASS. Reused rule ids: ARCH-001
(cycles), ARCH-002 (direction + public-interface governance), ARCH-003 (data
ownership map via arch-check helpers). ARCH-DRIFT / ADR-LINK / EQ-02 finding
families are advisory evidence, not new governance rules (ADR-0012).

This script never executes build commands, never uses eval/exec/shell, and
reads YAML only through yaml.safe_load / the frozen core loader.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ---- bootstrap (contract) ---------------------------------------------------
AEGIS_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AEGIS_DIR))

from core.errors import ConfigValidationError            # noqa: E402
from core.loader import load_config_or_raise             # noqa: E402
from core.models import ProjectConfig                    # noqa: E402
from core.architecture import (                          # noqa: E402
    ArchitectureInputError,
    VERDICT_ILLEGAL,
    VERDICT_UNKNOWN,
    compare_snapshot,
    edge_verdict,
    find_adr_file,
    load_role_policy,
    load_role_registry,
    load_snapshot,
    normalize_adr_id,
    project_relative,
)

VERSION = "1.1.0-wpa"

STATUS_COMPLETED = "COMPLETED"
STATUS_FINDINGS = "COMPLETED_WITH_FINDINGS"
STATUS_SKIPPED = "SKIPPED"
STATUS_BLOCKED = "BLOCKED"
STATUS_UNKNOWN = "UNKNOWN"

EXIT_COMPLETED = 0
EXIT_BLOCKING = 2
EXIT_UNKNOWN = 3
EXIT_BLOCKED = 4

DEFAULT_REGISTRY_RELPATH = ".aegis/governance/registries/architecture.yaml"
DEFAULT_POLICY_RELPATH = "governance/role-policy.yaml"   # relative to AEGIS_DIR
DEFAULT_SNAPSHOT_RELPATH = ".aegis/assessments/architecture/architecture-snapshot.yaml"
from core.engine.artifact_paths import ARTIFACT_RELPATHS  # noqa: E402
ARTIFACT_RELPATH = ARTIFACT_RELPATHS["arch_role"]

SEV_BLOCKING = "blocking"
SEV_ADVISORY = "advisory"
SEV_UNKNOWN = "unknown"


def _load_arch_check():
    """Import the frozen P2-A arch-check script for RULE-HELPER REUSE only.

    Reused (not reimplemented): detect_cycles (ARCH-001 DFS), build_table_owner
    (ARCH-003 ownership), is_mapper_type / _public_service_match (public-interface
    conventions), _rel (project-relative paths).
    """
    spec = importlib.util.spec_from_file_location(
        "aegis_arch_check_reuse", AEGIS_DIR / "scripts" / "arch-check.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


arch = _load_arch_check()


# ---- finding / report construction ------------------------------------------

def _finding(fid: str, severity: str, category: str, message: str,
             location: str) -> Dict[str, str]:
    return {"id": fid, "severity": severity, "category": category,
            "message": message, "location": location}


def _base_report(cfg: Optional[ProjectConfig]) -> Dict[str, Any]:
    report: Dict[str, Any] = {
        "checker": "arch-role",
        "version": VERSION,
        "execution_status": STATUS_COMPLETED,
        "project_id": cfg.project_id if cfg else None,
        "project_root": str(cfg.project_root) if cfg else None,
        "config_file": str(cfg.config_file) if cfg else None,
        "registry_file": None,
        "role_policy_file": None,
        "reasons": [],
        "summary": {"scanned_files": 1 if cfg else 0,
                    "findings_count": 0, "unknown_count": 0},
        "findings": [],
        "roles": {},
        "declared_edges": [],
        "cycles": [],
        "data_ownership": {"rule": "ARCH-003", "tables": {}, "conflicts": []},
        "drift": {"snapshot": None, "evaluated": False},
        "adr_links": [],
    }
    return report


def _blocked(report: Dict[str, Any], code: str, detail: str) -> Dict[str, Any]:
    report["execution_status"] = STATUS_BLOCKED
    report["reasons"].append({"code": code, "detail": detail})
    return report


def _finalize(report: Dict[str, Any]) -> Tuple[Dict[str, Any], int]:
    """Status + exit precedence: blocking > unknown > advisory > clean."""
    findings = report["findings"]
    unknown_count = sum(1 for f in findings if f["severity"] == SEV_UNKNOWN)
    report["summary"]["findings_count"] = len(findings)
    report["summary"]["unknown_count"] = unknown_count
    if any(f["severity"] == SEV_BLOCKING for f in findings):
        report["execution_status"] = STATUS_FINDINGS
        return report, EXIT_BLOCKING
    if unknown_count:
        report["execution_status"] = STATUS_UNKNOWN
        return report, EXIT_UNKNOWN
    if findings:
        report["execution_status"] = STATUS_FINDINGS
        return report, EXIT_COMPLETED
    report["execution_status"] = STATUS_COMPLETED
    return report, EXIT_COMPLETED


# ---- evaluation --------------------------------------------------------------

def evaluate(cfg: ProjectConfig, registry_path: Path) -> Tuple[Dict[str, Any], int]:
    """Evaluate the role registry against cfg + policy. Returns (report, exit).

    Structural input failures return BLOCKED immediately (fail-closed); all
    uncertain evaluations become explicit UNKNOWN findings instead.
    """
    root = cfg.project_root
    report = _base_report(cfg)
    findings: List[Dict[str, str]] = report["findings"]
    registry_rel = project_relative(registry_path, root)
    report["registry_file"] = registry_rel

    # 1. registry (opt-in, malformed -> BLOCKED)
    try:
        registry = load_role_registry(registry_path)
    except ArchitectureInputError as exc:
        return _blocked(report, exc.code, exc.detail), EXIT_BLOCKED
    report["summary"]["scanned_files"] += 1

    cfg_ids = {m.module_id for m in cfg.modules}
    unknown_modules = sorted(set(registry.modules) - cfg_ids)
    if unknown_modules:
        return _blocked(
            report, "REGISTRY_UNKNOWN_MODULE",
            f"registry declares module ids absent from aegis-project.yaml: "
            f"{', '.join(unknown_modules)}"), EXIT_BLOCKED

    # 2. role policy (custom override or shipped generic; missing -> BLOCKED)
    if registry.role_policy:
        policy_path = root / registry.role_policy
    else:
        policy_path = AEGIS_DIR / DEFAULT_POLICY_RELPATH
    if not policy_path.is_file():
        return _blocked(
            report, "ROLE_POLICY_MISSING",
            f"role policy not found: {policy_path}"), EXIT_BLOCKED
    try:
        policy = load_role_policy(policy_path)
    except ArchitectureInputError as exc:
        return _blocked(report, exc.code, exc.detail), EXIT_BLOCKED
    report["summary"]["scanned_files"] += 1
    report["role_policy_file"] = project_relative(policy_path, root)
    report["roles"] = {mid: decl.role for mid, decl in registry.modules.items()}

    # 3. declaration completeness (advisory)
    for m in cfg.modules:
        decl = registry.modules.get(m.module_id)
        if decl is None:
            findings.append(_finding(
                f"EQ-02:role-undeclared:{m.module_id}", SEV_ADVISORY,
                "role-declaration",
                f"module '{m.module_id}' has no role declaration in the "
                f"architecture registry; its dependency edges cannot be "
                f"role-verified (reported UNKNOWN, never PASS)",
                str(m.module_path)))
        elif not decl.responsibilities:
            findings.append(_finding(
                f"EQ-02:responsibility-missing:{m.module_id}", SEV_ADVISORY,
                "responsibility",
                f"module '{m.module_id}' (role {decl.role}) declares no "
                f"responsibilities; a module should state what it owns",
                registry_rel))

    # 4. dependency DIRECTION over the declared graph (ARCH-002)
    graph: Dict[str, set] = {}
    for m in cfg.modules:
        deps = set(m.allowed_dependencies)
        graph[m.module_id] = deps
        src_decl = registry.modules.get(m.module_id)
        for dep in sorted(deps):
            tgt_decl = registry.modules.get(dep)
            src_role = src_decl.role if src_decl else None
            tgt_role = tgt_decl.role if tgt_decl else None
            edge_id = f"{m.module_id}->{dep}"
            if dep not in cfg_ids:
                # Defensive: the frozen config validator already rejects this.
                verdict = VERDICT_UNKNOWN
                findings.append(_finding(
                    f"ARCH-002:unresolved-target:{edge_id}", SEV_UNKNOWN,
                    "dependency-direction",
                    f"declared dependency target '{dep}' is not a configured "
                    f"module; direction cannot be verified", registry_rel))
            elif src_role is None or tgt_role is None:
                verdict = VERDICT_UNKNOWN
                missing = m.module_id if src_role is None else dep
                findings.append(_finding(
                    f"ARCH-002:role-unknown:{edge_id}", SEV_UNKNOWN,
                    "dependency-direction",
                    f"declared dependency {edge_id} cannot be role-verified: "
                    f"module '{missing}' has no registry role "
                    f"(fail-closed, never PASS)", registry_rel))
            else:
                verdict = edge_verdict(policy, src_role, tgt_role)
                if verdict == VERDICT_ILLEGAL:
                    findings.append(_finding(
                        f"ARCH-002:role-direction:{edge_id}", SEV_BLOCKING,
                        "dependency-direction",
                        f"module '{m.module_id}' (role {src_role}) declares a "
                        f"dependency on '{dep}' (role {tgt_role}); role policy "
                        f"'{policy.policy_id}' does not permit "
                        f"{src_role} -> {tgt_role}", registry_rel))
                elif verdict == VERDICT_UNKNOWN:
                    findings.append(_finding(
                        f"ARCH-002:role-not-in-policy:{edge_id}", SEV_UNKNOWN,
                        "dependency-direction",
                        f"declared dependency {edge_id} uses role(s) absent "
                        f"from policy '{policy.policy_id}' "
                        f"({src_role} -> {tgt_role}); direction undeterminable "
                        f"(fail-closed, never PASS)", registry_rel))
            report["declared_edges"].append({
                "source": m.module_id, "target": dep,
                "source_role": src_role, "target_role": tgt_role,
                "verdict": verdict,
            })

    # 5. CYCLE detection — reuse arch-check's ARCH-001 DFS, no reimplementation
    cycles = arch.detect_cycles(graph)
    report["cycles"] = cycles
    for cyc in cycles:
        findings.append(_finding(
            "ARCH-001:cycle:" + "->".join(cyc), SEV_BLOCKING, "module-cycle",
            "circular module dependency: " + " -> ".join(cyc), registry_rel))

    # 6. public-interface vs internal-implementation governance (advisory)
    for m in cfg.modules:
        decl = registry.modules.get(m.module_id)
        declared_public = tuple(decl.public_interfaces) if decl else ()
        exposed = sorted(set(m.public_services) | set(declared_public))
        for type_name in exposed:
            short = type_name.rsplit(".", 1)[-1]
            if arch.is_mapper_type(type_name) or short.endswith("Impl"):
                findings.append(_finding(
                    f"ARCH-002:internal-type-exposed:{m.module_id}:{short}",
                    SEV_ADVISORY, "public-interface",
                    f"module '{m.module_id}' exposes internal-looking type "
                    f"'{type_name}' (Mapper/Impl naming convention); expose "
                    f"public interfaces, not implementations", registry_rel))
            elif (type_name in m.public_services and declared_public
                  and not arch._public_service_match(
                      declared_public, short, type_name)):
                findings.append(_finding(
                    f"ARCH-002:undeclared-public-exposure:{m.module_id}:{short}",
                    SEV_ADVISORY, "public-interface",
                    f"module '{m.module_id}' exposes '{type_name}' via config "
                    f"public_services but the role registry does not declare "
                    f"it as a public interface", registry_rel))

    # 7. data ownership — REUSE arch-check ARCH-003 helpers (no reimplementation)
    owners, conflicts = arch.build_table_owner(cfg)
    report["data_ownership"]["tables"] = owners
    report["data_ownership"]["conflicts"] = conflicts
    for conflict in conflicts:
        # Defensive: the frozen config validator rejects duplicate owners, so
        # this branch is unreachable through a valid config; kept fail-closed.
        table = conflict.get("table", "?")
        findings.append(_finding(
            f"ARCH-003:table-ownership-conflict:{table}", SEV_UNKNOWN,
            "data-ownership",
            f"table '{table}' claimed by multiple modules: "
            f"{conflict.get('owners')}; ownership undeterminable",
            registry_rel))

    # 8. DRIFT detection vs prior snapshot (advisory)
    snapshot_rel = registry.snapshot or DEFAULT_SNAPSHOT_RELPATH
    snapshot_path = root / snapshot_rel
    drift_modules: set = set()
    if registry.snapshot is not None or snapshot_path.is_file():
        if not snapshot_path.is_file():
            return _blocked(
                report, "SNAPSHOT_MISSING",
                f"registry declares snapshot but it does not exist: "
                f"{snapshot_path}"), EXIT_BLOCKED
        try:
            snapshot = load_snapshot(snapshot_path)
        except ArchitectureInputError as exc:
            return _blocked(report, exc.code, exc.detail), EXIT_BLOCKED
        report["summary"]["scanned_files"] += 1
        current = {
            m.module_id: (
                registry.modules[m.module_id].role
                if m.module_id in registry.modules else None,
                frozenset(m.allowed_dependencies),
            ) for m in cfg.modules
        }
        records = compare_snapshot(snapshot, current)
        snapshot_rel_out = project_relative(snapshot_path, root)
        report["drift"] = {
            "snapshot": snapshot_rel_out, "evaluated": True,
            "modules_compared": len(set(snapshot) | set(current)),
        }
        for rec in records:
            drift_modules.add(rec.module_id)
            if rec.kind == "role":
                detail = (f"role changed: {rec.old_role!r} -> {rec.new_role!r}")
            elif rec.kind == "dependencies":
                parts = []
                if rec.added_dependencies:
                    parts.append("added: " + ", ".join(rec.added_dependencies))
                if rec.removed_dependencies:
                    parts.append("removed: " + ", ".join(rec.removed_dependencies))
                detail = "allowed_dependencies drift (" + "; ".join(parts) + ")"
            elif rec.kind == "module-added":
                detail = "module present now but absent from snapshot"
            else:
                detail = "module present in snapshot but absent now"
            findings.append(_finding(
                f"ARCH-DRIFT:{rec.kind}:{rec.module_id}", SEV_ADVISORY,
                "drift",
                f"architecture drift for '{rec.module_id}': {detail}; "
                f"reconcile the declaration or record an ADR",
                snapshot_rel_out))

    # 9. ADR linkage (advisory)
    adr_dirs = [root / ".aegis" / "governance" / "adr",
                AEGIS_DIR / "governance" / "adr"]

    def check_adr(token: str, subject: str) -> None:
        adr_id = normalize_adr_id(token)
        if adr_id is None:
            findings.append(_finding(
                f"ADR-LINK:invalid-id:{subject}:{token}", SEV_ADVISORY,
                "adr-linkage",
                f"ADR reference '{token}' ({subject}) contains no ADR-<n> id",
                registry_rel))
            report["adr_links"].append(
                {"module": subject, "adr_id": token,
                 "resolved": False, "source": None})
            return
        found = find_adr_file(adr_id, adr_dirs)
        if found is None:
            findings.append(_finding(
                f"ADR-LINK:missing:{subject}:{adr_id}", SEV_ADVISORY,
                "adr-linkage",
                f"architecture declaration ({subject}) references {adr_id} "
                f"but no matching ADR file exists in the project or AEGIS "
                f"governance/adr directories", registry_rel))
        source = None
        if found is not None:
            try:
                found.relative_to(root)
                source = "project"
            except ValueError:
                source = "aegis"
        report["adr_links"].append(
            {"module": subject, "adr_id": adr_id,
             "resolved": found is not None, "source": source})

    for token in registry.adr:
        check_adr(token, "registry")
    for mid in sorted(registry.modules):
        for token in registry.modules[mid].adr:
            check_adr(token, mid)
    for mid in sorted(drift_modules):
        decl = registry.modules.get(mid)
        if decl is None or not decl.adr:
            findings.append(_finding(
                f"ADR-LINK:drift-without-adr:{mid}", SEV_ADVISORY,
                "adr-linkage",
                f"module '{mid}' drifted from the snapshot but declares no "
                f"ADR reference; architecture changes should link a decision",
                registry_rel))

    return _finalize(report)


# ---- CLI ---------------------------------------------------------------------

def _emit(report: Dict[str, Any], as_json: bool,
          artifact_path: Optional[Path]) -> None:
    if as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return
    print("AEGIS arch-role-check (WP-A architecture role governance)")
    print(f"  execution_status: {report['execution_status']}")
    summary = report["summary"]
    print(f"  scanned_files: {summary['scanned_files']}  "
          f"findings: {summary['findings_count']}  "
          f"unknown: {summary['unknown_count']}")
    for reason in report["reasons"]:
        print(f"  [blocked] {reason['code']}: {reason['detail']}")
    for f in report["findings"]:
        print(f"  [{f['severity']}] {f['id']} — {f['message']} ({f['location']})")
    if artifact_path is not None:
        print(f"Artifact: {artifact_path}")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="AEGIS v1.1 WP-A architecture role checker. Project root "
                    "is always anchored to the config file, never cwd.")
    sub = parser.add_subparsers(dest="command", required=True)
    scan = sub.add_parser("scan", help="evaluate the opt-in module role registry")
    scan.add_argument("--config", required=True,
                      help="path to aegis-project.yaml")
    scan.add_argument("--registry", default=None,
                      help="override registry path (default: <project_root>/"
                           + DEFAULT_REGISTRY_RELPATH + ")")
    scan.add_argument("--json", action="store_true",
                      help="print the artifact JSON to stdout")
    args = parser.parse_args(argv)

    try:
        cfg = load_config_or_raise(Path(args.config))
    except ConfigValidationError as exc:
        report = _base_report(None)
        report["execution_status"] = STATUS_BLOCKED
        report["reasons"] = [
            {"code": issue.code, "detail": f"{issue.field}: {issue.message}"}
            for issue in exc.issues
        ]
        _emit(report, args.json, None)
        return EXIT_BLOCKED

    registry_path = (Path(args.registry) if args.registry
                     else cfg.project_root / DEFAULT_REGISTRY_RELPATH)
    artifact_path = cfg.project_root / ARTIFACT_RELPATH

    if not registry_path.is_file():
        report = _base_report(cfg)
        report["execution_status"] = STATUS_SKIPPED
        report["registry_file"] = project_relative(registry_path, cfg.project_root)
        exit_code = EXIT_COMPLETED
    else:
        report, exit_code = evaluate(cfg, registry_path)

    try:
        from core.engine.artifact import finalize_artifact
        finalize_artifact(cfg.project_root, ARTIFACT_RELPATH, report,
                          checker_id="arch-role")
    except OSError as exc:
        report["execution_status"] = STATUS_BLOCKED
        report["reasons"].append(
            {"code": "ARTIFACT_WRITE_FAILED",
             "detail": f"cannot write {artifact_path}: {exc}"})
        exit_code = EXIT_BLOCKED

    _emit(report, args.json, artifact_path)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
