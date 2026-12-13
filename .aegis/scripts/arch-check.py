#!/usr/bin/env python3
"""AEGIS v1.1 P2-A — Project-aware Architecture Checker.

Replaces the v1.0.0 zichan-hardcoded scanner with a config-driven one:

* Modules, package prefixes, allowed directions, public services, table
  ownership and the exception registry all come from the unified P1 config
  model (core.loader.load_config). This script never parses a second,
  private project configuration.
* Maven structure (single module, multi-module, multi-level aggregators)
  is discovered from pom.xml as STRUCTURAL EVIDENCE ONLY; an aggregator is
  never a business module. Gradle/Python scanners can later be added beside
  discover_maven() without touching the adjudication pipeline.
* Real dependencies come from source scanning (imports + the seven
  injection forms preserved verbatim from v1.0.0), each with file:line
  evidence. allowed_dependencies only expresses permitted direction and
  never generates dependency edges.
* Zero-scan protection: missing config/modules/source roots, empty sources
  or unmappable packages return BLOCKED/UNKNOWN, never PASS.

Consumer contracts preserved (both consumers are frozen in P2-A):
* gate-check.py     — exit code + stdout markers NEW_VIOLATION / WRITE.
* baseline-check.py — phase2.1-scan.json summary.{total_findings,
  new_violations, existing_exceptions, compliant, import_cycles,
  injection_cycles} and findings[].{rule, classification, source_module,
  target_module, file, target_type, status}; file paths are project-root
  relative (baseline hash_file joins them against its cwd).

Exit codes: 0 COMPLETED, 2 BLOCKED, 3 UNKNOWN. BLOCKED/UNKNOWN never write
the scan artifact, so a stale artifact cannot mask a failed scan.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import yaml

# Unified config model (P1). This script lives in <aegis>/.aegis/scripts/,
# so the core package sits one level up. No second config parser exists here.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.loader import ConfigResult, load_config  # noqa: E402
from core.models import Module, ProjectConfig  # noqa: E402

# ---- Execution status / exit codes (EQ-14: BLOCKED/UNKNOWN are not PASS) ----

STATUS_COMPLETED = "COMPLETED"
STATUS_BLOCKED = "BLOCKED"
STATUS_UNKNOWN = "UNKNOWN"
EXIT_COMPLETED = 0
EXIT_BLOCKED = 2
EXIT_UNKNOWN = 3

DEFAULT_CONFIG_RELPATH = os.path.join(".aegis", "aegis-project.yaml")
from core.engine.artifact_paths import ARTIFACT_RELPATHS  # noqa: E402
ARTIFACT_RELPATH = ARTIFACT_RELPATHS["arch"]

Classifier = Callable[[str], Optional[str]]


# ---- Shared helpers ----

def strip_comments(content: str) -> str:
    """Remove Java comments WITHOUT shifting line numbers (P2-A).

    v1.0.0 deleted block comments outright, which moved every subsequent
    line; P2-A blanks them with the same number of newlines so file:line
    evidence stays accurate. The non-comment text seen by the detection
    regexes is unchanged.
    """
    content = re.sub(r'//[^\n]*', '', content)

    def _blank(m: "re.Match[str]") -> str:
        return '\n' * m.group(0).count('\n')

    return re.sub(r'/\*.*?\*/', _blank, content, flags=re.DOTALL)


def strip_generics(type_name: str) -> str:
    """List<IOrderService> -> List (preserve v1.0.0)."""
    return re.sub(r'<.*>', '', type_name).strip()


def resolve_import_type(short_name: str, imports: List[str]) -> Optional[str]:
    """Resolve short type name to FQN via imports (v1.0.0 semantics: None
    when the type has no matching import)."""
    for imp in imports:
        if imp.endswith("." + short_name) or imp.rsplit(".", 1)[-1] == short_name:
            return imp
    return None


def is_mapper_type(type_name: str) -> bool:
    """Preserve v1.0.0 semantics."""
    return "Mapper" in type_name and type_name.endswith("Mapper")


def is_service_interface(type_name: str) -> bool:
    """Preserve v1.0.0 semantics."""
    return type_name.startswith("I") and type_name.endswith("Service")


def _line_of(content: str, pos: int) -> int:
    return content.count('\n', 0, pos) + 1


def _rel(path: Path, root: Path) -> str:
    """Project-root-relative path with forward slashes (baseline contract)."""
    return os.path.relpath(str(path), str(root)).replace(os.sep, "/")


# ---- Maven structure discovery (structural evidence, never authority) ----

_MVN_NS = "{http://maven.apache.org/POM/4.0.0}"


def _pom_find(el: ET.Element, tag: str) -> Optional[ET.Element]:
    found = el.find(_MVN_NS + tag)
    if found is None:
        found = el.find(tag)  # tolerate namespace-less poms
    return found


def _pom_text(el: ET.Element, tag: str) -> str:
    child = _pom_find(el, tag)
    if child is None or child.text is None:
        return ""
    return child.text.strip()


def discover_maven(project_root: Path) -> Dict[str, Any]:
    """Walk the pom.xml aggregator tree (single/multi/multi-level).

    Aggregators (packaging=pom or declaring <modules>) are structure, never
    business modules. Stdlib ElementTree only: poms are parsed, never
    executed, and no new dependency is introduced. A pom that cannot be
    read is reported as structural evidence, not a scan blocker — the
    unified config remains the authority on module identity.
    """
    nodes: Dict[str, Any] = {}
    if not (project_root / "pom.xml").is_file():
        return {"present": False, "nodes": nodes}
    stack = ["."]
    seen = set()
    while stack:
        rel = os.path.normpath(stack.pop())
        if rel in seen:
            continue
        seen.add(rel)
        pom = project_root / rel / "pom.xml"
        if not pom.is_file():
            nodes[rel] = {"artifact_id": "", "packaging": "", "modules": [],
                          "is_aggregator": False, "parse_error": "pom.xml missing"}
            continue
        try:
            root_el = ET.parse(pom).getroot()
        except (ET.ParseError, OSError) as exc:
            nodes[rel] = {"artifact_id": "", "packaging": "", "modules": [],
                          "is_aggregator": False, "parse_error": str(exc)}
            continue
        packaging = _pom_text(root_el, "packaging") or "jar"
        artifact = _pom_text(root_el, "artifactId")
        children: List[str] = []
        mods_el = _pom_find(root_el, "modules")
        if mods_el is not None:
            for m in mods_el:
                txt = (m.text or "").strip()
                if txt:
                    children.append(os.path.normpath(os.path.join(rel, txt)))
        nodes[rel] = {
            "artifact_id": artifact,
            "packaging": packaging,
            "modules": children,
            "is_aggregator": packaging == "pom" or bool(children),
            "parse_error": None,
        }
        stack.extend(children)
    return {"present": True, "nodes": nodes}


# ---- Module identification guards (config is authoritative) ----

def build_classifier(modules: List[Module]) -> Classifier:
    """Longest effective package prefix wins, segment-boundary aware (P2-A fix
    over v1.0.0 raw startswith; B2 extends to multiple prefixes per module via
    Module.effective_package_prefixes — singular package_prefix stays compatible).
    com.example.service never matches com.example.services (boundary + '.')."""
    prefixes = sorted(
        [(p, m.module_id) for m in modules for p in m.effective_package_prefixes],
        key=lambda t: len(t[0]), reverse=True)

    def classify(pkg_or_fqn: str) -> Optional[str]:
        for prefix, mid in prefixes:
            if pkg_or_fqn == prefix or pkg_or_fqn.startswith(prefix + "."):
                return mid
        return None

    return classify


def identify_modules(cfg: ProjectConfig, maven: Dict[str, Any]
                     ) -> Tuple[List[Dict[str, str]], List[Dict[str, Any]]]:
    """Return (blocking reasons, structural findings) for module identity."""
    reasons: List[Dict[str, str]] = []
    findings: List[Dict[str, Any]] = []
    java_modules = [m for m in cfg.modules if m.kind == "java"]
    if not cfg.modules:
        reasons.append({"code": "NO_MODULES",
                        "detail": "config declares no modules"})
    if not java_modules:
        reasons.append({"code": "NO_JAVA_MODULES",
                        "detail": "config declares no java module to scan"})
    covered = set()
    for m in cfg.modules:
        rel = _rel(m.module_path, cfg.scan_root)
        covered.add(rel)
        if not m.module_path.is_dir():
            reasons.append({"code": "MODULE_PATH_MISSING",
                            "detail": f"module {m.module_id}: path does not exist: {rel}"})
            continue
        if m.kind != "java":
            continue  # non-java modules are structure-checked only
        if not m.effective_package_prefixes:
            reasons.append({"code": "PACKAGE_PREFIX_MISSING",
                            "detail": f"java module {m.module_id}: package_prefix or "
                                      f"package_prefixes is required"})
        if not m.source_roots:
            reasons.append({"code": "NO_SOURCE_ROOTS",
                            "detail": f"java module {m.module_id}: no source_roots declared"})
        for sr in m.source_roots:
            if not sr.is_dir():
                reasons.append({"code": "SOURCE_ROOT_MISSING",
                                "detail": f"module {m.module_id}: source root does not exist: "
                                          f"{_rel(sr, cfg.scan_root)}"})
        if maven["present"]:
            node = maven["nodes"].get(rel)
            if node is not None and node["is_aggregator"]:
                reasons.append({"code": "AGGREGATOR_AS_MODULE",
                                "detail": f"java module {m.module_id} points at Maven aggregator "
                                          f"{rel} (packaging={node['packaging']}); aggregators are "
                                          f"never business modules"})
            elif node is None:
                findings.append({"code": "MODULE_OUTSIDE_MAVEN_TREE", "severity": "WARN",
                                 "detail": f"java module {m.module_id} ({rel}) is not part of the "
                                           f"discovered Maven tree"})
    if maven["present"]:
        for rel, node in sorted(maven["nodes"].items()):
            if node["parse_error"]:
                findings.append({"code": "MAVEN_POM_UNREADABLE", "severity": "WARN",
                                 "detail": f"{rel}/pom.xml: {node['parse_error']}"})
            elif not node["is_aggregator"] and rel not in covered:
                findings.append({"code": "UNDECLARED_MAVEN_MODULE", "severity": "INFO",
                                 "detail": f"Maven leaf {rel} ({node['artifact_id']}) is not "
                                           f"declared in config; not scanned"})
    return reasons, findings


# ---- Java parsing (seven injection forms preserved verbatim) ----

def parse_java_file(filepath: Path, classify: Classifier) -> Dict[str, Any]:
    """Parse one Java file. Detection regexes are preserved verbatim from
    v1.0.0; P2-A adds line numbers to every import/injection record."""
    with open(filepath, encoding="utf-8", errors="replace") as f:
        content = f.read()
    clean = strip_comments(content)

    pkg_match = re.search(r'package\s+([\w.]+)\s*;', clean)
    pkg = pkg_match.group(1) if pkg_match else ""
    imports = [(m.group(1), _line_of(clean, m.start()))
               for m in re.finditer(r'import\s+([\w.]+)\s*;', clean)]
    import_names = [name for name, _ in imports]

    injections: List[Dict[str, Any]] = []

    def _add(type_name: str, field_name: str, form: str, pos: int) -> None:
        injections.append({"type_name": type_name, "field_name": field_name,
                           "form": form, "line": _line_of(clean, pos)})

    # 1. @Autowired field injection (v1.0.0 regex verbatim)
    for m in re.finditer(r'@Autowired\s+(?:private|public|protected)\s+(\w[\w<>,\s]*?)\s+(\w+)\s*;', clean):
        _add(strip_generics(m.group(1)), m.group(2), "FIELD_AUTOWIRED", m.start())

    # 2. @Resource field injection (v1.0.0 regex verbatim)
    for m in re.finditer(r'@Resource\s+(?:private|public|protected)\s+(\w[\w<>,\s]*?)\s+(\w+)\s*;', clean):
        _add(strip_generics(m.group(1)), m.group(2), "FIELD_RESOURCE", m.start())

    # 3 & 4. Constructor injection, with or without @Autowired (v1.0.0 verbatim)
    class_match = re.search(r'public\s+class\s+(\w+)', clean)
    class_name = class_match.group(1) if class_match else filepath.stem
    ctor_pattern = rf'(@Autowired\s+)?public\s+{re.escape(class_name)}\s*\(([^)]*)\)'
    for m in re.finditer(ctor_pattern, clean):
        params_str = m.group(2)
        for param in params_str.split(','):
            param = param.strip()
            parts = param.split()
            if len(parts) >= 2:
                type_part = strip_generics(parts[-2])
                name_part = parts[-1]
                form = "CONSTRUCTOR_AUTOWIRED" if m.group(1) else "CONSTRUCTOR"
                _add(type_part, name_part, form, m.start())

    # 5 & 6. Setter injection (v1.0.0 regex verbatim)
    for m in re.finditer(r'@(Autowired|Resource)\s+(?:public|protected)\s+void\s+set(\w+)\s*\(\s*(\w[\w<>,\s]*?)\s+(\w+)\s*\)', clean):
        form = "SETTER_AUTOWIRED" if m.group(1) == "Autowired" else "SETTER_RESOURCE"
        _add(strip_generics(m.group(3)), m.group(4), form, m.start())

    # 7. Lombok @RequiredArgsConstructor (v1.0.0 verbatim)
    if re.search(r'@RequiredArgsConstructor', clean):
        for m in re.finditer(r'private\s+final\s+(\w[\w<>,\s]*?)\s+(\w+)\s*;', clean):
            field_start = clean.rfind('@', 0, m.start())
            if field_start >= 0 and '@Autowired' in clean[field_start:m.start()]:
                continue
            _add(strip_generics(m.group(1)), m.group(2), "LOMBOK_REQUIRED_ARGS", m.start())

    # Mapper method calls (v1.0.0 regex verbatim; evidence only, ARCH-003 scans XML)
    mapper_calls = re.findall(r'(\w+Mapper)\.(select|insert|update|delete)\w+', clean)

    return {
        "file": str(filepath),
        "package": pkg,
        "module": classify(pkg),
        "imports": imports,
        "import_names": import_names,
        "injections": injections,
        "class_name": class_name,
        "mapper_calls": mapper_calls,
        "content": clean,
    }


def collect_java_files(cfg: ProjectConfig
                       ) -> Tuple[List[Path], Dict[str, str], List[Dict[str, Any]]]:
    """All .java under declared java source roots. Ownership is the module whose
    declared source_root MOST SPECIFICALLY contains the file (longest containing
    source_root, path-segment boundary aware) — never module_path, never config
    iteration order (B2 / ADR-0001). One physical module_path may host several
    logical modules with distinct source_roots.

    Overlapping source_roots of different specificity resolve deterministically
    to the longest root. A file contained by equally specific source_roots of
    DIFFERENT modules is ambiguous: it is returned in `ambiguities` and gets no
    owner (the scan fails closed). Files under no declared source_root are never
    collected and never attributed to the nearest Maven module.

    Returns (files, owner, ambiguities).
    """
    java_modules = [m for m in cfg.modules if m.kind == "java"]
    roots: List[Tuple[str, str]] = []
    for m in java_modules:
        for sr in m.source_roots:
            if sr.is_dir():
                roots.append((str(sr), m.module_id))
    files: Dict[str, Path] = {}
    owner: Dict[str, str] = {}
    ambiguities: List[Dict[str, Any]] = []
    for sr_str, _mid in roots:
        for p in sorted(Path(sr_str).rglob("*.java")):
            if not p.is_file():
                continue
            key = str(p)
            if key in files:
                continue
            files[key] = p
            containing = [(s, mid) for (s, mid) in roots
                          if key.startswith(s + os.sep)]
            if not containing:
                continue
            max_len = max(len(s) for s, _ in containing)
            top_modules = sorted({mid for s, mid in containing if len(s) == max_len})
            if len(top_modules) > 1:
                ambiguities.append({
                    "file": _rel(p, cfg.scan_root),
                    "modules": top_modules,
                    "source_roots": sorted({s for s, _ in containing if len(s) == max_len}),
                })
            else:
                owner[key] = top_modules[0]
    return list(files.values()), owner, ambiguities


# ---- Exception registry (v1.0.0 key semantics, config-driven source) ----

def load_exceptions(cfg: ProjectConfig
                    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]], List[Dict[str, Any]]]:
    """Return (entries, blocking reasons, structural findings).

    Registry source: governance.exceptions_path (unified config model).
    v1.0.0 matching key is preserved: source_module:target_module:target_class
    (short class name). Optional narrowing: rule / file / operation / expires.
    """
    path = cfg.governance.exceptions_path
    if path is None:
        return [], [], [{"code": "EXCEPTIONS_NOT_CONFIGURED", "severity": "INFO",
                         "detail": "governance.exceptions_path is not set; no exceptions loaded"}]
    if not path.is_file():
        return [], [], [{"code": "EXCEPTIONS_FILE_MISSING", "severity": "WARN",
                         "detail": f"exceptions file does not exist: {_rel(path, cfg.project_root)}; "
                                   f"scanning without registered exceptions"}]
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    except (yaml.YAMLError, OSError, UnicodeDecodeError) as exc:
        return [], [{"code": "EXCEPTIONS_UNREADABLE",
                     "detail": f"{_rel(path, cfg.project_root)}: {exc}"}], []
    if not isinstance(raw, dict) or not isinstance(raw.get("exceptions"), list):
        return [], [{"code": "EXCEPTIONS_INVALID",
                     "detail": f"{_rel(path, cfg.project_root)}: expected a mapping with an "
                               f"'exceptions' list"}], []
    entries: List[Dict[str, Any]] = []
    for i, e in enumerate(raw["exceptions"]):
        where = f"{_rel(path, cfg.project_root)}: exceptions[{i}]"
        if not isinstance(e, dict):
            return [], [{"code": "EXCEPTIONS_INVALID", "detail": f"{where}: not a mapping"}], []
        for req in ("source_module", "target_module", "target_class"):
            if not isinstance(e.get(req), str) or not e[req].strip():
                return [], [{"code": "EXCEPTIONS_INVALID",
                             "detail": f"{where}: '{req}' must be a non-empty string"}], []
        op = e.get("operation")
        if op is not None and op not in ("READ", "WRITE"):
            return [], [{"code": "EXCEPTIONS_INVALID",
                         "detail": f"{where}: operation must be READ or WRITE"}], []
        expires = e.get("expires")
        if expires is not None:
            try:
                date.fromisoformat(str(expires))
            except ValueError:
                return [], [{"code": "EXCEPTIONS_INVALID",
                             "detail": f"{where}: expires must be an ISO date (YYYY-MM-DD)"}], []
        entries.append(e)
    return entries, [], []


def match_exception(entries: List[Dict[str, Any]], rule: str, source_module: str,
                    target_module: str, target_class: str, file_rel: str,
                    operation: str) -> Optional[Tuple[Dict[str, Any], bool]]:
    """v1.0.0 key semantics + optional narrowing. Returns (entry, expired)."""
    for e in entries:
        if e["source_module"] != source_module:
            continue
        if e["target_module"] != target_module:
            continue
        if e["target_class"] != target_class:
            continue
        if e.get("rule") and e["rule"] != rule:
            continue
        if e.get("file") and str(e["file"]).replace(os.sep, "/") != file_rel:
            continue
        if e.get("operation") and e["operation"] != operation:
            continue
        expired = False
        if e.get("expires"):
            expired = date.today() > date.fromisoformat(str(e["expires"]))
        return e, expired
    return None


# ---- Dependency graphs and cycles (detect_cycles preserved verbatim) ----

def detect_cycles(graph: Dict[str, set]) -> List[List[str]]:
    """Find all cycles in directed graph using DFS (preserve v1.0.0)."""
    cycles = []
    visited = set()
    rec_stack = set()

    def dfs(node: str, path: List[str]) -> None:
        visited.add(node)
        rec_stack.add(node)
        path.append(node)
        for neighbor in sorted(graph.get(node, set())):
            if neighbor not in visited:
                dfs(neighbor, path)
            elif neighbor in rec_stack:
                idx = path.index(neighbor)
                cycle = path[idx:] + [neighbor]
                if cycle not in cycles:
                    cycles.append(cycle)
        path.pop()
        rec_stack.discard(node)

    for node in sorted(graph):
        if node not in visited:
            dfs(node, [])
    return cycles


def _public_service_match(public_services: Tuple[str, ...], short_name: str, fqn: str) -> bool:
    for entry in public_services:
        if entry == short_name or entry == fqn or entry.endswith("." + short_name):
            return True
    return False


def adjudicate_record(rec: Dict[str, Any], cfg: ProjectConfig,
                      exceptions: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Classify one real cross-module dependency edge (P2-A pipeline)."""
    src = cfg.module(rec["source_module"])
    tgt = cfg.module(rec["target_module"])
    cls = rec["target_class"]
    fqn = rec["target_fqn"]
    if is_mapper_type(cls):
        kind = "mapper"
    elif cls.endswith("ServiceImpl"):
        kind = "impl"
    elif is_service_interface(cls) or cls.endswith("Service"):
        kind = "service"
    else:
        kind = "other"
    operation = "WRITE" if kind in ("mapper", "impl") else "READ"
    rule = "ARCH-002"
    reason = ""
    exc = match_exception(exceptions, rule, rec["source_module"], rec["target_module"],
                          cls, rec["file"], operation)
    if exc is not None:
        entry, expired = exc
        classification = "EXPIRED_EXCEPTION" if expired else "EXISTING_EXCEPTION"
        reason = str(entry.get("reason", "registered exception"))
        exception_id = entry.get("exception_id")
    else:
        exception_id = None
        allowed = src.allowed_dependencies if src is not None else ()
        if rec["target_module"] not in allowed:
            classification = "NEW_VIOLATION"
            reason = "DISALLOWED_DIRECTION"
        elif kind in ("mapper", "impl"):
            classification = "NEW_VIOLATION"
            reason = "NON_PUBLIC_INTERFACE"
        elif kind == "service" and tgt is not None and _public_service_match(
                tgt.public_services, cls, fqn):
            classification = "COMPLIANT"
            reason = "PUBLIC_SERVICE"
        else:
            classification = "CROSS_MODULE"
            rule = "ARCH-GENERAL"
            reason = "ALLOWED_DIRECTION_NON_PUBLIC"
    finding = {
        "rule": rule,
        "source_module": rec["source_module"],
        "target_module": rec["target_module"],
        "file": rec["file"],
        "line": rec["line"],
        "target_type": cls,
        "target_class_fqn": fqn,
        "dependency_type": rec["form"],
        "operation": operation,
        "classification": classification,
        "reason": reason,
        "status": "NEW" if classification == "NEW_VIOLATION" else "EXISTING",
        "detail": f"{rec['source_module']} -> {rec['target_module']}.{cls} "
                  f"({kind}) via {rec['form']} at {rec['file']}:{rec['line']}",
    }
    if exception_id:
        finding["exception_id"] = exception_id
    return finding


