#!/usr/bin/env python3
"""Data & Security Governance checker (AEGIS v1.1 WP-F, ADR-0009).

Project-aware, GENERIC security + data-risk scan driven by the unified config
model (core.loader.load_config_or_raise). No framework-specific intelligence is
hardcoded: advisory knowledge lives in YAML data files, secret/code/migration
rules are cross-language patterns.

CLI (domain-checker contract)::

    python3 scripts/security-check.py scan --config PATH_TO_aegis-project.yaml \
        [--registry PATH] [--json]

Opt-in registry: ``<project_root>/.aegis/governance/registries/security.yaml``
(or ``--registry``). Absent default registry => SKIPPED exit 0 (explicitly not
a PASS). Malformed registry / advisory DB / config => BLOCKED exit 4.

Scans (each independently toggleable in the registry):
1. secrets      — built-in patterns + high entropy ALWAYS; gitleaks shells out
                  additively when installed (``--redact``). Missing/failed
                  gitleaks => recorded fallback reason, never a silent PASS.
2. advisories   — generic YAML advisory DB matched against declared
                  dependencies (package.json / requirements*.txt / pom.xml /
                  go.mod / modules[].allowed_dependencies). A finding is formed
                  ONLY on an actual match; undeterminable versions => UNKNOWN.
3. code patterns— eval/exec, disabled TLS verification (blocking).
4. migrations   — destructive DDL, type narrowing, missing rollback.
5. data deletion— unbounded DELETE (blocking); bounded DELETE => impact STUB
                  finding demanding manual review (impact analysis is not
                  implemented and never claimed).

Artifact: ``<project_root>/.aegis/assessments/security/security-scan.json``
(always written, every status). ``--json`` prints the artifact to stdout.

execution_status / exit codes:
    COMPLETED                 0   no findings
    COMPLETED_WITH_FINDINGS   0   non-blocking findings only
    COMPLETED_WITH_FINDINGS   2   >=1 blocking finding (secrets, high-risk
                                  code, destructive DDL, critical/high advisory)
    UNKNOWN                   3   uncertain findings, nothing blocking
    SKIPPED                   0   registry absent / all scans disabled
    BLOCKED                   4   config/registry/advisory DB unusable

Precedence: BLOCKED > blocking findings > UNKNOWN > findings > clean.
Fail-closed: an unexecuted or uncertain check is NEVER reported as PASS.
Redaction: secret VALUES never appear in findings, stdout or the artifact.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

AEGIS_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AEGIS_DIR))

from core.errors import ConfigValidationError            # noqa: E402
from core.loader import load_config_or_raise             # noqa: E402
from core.security import advisories as adv              # noqa: E402
from core.security import code_patterns, files           # noqa: E402
from core.security import migrations, registry, secrets  # noqa: E402

VERSION = "1.1.0-wpf"
CHECKER_ID = "security"
DEFAULT_CONFIG_RELPATH = ".aegis/aegis-project.yaml"
from core.engine.artifact_paths import ARTIFACT_RELPATHS  # noqa: E402
ARTIFACT_RELPATH = ARTIFACT_RELPATHS["security"]

STATUS_COMPLETED = "COMPLETED"
STATUS_WITH_FINDINGS = "COMPLETED_WITH_FINDINGS"
STATUS_UNKNOWN = "UNKNOWN"
STATUS_SKIPPED = "SKIPPED"
STATUS_BLOCKED = "BLOCKED"

EXIT_COMPLETED = 0
EXIT_BLOCKING = 2
EXIT_UNKNOWN = 3
EXIT_BLOCKED = 4

NOT_IMPLEMENTED = [
    "data-deletion impact analysis is a STUB: bounded DELETE statements are "
    "flagged for manual review (row scope, FK cascades, backup); no impact "
    "assessment is computed or claimed",
    "dependency-manifest families discovered but not yet parsed (Pipfile, "
    "pyproject.toml, build.gradle(.kts), Cargo.toml, Gemfile, composer.json, "
    "*.csproj, packages.config, ivy.xml) yield one fail-closed UNKNOWN finding "
    "instead of silent non-coverage",
    "migration ordering is approximated by sorted relative path; cross-file "
    "type history beyond scanned CREATE TABLE DDL is not reconstructed",
]


def _base_report(project_root: Path, config_path: Path) -> dict:
    return {
        "checker": CHECKER_ID,
        "version": VERSION,
        "project_id": None,
        "project_root": str(project_root),
        "config_file": str(config_path),
        "registry_file": None,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "execution_status": STATUS_BLOCKED,
        "exit_code": EXIT_BLOCKED,
        "summary": {
            "scanned_files": 0, "findings_count": 0, "unknown_count": 0,
            "blocking_count": 0, "secret_count": 0, "advisory_count": 0,
            "code_pattern_count": 0, "migration_count": 0,
            "data_deletion_count": 0, "dependencies_declared": 0,
        },
        "secret_scanner": {"gitleaks": "not-run", "builtin": False, "note": ""},
        "findings": [],
        "reasons": [],
        "not_implemented": list(NOT_IMPLEMENTED),
    }


def _finalize(report: dict, findings: list, reasons: list) -> dict:
    report["findings"] = findings
    report["reasons"] = reasons
    s = report["summary"]
    s["findings_count"] = len(findings)
    s["unknown_count"] = sum(1 for f in findings if f["classification"] == "UNKNOWN")
    s["blocking_count"] = sum(1 for f in findings if f["blocking"])
    s["secret_count"] = sum(1 for f in findings if f["category"] == "secret")
    s["advisory_count"] = sum(1 for f in findings if f["category"] == "advisory")
    s["code_pattern_count"] = sum(1 for f in findings if f["category"] == "code-pattern")
    s["migration_count"] = sum(1 for f in findings if f["category"] == "migration")
    s["data_deletion_count"] = sum(1 for f in findings if f["category"] == "data-deletion")
    if s["blocking_count"]:
        report["execution_status"] = STATUS_WITH_FINDINGS
        report["exit_code"] = EXIT_BLOCKING
    elif s["unknown_count"]:
        report["execution_status"] = STATUS_UNKNOWN
        report["exit_code"] = EXIT_UNKNOWN
    elif findings:
        report["execution_status"] = STATUS_WITH_FINDINGS
        report["exit_code"] = EXIT_COMPLETED
    else:
        report["execution_status"] = STATUS_COMPLETED
        report["exit_code"] = EXIT_COMPLETED
    return report


def scan_project(config_path: Path, registry_override=None) -> dict:
    config_path = Path(config_path).resolve()
    # --- config (frozen loader; fail-closed) ---
    try:
        cfg = load_config_or_raise(config_path)
    except ConfigValidationError as exc:
        root = config_path.parent.parent  # <root>/.aegis/aegis-project.yaml
        report = _base_report(root, config_path)
        report["reasons"] = ["config could not be loaded"] + [
            f"{i.code}: {i.message}" for i in exc.issues
        ]
        return report
    except (OSError, FileNotFoundError) as exc:
        root = config_path.parent.parent
        report = _base_report(root, config_path)
        report["reasons"] = [f"config could not be loaded: {exc}"]
        return report

    project_root = Path(cfg.project_root).resolve()
    scan_root = Path(cfg.scan_root).resolve()
    report = _base_report(project_root, config_path)
    report["project_id"] = cfg.project_id
    reasons: list = []
    findings: list = []

    # --- opt-in registry ---
    if registry_override is not None:
        reg_path = Path(registry_override).resolve()
        if not reg_path.is_file():
            report["registry_file"] = str(reg_path)
            report["reasons"] = [f"explicit --registry file not found: {reg_path}"]
            return report
    else:
        reg_path = project_root / registry.REGISTRY_RELPATH
        if not reg_path.is_file():
            report["registry_file"] = str(reg_path)
            report["execution_status"] = STATUS_SKIPPED
            report["exit_code"] = EXIT_COMPLETED
            report["reasons"] = [
                f"security registry not found at {reg_path}; checker is opt-in — "
                "SKIPPED (this is not a PASS)"
            ]
            return report
    report["registry_file"] = str(reg_path)
    try:
        settings = registry.load_registry(reg_path)
    except registry.RegistryError as exc:
        report["reasons"] = [f"malformed security registry: {exc}"]
        return report

    if not any(settings[k]["enabled"] for k in settings):
        report["execution_status"] = STATUS_SKIPPED
        report["exit_code"] = EXIT_COMPLETED
        report["reasons"] = ["all security sub-scans disabled by registry — SKIPPED"]
        return report

    # --- file discovery (bounded, read-only) ---
    source_files = list(files.iter_source_files(scan_root))
    sql_files = list(files.iter_source_files(scan_root, extensions=files.SQL_EXTENSIONS))
    migration_roots = settings["migration_scan"]["migration_roots"]
    if migration_roots is not None:
        prefixes = []
        for mr in migration_roots:
            root_dir = (scan_root / mr).resolve()
            if not root_dir.is_dir():
                report["reasons"] = [
                    f"configured migration_roots entry does not exist: {mr}"
                ]
                return report
            prefixes.append(root_dir.relative_to(scan_root).as_posix().rstrip("/") + "/")
        sql_files = [sf for sf in sql_files if any(sf.rel.startswith(p) for p in prefixes)]
    manifests = files.find_manifests(scan_root)
    scanned = {sf.rel for sf in source_files} | {sf.rel for sf in sql_files}
    scanned |= {sf.rel for sf in manifests}
    report["summary"]["scanned_files"] = len(scanned)
    # WP-03: report the actual scanned paths (source_root-relative) so the trusted
    # coverage contract can verify subset / traversal / symlink, not just a count.
    report["scanned_paths"] = sorted(scanned)
    report["scanned_count"] = len(scanned)

    # --- 1. secrets (built-in always; gitleaks additive) ---
    sec = settings["secret_scan"]
    if sec["enabled"]:
        builtin = secrets.builtin_findings(source_files)
        gl_status, gl_note = "disabled", "gitleaks disabled by registry; built-in scanner only"
        gl_findings = None
        if sec["use_gitleaks"]:
            gl_findings, gl_note = secrets.run_gitleaks(
                scan_root, sec["gitleaks_timeout_seconds"]
            )
            if gl_findings is None:
                gl_status = "absent-or-failed"
                reasons.append(gl_note)  # Tier-2 fallback is recorded, never silent
            else:
                gl_status = "used"
        report["secret_scanner"] = {
            "gitleaks": gl_status, "builtin": True, "note": gl_note,
        }
        findings.extend(secrets.merge_secret_findings(builtin, gl_findings))
    else:
        report["secret_scanner"] = {
            "gitleaks": "disabled", "builtin": False,
            "note": "secret scan disabled by registry",
        }
        reasons.append("secret scan disabled by registry")

    # --- 2. advisories (generic YAML DB vs declared dependencies) ---
    adv_settings = settings["advisory_scan"]
    if adv_settings["enabled"]:
        override = adv_settings["advisory_sources"]
        if override is not None:
            sources = [(reg_path.parent / s).resolve() for s in override]
        else:
            sources = [AEGIS_DIR / "governance" / "advisories"]
            local = project_root / ".aegis" / "governance" / "advisories"
            if local.is_dir():
                sources.append(local)
        if not sources:
            reasons.append("advisory scan enabled but advisory_sources is empty — no database")
        else:
            try:
                database = adv.load_advisories(sources)
            except adv.AdvisoryError as exc:
                report["reasons"] = [f"malformed advisory database: {exc}"]
                return report
            deps, parse_errors = adv.collect_dependencies(scan_root, cfg, manifests)
            report["summary"]["dependencies_declared"] = len(deps)
            for err in parse_errors:
                findings.append({
                    "rule_id": "SEC-ADVISORY-MANIFEST", "category": "advisory",
                    "classification": "UNKNOWN", "severity": "medium",
                    "blocking": False, "file": err.split(": ", 1)[-1].split(":", 1)[0],
                    "line": 1,
                    "evidence": err + " — declared dependencies cannot be fully "
                                "determined (fail-closed UNKNOWN)",
                })
            # manifest families discovered but not parsed -> one honest UNKNOWN
            parsed_names = {"package.json", "pom.xml", "go.mod"}
            unparsed = [
                sf.rel for sf in manifests
                if sf.path.name not in parsed_names
                and not (sf.path.name.startswith("requirements") and sf.path.name.endswith(".txt"))
            ]
            if unparsed:
                findings.append({
                    "rule_id": "SEC-ADVISORY-COVERAGE", "category": "advisory",
                    "classification": "UNKNOWN", "severity": "medium",
                    "blocking": False, "file": unparsed[0], "line": 1,
                    "evidence": "dependency manifests discovered but not parsed by this "
                                "checker version: " + ", ".join(unparsed) +
                                " — advisory coverage incomplete (fail-closed UNKNOWN)",
                })
            findings.extend(adv.match_advisories(database, deps))
    else:
        reasons.append("advisory scan disabled by registry")

    # --- 3. high-risk code patterns ---
    if settings["code_patterns"]["enabled"]:
        findings.extend(code_patterns.scan_code(source_files))
    else:
        reasons.append("code-pattern scan disabled by registry")

    # --- 4/5. migrations + data-deletion stub ---
    mig_on = settings["migration_scan"]["enabled"]
    del_on = settings["data_deletion"]["enabled"]
    if mig_on or del_on:
        mig_findings = migrations.analyze_migrations(sql_files, data_deletion_enabled=del_on)
        if not mig_on:
            mig_findings = [f for f in mig_findings if f["category"] != "migration"]
            reasons.append("migration scan disabled by registry (data-deletion still active)")
        if not del_on:
            reasons.append("data-deletion scan disabled by registry")
        findings.extend(mig_findings)
    else:
        reasons.append("migration and data-deletion scans disabled by registry")

    findings.sort(key=lambda f: (f["file"], f["line"], f["rule_id"]))
    return _finalize(report, findings, reasons)


def emit_stdout(report: dict) -> None:
    status = report["execution_status"]
    for f in report["findings"]:
        print(f"{f['severity'].upper()} {f['classification']} "
              f"{f['file']}:{f['line']} {f['evidence']}")
    s = report["summary"]
    print(f"SUMMARY: status={status} scanned={s['scanned_files']} "
          f"findings={s['findings_count']} blocking={s['blocking_count']} "
          f"unknown={s['unknown_count']}")
    if s["blocking_count"]:
        print("SECURITY_BLOCKING")
    if s["unknown_count"]:
        print("SECURITY_UNKNOWN")
    prefix = "SKIPPED" if status == STATUS_SKIPPED else (
        "BLOCKED" if status == STATUS_BLOCKED else "NOTE")
    for r in report["reasons"]:
        print(f"{prefix}: {r}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="AEGIS data & security governance checker (WP-F)")
    parser.add_argument("mode", nargs="?", default="scan", choices=["scan"])
    parser.add_argument("--config", help="path to aegis-project.yaml")
    parser.add_argument("--registry", help="explicit security registry YAML path")
    parser.add_argument("--json", action="store_true", help="print the full artifact JSON")
    args = parser.parse_args(argv)

    config_path = (
        Path(args.config).resolve() if args.config
        else Path(os.getcwd()) / DEFAULT_CONFIG_RELPATH
    )
    report = scan_project(config_path, registry_override=args.registry)

    from core.engine.artifact import finalize_artifact
    try:
        finalize_artifact(Path(report["project_root"]), ARTIFACT_RELPATH, report,
                          checker_id="security")
    except OSError as exc:
        print(f"SECURITY_SCAN: BLOCKED (artifact write failed: {exc})",
              file=sys.stderr)
        return 4

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        emit_stdout(report)
    return report["exit_code"]


if __name__ == "__main__":
    sys.exit(main())