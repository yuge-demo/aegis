#!/usr/bin/env python3
"""AEGIS v1.1 WP-D — Code-Quality Governance checker.

Usage:
    python3 .aegis/scripts/quality-check.py scan --config <aegis-project.yaml> \
        [--registry <quality.yaml>] [--json]

Centerpiece: CHANGE COUPLING from real git history — file pairs that frequently
co-change AND span different declared modules (potential hidden responsibility
coupling). Also: hotspots (change frequency), quality baseline + trend
regression, bounded labeled duplication heuristic, branching-keyword density
complexity proxy (never LOC-only, never mechanical file-splitting advice).

Opt-in: the checker evaluates only when the project ships a quality registry at
<project_root>/.aegis/governance/registries/quality.yaml (or --registry).
Absent registry -> SKIPPED (exit 0). Malformed registry / invalid config /
zero scannable source files -> BLOCKED (exit 4). Git unavailable / non-git
project / empty history / corrupt baseline -> UNKNOWN (exit 3). Fail-closed:
an uncertain evaluation is NEVER reported as PASS (EQ-08 / EQ-14).

Exit codes:
    0  COMPLETED / COMPLETED_WITH_FINDINGS (advisory only) / SKIPPED
    2  COMPLETED_WITH_FINDINGS with >= 1 blocking-severity finding
    3  UNKNOWN (>= 1 unknown finding; evaluation incomplete)
    4  BLOCKED (config/registry/zero-scan failure)

Artifact: <project_root>/.aegis/assessments/quality/quality-scan.json
Registration descriptor (parent wires into the frozen engine registry):
    checker_id='quality', script='quality-check.py', args=['scan','--config','{config}'],
    required=False, requires_technology=None, scan_checker=False,
    artifact_relpath='.aegis/assessments/quality/quality-scan.json'

Stdlib + PyYAML + git only. Generic: no project-specific values (core/Project
separation). See governance/adr/ADR-0007-quality-change-coupling.md.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

AEGIS_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AEGIS_DIR))

from core.errors import ConfigValidationError          # noqa: E402
from core.loader import load_config_or_raise           # noqa: E402
from core.quality import baseline as qbaseline         # noqa: E402
from core.quality import complexity as qcomplexity     # noqa: E402
from core.quality import duplication as qduplication   # noqa: E402
from core.quality import git_history as qgit           # noqa: E402
from core.quality import registry as qregistry         # noqa: E402

VERSION = "1.1.0-wpd"
DEFAULT_CONFIG_RELPATH = ".aegis/aegis-project.yaml"
from core.engine.artifact_paths import ARTIFACT_RELPATHS  # noqa: E402
ARTIFACT_RELPATH = ARTIFACT_RELPATHS["quality"]

STATUS_COMPLETED = "COMPLETED"
STATUS_COMPLETED_WITH_FINDINGS = "COMPLETED_WITH_FINDINGS"
STATUS_BLOCKED = "BLOCKED"
STATUS_UNKNOWN = "UNKNOWN"
STATUS_SKIPPED = "SKIPPED"

EXIT_COMPLETED = 0
EXIT_BLOCKING = 2
EXIT_UNKNOWN = 3
EXIT_BLOCKED = 4

SEVERITY_BLOCKING = "blocking"
SEVERITY_ADVISORY = "advisory"
SEVERITY_UNKNOWN = "unknown"

#: source extensions considered per module kind (generic, not project-specific)
EXTENSIONS_BY_KIND = {
    "java": {".java"},
    "frontend": {".vue", ".js", ".jsx", ".ts", ".tsx"},
    "python": {".py"},
    "library": {".java", ".py", ".js", ".jsx", ".ts", ".tsx", ".vue", ".go",
                ".rs", ".c", ".h", ".cpp", ".cc", ".cs", ".rb", ".php",
                ".kt", ".scala"},
}
DEFAULT_EXTENSIONS = EXTENSIONS_BY_KIND["library"]
EXCLUDED_DIR_NAMES = {
    ".git", ".aegis", ".hg", ".svn", "node_modules", "target", "build",
    "dist", "out", "__pycache__", ".venv", "venv", ".idea", ".gradle",
    ".next", ".nuxt", "coverage",
}
MAX_DISCOVERED_FILES = 5000


def _finding(classification: str, rule_id: str, severity: str, message: str,
             related=(), **evidence) -> dict:
    return {
        "rule_id": rule_id,
        "rule": rule_id,
        "related_rules": list(related),
        "classification": classification,
        "severity": severity,
        "message": message,
        "evidence": evidence,
    }


def _unknown(code: str, message: str, **evidence) -> dict:
    return _finding("UNKNOWN", "EQ-14", SEVERITY_UNKNOWN, message,
                    related=("EQ-08",), code=code, **evidence)


def _base_report(status: str, reasons, project_root: Path) -> dict:
    return {
        "version": VERSION,
        "checker": "quality-check",
        "execution_status": status,
        "reasons": list(reasons),
        "project_root": str(project_root),
        "registry_path": None,
        "config": None,
        "summary": {"scanned_files": 0, "findings_count": 0, "unknown_count": 0},
        "metrics": {},
        "git": {"available": False, "toplevel": None, "head": None,
                "commits_analyzed": 0},
        "baseline": {"action": "not_evaluated", "path": None, "regressions": []},
        "findings": [],
    }


def _finalize(report: dict) -> dict:
    findings = report["findings"]
    unknown_count = sum(1 for f in findings if f["classification"] == "UNKNOWN")
    report["summary"]["findings_count"] = len(findings)
    report["summary"]["unknown_count"] = unknown_count
    return report


def exit_code(report: dict) -> int:
    status = report["execution_status"]
    if status == STATUS_BLOCKED:
        return EXIT_BLOCKED
    if status == STATUS_UNKNOWN:
        return EXIT_UNKNOWN
    if status == STATUS_SKIPPED:
        return EXIT_COMPLETED
    if any(f["severity"] == SEVERITY_BLOCKING for f in report["findings"]):
        return EXIT_BLOCKING
    return EXIT_COMPLETED


def discover_source_files(cfg) -> list:
    """Union of module source roots (fallback: module_path), kind-filtered.

    Excludes generated/VCS/governance directories and every declared test root.
    Returns sorted (project-relative POSIX path, absolute Path) pairs.
    """
    root = Path(cfg.scan_root).resolve()
    test_roots = []
    for module in cfg.modules:
        for test_root in module.test_roots:
            test_roots.append(Path(test_root).resolve())
    found = {}
    for module in cfg.modules:
        extensions = EXTENSIONS_BY_KIND.get(module.kind, DEFAULT_EXTENSIONS)
        roots = list(module.source_roots) or [Path(module.module_path)]
        for source_root in roots:
            source_root = Path(source_root)
            if not source_root.is_dir():
                continue
            for path in sorted(source_root.rglob("*")):
                if len(found) >= MAX_DISCOVERED_FILES:
                    break
                if not path.is_file() or path.suffix.lower() not in extensions:
                    continue
                resolved = path.resolve()
                if EXCLUDED_DIR_NAMES.intersection(resolved.parts):
                    continue
                if any(tr == resolved or tr in resolved.parents
                       for tr in test_roots):
                    continue
                try:
                    rel = resolved.relative_to(root)
                except ValueError:
                    continue
                found[rel.as_posix()] = resolved
    return sorted(found.items(), key=lambda item: item[0])


def _evaluate(cfg, settings: dict, registry_path: Path) -> dict:
    root = Path(cfg.project_root).resolve()
    report = _base_report(STATUS_COMPLETED, [], root)
    report["registry_path"] = str(registry_path)
    report["config"] = {"project_id": cfg.project_id,
                        "project_name": cfg.project_name,
                        "schema_version": cfg.schema_version}
    findings = report["findings"]
    cc = settings["change_coupling"]
    hs = settings["hotspots"]
    dup = settings["duplication"]
    cx = settings["complexity"]
    bl = settings["baseline"]

    # ---- file-based domains -------------------------------------------------
    files = discover_source_files(cfg)
    report["summary"]["scanned_files"] = len(files)
    # WP-03: actual scanned paths (source_root-relative) for the coverage contract.
    report["scanned_paths"] = [rel for rel, _ in files]
    report["scanned_count"] = len(files)
    if not files:
        report["execution_status"] = STATUS_BLOCKED
        report["reasons"].append(
            "quality registry is present but zero source files were scannable "
            "(check module source_roots); refusing to report a vacuous PASS")
        return _finalize(report)

    duplicate_groups = []
    if dup["enabled"]:
        duplicate_groups, dup_stats = qduplication.find_duplicate_blocks(
            files,
            min_block_lines=dup["min_block_lines"],
            min_block_tokens=dup["min_block_tokens"],
        )
        report["metrics"]["duplication_stats"] = dup_stats
        for group in duplicate_groups:
            locations = ", ".join(
                f"{loc['file']}:{loc['start_line']}-{loc['end_line']}"
                for loc in group["locations"])
            findings.append(_finding(
                "DUPLICATE_BLOCK", "EQ-05", dup["severity"],
                f"duplicate block ({group['block_lines']} lines) across files: "
                f"{locations} — review whether one authoritative owner should "
                f"exist for this logic; {group['heuristic']}",
                related=("UER-06",), **group))

    # ---- EQ-17 Reuse Before Create: cross-class duplicate private helpers ----
    phd = settings["private_helper_dup"]
    helper_groups = []
    if phd["enabled"]:
        helper_groups, phd_stats = qduplication.find_duplicate_private_helpers(
            files, min_arity=phd["min_arity"])
        report["metrics"]["private_helper_dup_stats"] = phd_stats
        report["metrics"]["private_helper_dup_groups"] = len(helper_groups)
        for group in helper_groups:
            locations = ", ".join(
                f"{loc['file']}:{loc['start_line']}"
                for loc in group["locations"])
            findings.append(_finding(
                "DUPLICATE_HELPER", "EQ-17", phd["severity"],
                f"private helper '{group['helper']}' defined in "
                f"{group['class_count']} classes "
                f"({', '.join(group['classes'])}): {locations} — reuse the "
                f"existing one, sink it into a shared owner, or state why a "
                f"new copy is needed; {group['heuristic']}",
                related=("EQ-05",), **group))

    functions_analyzed = 0
    high_complexity = 0
    max_density = 0.0
    if cx["enabled"]:
        for rel, path in files:
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, ValueError, UnicodeDecodeError):
                continue
            for record in qcomplexity.analyze_file(
                    rel, text, cx["max_branch_density"],
                    cx["min_function_lines"]):
                functions_analyzed += 1
                max_density = max(max_density, record["density"])
                if not record["flagged"]:
                    continue
                high_complexity += 1
                findings.append(_finding(
                    "COMPLEXITY_PROXY", "EQ-07", cx["severity"],
                    f"function '{record['name']}' in {rel}:{record['start_line']} "
                    f"has branching density {record['density']} "
                    f"({record['branch_points']} branch points / "
                    f"{record['body_lines']} body lines) above threshold "
                    f"{cx['max_branch_density']} — review cohesion and change "
                    f"reasons; this is a review signal, NOT a mandate to split "
                    f"files mechanically; {qcomplexity.HEURISTIC_LABEL}",
                    related=("EQ-02",), file=rel, **record))
    report["metrics"]["functions_analyzed"] = functions_analyzed
    report["metrics"]["high_complexity_functions"] = high_complexity
    report["metrics"]["max_branch_density"] = round(max_density, 4)
    report["metrics"]["duplicate_block_groups"] = len(duplicate_groups)

    # ---- git-history domains (change coupling + hotspots) -------------------
    history = None
    if cc["enabled"] or hs["enabled"]:
        history = qgit.collect_history(root, cc["max_commits"])
        report["git"] = {
            "available": history.ok,
            "toplevel": str(history.toplevel) if history.toplevel else None,
            "head": history.head,
            "commits_analyzed": len(history.commits),
        }
        if not history.ok:
            findings.append(_unknown(
                "GIT_HISTORY_UNAVAILABLE",
                f"change coupling / hotspots not evaluable: {history.error} "
                f"— fail-closed, this is not a PASS"))
        elif not history.commits:
            findings.append(_unknown(
                "GIT_HISTORY_EMPTY",
                "no non-merge commits in the analysis window; change coupling "
                "/ hotspots not evaluable — fail-closed, this is not a PASS"))

    cross_pairs = []
    same_module_pairs = 0
    hotspot_total = 0
    if history is not None and history.ok and history.commits:
        if cc["enabled"]:
            coupling = qgit.coupling_pairs(
                history.commits, cfg.modules, root,
                cc["min_cochange_commits"], cc["min_support"])
            cross_pairs = coupling["cross_module"]
            same_module_pairs = len(coupling["same_module"])
            report["metrics"]["same_module_coupling_pairs"] = same_module_pairs
            report["metrics"]["unassigned_coupling_pairs"] = len(
                coupling["unassigned"])
            report["metrics"]["oversized_commits_skipped"] = coupling[
                "oversized_commits_skipped"]
            for pair in cross_pairs:
                findings.append(_finding(
                    "CROSS_MODULE_COUPLING", "EQ-02",
                    cc["cross_module_severity"],
                    f"{pair['file_a']} (module {pair['module_a']}) and "
                    f"{pair['file_b']} (module {pair['module_b']}) co-changed "
                    f"in {pair['cochange_commits']} commits "
                    f"(support {pair['support']}) — potential hidden "
                    f"responsibility coupling across module boundaries; "
                    f"review the shared change reason before moving code",
                    related=("EQ-03", "EQ-12"), **pair))
        if hs["enabled"]:
            hot, hotspot_total = qgit.hotspots(
                history.commits, hs["min_changes"], hs["top"])
            for item in hot:
                findings.append(_finding(
                    "HOTSPOT", "EQ-07", hs["severity"],
                    f"{item['file']} changed {item['changes']} times in the "
                    f"analysis window (>= {hs['min_changes']}) — frequent-change "
                    f"hotspot; prioritize review and test attention here",
                    related=("EQ-12",), **item))
    report["metrics"]["cross_module_coupling_pairs"] = len(cross_pairs)
    report["metrics"]["hotspot_count"] = hotspot_total
    report["metrics"]["commits_analyzed"] = (
        len(history.commits) if history is not None else 0)

    # ---- baseline trend comparison ------------------------------------------
    if bl["enabled"]:
        baseline_path = root / bl["path"]
        report["baseline"]["path"] = str(baseline_path)
        fingerprint = qbaseline.settings_fingerprint(settings)
        head = history.head if history is not None else None
        # A scheduled or dual-root scan may fail after this checker finishes.
        # Only a standalone maintenance scan owns the project's trend snapshot.
        isolated = cfg.runtime_root is not None or cfg.source_root is not None or bool(os.getenv("AEGIS_RUN_ID"))

        def advance(action: str, preview: str) -> None:
            if isolated:
                report["baseline"]["action"] = preview
            else:
                qbaseline.save_baseline(baseline_path, report["metrics"], fingerprint, head)
                report["baseline"]["action"] = action

        prior, error = qbaseline.load_baseline(baseline_path)
        if error is not None:
            findings.append(_unknown(
                "BASELINE_UNREADABLE",
                f"quality baseline trend not evaluable: {error} — the corrupt "
                f"baseline was preserved, not overwritten; fail-closed"))
            report["baseline"]["action"] = "unavailable"
        elif prior is None:
            advance("established", "would_establish")
        elif prior.get("settings_fingerprint") != fingerprint:
            findings.append(_finding(
                "BASELINE_SETTINGS_CHANGED", "EQ-12", SEVERITY_ADVISORY,
                "quality registry settings changed since the baseline was "
                "captured; metrics are not comparable across thresholds",
                previous_fingerprint=prior.get("settings_fingerprint"),
                current_fingerprint=fingerprint))
            advance("reestablished", "would_reestablish")
        else:
            regressions = qbaseline.compare_metrics(
                report["metrics"], prior["metrics"], bl["tolerance"])
            report["baseline"]["regressions"] = regressions
            if regressions:
                for regression in regressions:
                    findings.append(_finding(
                        "QUALITY_REGRESSION", "EQ-12",
                        bl["regression_severity"],
                        f"quality metric '{regression['metric']}' regressed: "
                        f"baseline {regression['baseline']} -> current "
                        f"{regression['current']} (tolerance {bl['tolerance']}); "
                        f"baseline kept until recovery or explicit re-baseline",
                        **regression))
                report["baseline"]["action"] = "kept"
            else:
                advance("updated", "would_update")

    # ---- status --------------------------------------------------------------
    if any(f["classification"] == "UNKNOWN" for f in findings):
        report["execution_status"] = STATUS_UNKNOWN
        report["reasons"].append(
            "one or more quality signals could not be evaluated (fail-closed)")
    elif findings:
        report["execution_status"] = STATUS_COMPLETED_WITH_FINDINGS
    else:
        report["execution_status"] = STATUS_COMPLETED
    return _finalize(report)


def scan_project(config_path: Path, registry_override=None) -> dict:
    """Full scan pipeline. Never raises for invalid inputs; returns a report."""
    try:
        cfg = load_config_or_raise(Path(config_path))
    except ConfigValidationError as exc:
        fallback_root = Path(os.getcwd()).resolve()
        report = _base_report(STATUS_BLOCKED, ["project config invalid"],
                              fallback_root)
        report["config_issues"] = [issue.to_dict() for issue in exc.issues]
        return _finalize(report)
    project_root = Path(cfg.project_root)

    if registry_override is not None:
        registry_path = Path(registry_override).resolve()
        if not registry_path.is_file():
            report = _base_report(
                STATUS_BLOCKED,
                [f"explicit --registry file not found: {registry_path}"],
                project_root)
            report["registry_path"] = str(registry_path)
            return _finalize(report)
    else:
        registry_path = project_root / qregistry.REGISTRY_RELPATH
        if not registry_path.is_file():
            report = _base_report(
                STATUS_SKIPPED,
                ["quality registry absent "
                 f"({qregistry.REGISTRY_RELPATH}); WP-D quality governance is "
                 "opt-in per project"],
                project_root)
            report["config"] = {"project_id": cfg.project_id,
                                "project_name": cfg.project_name,
                                "schema_version": cfg.schema_version}
            return _finalize(report)

    settings, issues = qregistry.load_registry(registry_path, project_root)
    if issues:
        report = _base_report(
            STATUS_BLOCKED,
            [f"quality registry malformed: {issue}" for issue in issues],
            project_root)
        report["registry_path"] = str(registry_path)
        report["config"] = {"project_id": cfg.project_id,
                            "project_name": cfg.project_name,
                            "schema_version": cfg.schema_version}
        return _finalize(report)

    return _evaluate(cfg, settings, registry_path)


def write_artifact(report: dict, project_root: Path) -> Path:
    from core.engine.artifact import finalize_artifact
    return finalize_artifact(project_root, ARTIFACT_RELPATH, report,
                             checker_id="quality")


def emit_stdout(report: dict) -> None:
    print(f"[quality-check] {report['execution_status']} "
          f"v{report['version']}")
    for reason in report["reasons"]:
        print(f"  reason: {reason}")
    summary = report["summary"]
    print(f"  scanned_files={summary['scanned_files']} "
          f"findings={summary['findings_count']} "
          f"unknown={summary['unknown_count']}")
    for finding in report["findings"]:
        print(f"  [{finding['severity']}] {finding['classification']}: "
              f"{finding['message']}")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="AEGIS WP-D code-quality governance checker "
                    "(change coupling, hotspots, baseline trend, duplication, "
                    "complexity proxy)")
    parser.add_argument("mode", nargs="?", default="scan", choices=["scan"])
    parser.add_argument("--config", default=None,
                        help="path to aegis-project.yaml "
                             "(default: ./.aegis/aegis-project.yaml)")
    parser.add_argument("--registry", default=None,
                        help="explicit quality registry path (default: "
                             "<project_root>/.aegis/governance/registries/"
                             "quality.yaml)")
    parser.add_argument("--json", action="store_true",
                        help="print the full artifact JSON to stdout")
    args = parser.parse_args(argv)

    config_path = (Path(args.config).resolve() if args.config
                   else Path(os.getcwd()) / DEFAULT_CONFIG_RELPATH)
    report = scan_project(config_path, args.registry)
    write_artifact(report, Path(report["project_root"]))
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        emit_stdout(report)
    return exit_code(report)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except OSError as exc:  # R2: artifact write failure -> BLOCKED, never PASS
        print(f"quality-check: BLOCKED (artifact write failed: {exc})", file=sys.stderr)
        sys.exit(4)