def build_dependency_records(parsed_files: List[Dict[str, Any]], owner: Dict[str, str],
                             cfg: ProjectConfig, classify: Classifier
                             ) -> Tuple[List[Dict[str, Any]], int]:
    """Real cross-module edges from source scanning, with file:line evidence.
    Returns (records, unresolved_injection_count)."""
    records: List[Dict[str, Any]] = []
    seen = set()
    unresolved = 0
    for pf in parsed_files:
        src = owner.get(pf["file"]) or pf["module"]
        if src is None:
            continue
        file_rel = _rel(Path(pf["file"]), cfg.scan_root)

        def _push(fqn: str, form: str, line: int) -> None:
            tgt_mod = classify(fqn)
            if tgt_mod is None or tgt_mod == src:
                return
            key = (file_rel, line, fqn, form)
            if key in seen:
                return
            seen.add(key)
            records.append({"source_module": src, "target_module": tgt_mod,
                            "target_fqn": fqn, "target_class": fqn.rsplit(".", 1)[-1],
                            "form": form, "file": file_rel, "line": line})

        # import dependencies (real edges, v1.0.0 used them for cycles only;
        # P2-A adjudicates them with the same pipeline, evidence preserved)
        for imp, line in pf["imports"]:
            _push(imp, "IMPORT", line)
        # injection dependencies (short names resolved via the import table)
        for inj in pf["injections"]:
            fqn = resolve_import_type(inj["type_name"], pf["import_names"])
            if fqn is None or classify(fqn) is None:
                unresolved += 1
                continue
            _push(fqn, inj["form"], inj["line"])
    return records, unresolved


# ---- ARCH-003: mapper XML table ownership (v1.0.0 regexes preserved) ----

def scan_mapper_xmls(cfg: ProjectConfig, classify: Classifier,
                     table_owner: Dict[str, str],
                     exceptions: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    for m in cfg.modules:
        if m.kind != "java":
            continue
        for mr in m.mapper_roots:
            if not mr.is_dir():
                continue
            for xml_file in sorted(mr.rglob("*.xml")):
                try:
                    with open(xml_file, encoding="utf-8", errors="replace") as f:
                        content = f.read()
                except OSError:
                    continue
                file_rel = _rel(xml_file, cfg.scan_root)
                ns_match = re.search(r'namespace="([^"]+)"', content)
                namespace = ns_match.group(1) if ns_match else ""
                ns_module = classify(namespace) if namespace else None
                for tm in re.finditer(r'(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM|FROM|JOIN)\s+(\w+)', content):
                    tbl = tm.group(1).lower()
                    if tbl.startswith(("#", "$")):
                        continue
                    owner = table_owner.get(tbl)
                    if owner is None or owner == m.module_id:
                        continue
                    line = _line_of(content, tm.start())
                    verb = tm.group(0).split()[0].upper()
                    operation = "WRITE" if verb in ("INSERT", "UPDATE", "DELETE") else "READ"
                    exc = match_exception(exceptions, "ARCH-003", m.module_id, owner,
                                          tbl, file_rel, operation)
                    if exc is not None:
                        entry, expired = exc
                        classification = "EXPIRED_EXCEPTION" if expired else "EXISTING_EXCEPTION"
                    else:
                        classification = "EXISTING_UNREGISTERED"
                    findings.append({
                        "rule": "ARCH-003",
                        "source_module": m.module_id,
                        "target_module": owner,
                        "file": file_rel,
                        "line": line,
                        "table": tbl,
                        "namespace": namespace,
                        "namespace_module": ns_module,
                        "target_type": tbl,
                        "dependency_type": "XML_SQL_DEPENDENCY",
                        "operation": operation,
                        "classification": classification,
                        "status": "EXISTING",
                        "detail": f"{m.module_id} mapper XML references table '{tbl}' owned by "
                                  f"{owner} at {file_rel}:{line}",
                    })
    return findings


def build_table_owner(cfg: ProjectConfig) -> Tuple[Dict[str, str], List[Dict[str, Any]]]:
    owner: Dict[str, str] = {}
    conflicts: Dict[str, List[str]] = defaultdict(list)
    for m in cfg.modules:
        for tbl in m.owned_tables:
            key = tbl.lower()
            conflicts[key].append(m.module_id)
    findings: List[Dict[str, Any]] = []
    for tbl, mods in sorted(conflicts.items()):
        if len(mods) > 1:
            findings.append({"code": "TABLE_OWNERSHIP_CONFLICT", "severity": "UNKNOWN",
                             "detail": f"table '{tbl}' claimed by multiple modules: "
                                       f"{', '.join(mods)}; excluded from ownership map"})
        else:
            owner[tbl] = mods[0]
    return owner, findings


# ---- Scan orchestration ----

def _base_report(status: str, reasons: List[Dict[str, str]]) -> Dict[str, Any]:
    return {
        "version": "2.0.0",
        "execution_status": status,
        "reasons": reasons,
        "findings": [],
        "structure_findings": [],
        "summary": {
            "total_findings": 0, "new_violations": 0, "existing_exceptions": 0,
            "expired_exceptions": 0, "compliant": 0, "cross_module": 0,
            "import_cycles": 0, "injection_cycles": 0,
        },
    }


def run_check(config_path: Optional[Path]) -> Dict[str, Any]:
    """Full project-aware architecture scan. Pure function of the config
    file and the project tree it anchors — never of os.getcwd()."""
    path = Path(config_path) if config_path is not None else Path(DEFAULT_CONFIG_RELPATH)
    result: ConfigResult = load_config(path)
    if result.config is None:
        reasons = [{"code": "CONFIG_INVALID",
                    "detail": f"{issue.code} at {issue.field}: {issue.message}"}
                   for issue in result.issues]
        if not reasons:
            reasons = [{"code": "CONFIG_INVALID", "detail": f"config not loadable: {path}"}]
        return _base_report(STATUS_BLOCKED, reasons)
    cfg = result.config
    report = _base_report(STATUS_COMPLETED, [])
    report["mode"] = cfg.governance.mode
    report["project_id"] = cfg.project_id
    report["project_root"] = str(cfg.project_root)
    report["config_file"] = str(cfg.config_file)
    for issue in result.issues:
        report["structure_findings"].append(
            {"code": "CONFIG_WARNING", "severity": "WARN",
             "detail": f"{issue.code} at {issue.field}: {issue.message}"})

    maven = discover_maven(cfg.scan_root)
    report["maven"] = maven
    reasons, structure = identify_modules(cfg, maven)
    report["structure_findings"].extend(structure)

    exceptions, exc_reasons, exc_structure = load_exceptions(cfg)
    reasons.extend(exc_reasons)
    report["structure_findings"].extend(exc_structure)

    if reasons:
        report["execution_status"] = STATUS_BLOCKED
        report["reasons"] = reasons
        return report

    java_modules = [m for m in cfg.modules if m.kind == "java"]
    classify = build_classifier(java_modules)

    files, owner, ambiguities = collect_java_files(cfg)
    if not files:
        report["execution_status"] = STATUS_BLOCKED
        report["reasons"] = [{"code": "ALL_SOURCES_EMPTY",
                              "detail": "no .java files found under any declared source root"}]
        return report
    if ambiguities:
        report["execution_status"] = STATUS_BLOCKED
        report["reasons"] = [
            {"code": "SOURCE_ROOT_AMBIGUOUS",
             "detail": f"{a['file']} is claimed by modules {', '.join(a['modules'])} "
                       f"via equally specific source_roots "
                       f"({', '.join(_rel(Path(s), cfg.scan_root) for s in a['source_roots'])}); "
                       f"ownership is ambiguous — declare disjoint or nested source_roots"}
            for a in ambiguities]
        return report

    parsed = [parse_java_file(p, classify) for p in files]
    mapped = [pf for pf in parsed if pf["module"] is not None]
    if not mapped:
        report["execution_status"] = STATUS_UNKNOWN
        report["reasons"] = [{"code": "PACKAGE_MAPPING_EMPTY",
                              "detail": f"{len(parsed)} java files scanned but none maps to a "
                                        f"declared package_prefix"}]
        return report
    for m in java_modules:
        if not any(owner.get(str(p)) == m.module_id for p in files):
            report["structure_findings"].append(
                {"code": "MODULE_EMPTY", "severity": "WARN",
                 "detail": f"java module {m.module_id} has no java files under its source roots"})

    # ADR-0001 D2 also applies to referenced libraries. They can own a
    # dependency target, but cannot establish Java source coverage.
    classify_target = build_classifier([m for m in cfg.modules if m.kind in ("java", "library")])
    records, unresolved = build_dependency_records(parsed, owner, cfg, classify_target)
    findings = [adjudicate_record(r, cfg, exceptions) for r in records]

    table_owner, table_structure = build_table_owner(cfg)
    report["structure_findings"].extend(table_structure)
    findings.extend(scan_mapper_xmls(cfg, classify, table_owner, exceptions))

    import_graph: Dict[str, set] = defaultdict(set)
    injection_graph: Dict[str, set] = defaultdict(set)
    for r in records:
        if r["form"] == "IMPORT":
            import_graph[r["source_module"]].add(r["target_module"])
        else:
            injection_graph[r["source_module"]].add(r["target_module"])
    import_cycles = detect_cycles(dict(import_graph))
    injection_cycles = detect_cycles(dict(injection_graph))

    report["findings"] = findings
    report["import_graph"] = {k: sorted(v) for k, v in import_graph.items()}
    report["injection_graph"] = {k: sorted(v) for k, v in injection_graph.items()}
    report["cycles"] = {"import": import_cycles, "injection": injection_cycles}
    report["injection_forms_detected"] = sorted({r["form"] for r in records if r["form"] != "IMPORT"})
    report["summary"] = {
        "total_findings": len(findings),
        "new_violations": sum(1 for f in findings if f["classification"] == "NEW_VIOLATION"),
        "existing_exceptions": sum(1 for f in findings if f["classification"] == "EXISTING_EXCEPTION"),
        "expired_exceptions": sum(1 for f in findings if f["classification"] == "EXPIRED_EXCEPTION"),
        "compliant": sum(1 for f in findings if f["classification"] == "COMPLIANT"),
        "cross_module": sum(1 for f in findings if f["classification"] == "CROSS_MODULE"),
        "import_cycles": len(import_cycles),
        "injection_cycles": len(injection_cycles),
        "files_scanned": len(parsed),
        "files_mapped": len(mapped),
        "modules_scanned": len({owner[str(p)] for p in files if str(p) in owner}),
        "unresolved_injections": unresolved,
    }
    # WP-03: actual scanned paths (source_root-relative) for the coverage contract.
    report["scanned_paths"] = sorted({_rel(p, cfg.scan_root) for p in files})
    report["scanned_count"] = len(report["scanned_paths"])
    return report


def write_artifact(report: Dict[str, Any], project_root: Path) -> Optional[str]:
    """Persist phase2.1-scan.json (COMPLETED scans only). Returns error or None."""
    from core.engine.artifact import finalize_artifact, ArtifactWriteError
    try:
        finalize_artifact(project_root, ARTIFACT_RELPATH, report, checker_id="arch",
                          scanned_files=report.get("summary", {}).get("files_scanned"))
    except ArtifactWriteError as exc:
        return str(exc)
    return None


# ---- CLI / output (gate-check marker contract preserved) ----

def print_report(report: Dict[str, Any]) -> None:
    status = report["execution_status"]
    print("=" * 60)
    print("AEGIS v1.1 P2-A — Project-aware Architecture Checker")
    print("=" * 60)
    print(f"Execution: {status}")
    if status != STATUS_COMPLETED:
        for r in report["reasons"]:
            print(f"{status}: {r['code']} — {r['detail']}")
        return
    print(f"Project: {report['project_id']}  root: {report['project_root']}")
    print(f"Config: {report['config_file']}  mode: {report.get('mode')}")
    s = report["summary"]
    print(f"Modules scanned: {s['modules_scanned']}  files: {s['files_scanned']} "
          f"(mapped: {s['files_mapped']})")
    maven = report.get("maven", {})
    if maven.get("present"):
        aggs = sum(1 for n in maven["nodes"].values() if n["is_aggregator"])
        print(f"Maven: {len(maven['nodes'])} pom nodes, {aggs} aggregators (never business modules)")
    for sf in report["structure_findings"]:
        print(f"[{sf['severity']}] {sf['code']}: {sf['detail']}")
    print("--- ARCH-002: dependency adjudication ---")
    # Count labels stay lowercase on purpose: gate-check substring-matches
    # stdout for NEW_VIOLATION/WRITE, so the summary must never emit those
    # tokens — even at zero — or a compliant project would be escalated.
    print(f"  findings: {s['total_findings']} (new={s['new_violations']}, "
          f"exceptions={s['existing_exceptions']}, expired={s['expired_exceptions']}, "
          f"compliant={s['compliant']}, cross_module={s['cross_module']})")
    for f in report["findings"]:
        if f["classification"] == "NEW_VIOLATION":
            # gate-check markers: NEW_VIOLATION + WRITE -> BLOCK, else REVIEW
            print(f"NEW_VIOLATION: {f['source_module']} -> {f['target_module']}.{f['target_type']} "
                  f"operation={f['operation']} rule={f['rule']} reason={f['reason']}")
            print(f"  evidence: {f['file']}:{f['line']} form={f['dependency_type']}")
    # Expired suppressions are live violations again: emit the gate marker so
    # gate-check (frozen contract: stdout NEW_VIOLATION/WRITE) never passes them
    # silently. JSON classification stays EXPIRED_EXCEPTION for observability.
    for f in report["findings"]:
        if f["classification"] == "EXPIRED_EXCEPTION":
            print(f"NEW_VIOLATION: {f['source_module']} -> {f['target_module']}.{f['target_type']} "
                  f"operation={f['operation']} rule={f['rule']} reason=EXPIRED_EXCEPTION")
            print(f"  evidence: {f['file']}:{f['line']} form={f['dependency_type']}")
    print("--- ARCH-001: cycles ---")
    print(f"  import cycles: {s['import_cycles']}  injection (Spring bean) cycles: {s['injection_cycles']}")
    for cyc in report["cycles"]["injection"]:
        print(f"  INJECTION_CYCLE: {' -> '.join(cyc)}")
    for cyc in report["cycles"]["import"]:
        print(f"  IMPORT_CYCLE: {' -> '.join(cyc)}")
    xml_findings = [f for f in report["findings"] if f["rule"] == "ARCH-003"]
    print(f"--- ARCH-003: table ownership ({len(xml_findings)} findings) ---")
    for f in xml_findings:
        print(f"  {f['classification']}: {f['detail']}")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="AEGIS v1.1 P2-A project-aware architecture checker")
    parser.add_argument("--config", type=Path, default=None,
                        help="path to aegis-project.yaml (default: ./.aegis/aegis-project.yaml; "
                             "project root is always anchored to the config file, never cwd)")
    parser.add_argument("--json", action="store_true",
                        help="print the full JSON report instead of the human summary")
    args = parser.parse_args(argv)

    report = run_check(args.config)
    status = report["execution_status"]
    if status == STATUS_COMPLETED:
        err = write_artifact(report, Path(report["project_root"]))
        if err is not None:
            report["execution_status"] = STATUS_BLOCKED
            report["reasons"] = [{"code": "ARTIFACT_WRITE_FAILED", "detail": err}]
            status = STATUS_BLOCKED
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print_report(report)
        if status == STATUS_COMPLETED:
            print(f"JSON written to: {Path(report['project_root']) / ARTIFACT_RELPATH}")
    if status == STATUS_COMPLETED:
        return EXIT_COMPLETED
    if status == STATUS_BLOCKED:
        return EXIT_BLOCKED
    return EXIT_UNKNOWN


if __name__ == "__main__":
    sys.exit(main())
