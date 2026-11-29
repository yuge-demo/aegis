"""Generic dependency-advisory matching for WP-F (no framework targeting).

The advisory database is DATA: YAML files with entries
``{advisory_id, package, ecosystem, affected_versions, severity, ...}``.
Matching is purely ``(ecosystem, package, version-range)`` against the
project's *declared* dependencies, collected generically from:

- ``package.json`` (dependencies / devDependencies)      -> ecosystem ``npm``
- ``requirements*.txt``                                 -> ecosystem ``pypi``
- ``pom.xml`` (project-level <dependencies>)            -> ecosystem ``maven``
- ``go.mod`` (require directives)                       -> ecosystem ``go``
- ``modules[].allowed_dependencies`` in aegis-project.yaml -> ecosystem ``module``

A project Finding is formed ONLY when an advisory actually matches a declared
dependency. If the advisory constrains versions but the declared version cannot
be determined, the result is UNKNOWN (fail-closed: never a silent PASS, never a
fabricated match). critical/high matches are blocking; medium/low are findings
that do not block by themselves.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import yaml

SEVERITIES = ("critical", "high", "medium", "low")
BLOCKING_SEVERITIES = frozenset({"critical", "high"})
ANY_ECOSYSTEM = ("any", "*")


class AdvisoryError(ValueError):
    """Malformed advisory database (caller maps this to BLOCKED)."""


# --- advisory loading ---------------------------------------------------------


def _validate_entry(entry, where: str, seen_ids: set) -> Dict:
    if not isinstance(entry, dict):
        raise AdvisoryError(f"{where}: advisory entry must be a mapping")
    for field in ("advisory_id", "package"):
        v = entry.get(field)
        if not isinstance(v, str) or not v.strip():
            raise AdvisoryError(f"{where}: advisory missing non-empty '{field}'")
    aid = entry["advisory_id"].strip()
    if aid in seen_ids:
        raise AdvisoryError(f"{where}: duplicate advisory_id '{aid}'")
    seen_ids.add(aid)
    severity = entry.get("severity")
    if severity not in SEVERITIES:
        raise AdvisoryError(
            f"{where}: advisory '{aid}' severity must be one of {SEVERITIES}, got {severity!r}"
        )
    ecosystem = entry.get("ecosystem", "any")
    if not isinstance(ecosystem, str) or not ecosystem.strip():
        raise AdvisoryError(f"{where}: advisory '{aid}' ecosystem must be a non-empty string")
    affected = entry.get("affected_versions", "*")
    if isinstance(affected, str):
        affected = [affected]
    if not isinstance(affected, list) or not affected or not all(
        isinstance(a, str) and a.strip() for a in affected
    ):
        raise AdvisoryError(
            f"{where}: advisory '{aid}' affected_versions must be a range string or list of them"
        )
    for opt in ("title", "description", "fixed_version"):
        if opt in entry and not isinstance(entry[opt], str):
            raise AdvisoryError(f"{where}: advisory '{aid}' '{opt}' must be a string")
    refs = entry.get("references", [])
    if not isinstance(refs, list) or not all(isinstance(r, str) for r in refs):
        raise AdvisoryError(f"{where}: advisory '{aid}' references must be a list of strings")
    return {
        "advisory_id": aid,
        "package": entry["package"].strip(),
        "ecosystem": ecosystem.strip().lower(),
        "affected_versions": [a.strip() for a in affected],
        "severity": severity,
        "title": entry.get("title", ""),
        "description": entry.get("description", ""),
        "fixed_version": entry.get("fixed_version", ""),
        "references": list(refs),
    }


def load_advisories(sources: List[Path]) -> List[Dict]:
    """Load advisory entries from YAML files/directories. Raises AdvisoryError."""
    entries: List[Dict] = []
    seen_ids: set = set()
    for src in sources:
        p = Path(src)
        if p.is_dir():
            files = sorted(
                [f for f in p.iterdir() if f.suffix.lower() in (".yaml", ".yml") and f.is_file()]
            )
            if not files:
                raise AdvisoryError(f"advisory directory contains no YAML files: {p}")
        elif p.is_file():
            files = [p]
        else:
            raise AdvisoryError(f"advisory source not found: {p}")
        for f in files:
            from core.loader import load_yaml_file, RegistryParseError
            try:
                doc = load_yaml_file(f)
            except RegistryParseError as exc:
                raise AdvisoryError(f"advisory file {exc.code}: {f}: {exc.message}")
            if isinstance(doc, dict):
                raw = doc.get("advisories")
            elif isinstance(doc, list):
                raw = doc
            else:
                raw = None
            if not isinstance(raw, list):
                raise AdvisoryError(
                    f"{f}: expected a top-level 'advisories' list (or a bare list)"
                )
            for entry in raw:
                entries.append(_validate_entry(entry, str(f), seen_ids))
    return entries


# --- version handling ---------------------------------------------------------


def parse_version(spec) -> Optional[Tuple[int, ...]]:
    """Leading numeric components of a version spec, or None if undeterminable.

    Tolerates range prefixes (``^``, ``~``, ``=``, ``v``). Non-numeric specs
    (``latest``, ``1.x``, ``workspace:*``) yield None -> fail-closed UNKNOWN
    when an advisory constrains versions.
    """
    if spec is None:
        return None
    s = str(spec).strip().lstrip("^~=v ")
    m = re.match(r"(\d+(?:\.\d+)*)", s)
    if not m:
        return None
    return tuple(int(x) for x in m.group(1).split("."))


def _cmp(a: Tuple[int, ...], b: Tuple[int, ...]) -> int:
    n = max(len(a), len(b))
    a = a + (0,) * (n - len(a))
    b = b + (0,) * (n - len(b))
    return (a > b) - (a < b)


def version_in_range(ver: Tuple[int, ...], spec: str) -> bool:
    """Evaluate one comma-separated conjunction of ``OP version`` clauses."""
    spec = spec.strip()
    if spec in ("*", "any", ""):
        return True
    for clause in spec.split(","):
        clause = clause.strip()
        if clause in ("*", "any", ""):
            continue
        m = re.match(r"(<=|>=|==|!=|<|>|=)\s*(.+)$", clause)
        if not m:
            # bare version means equality
            target = parse_version(clause)
            if target is None:
                raise AdvisoryError(f"unparseable version range clause: {clause!r}")
            if _cmp(ver, target) != 0:
                return False
            continue
        op, rhs = m.group(1), m.group(2).strip()
        target = parse_version(rhs)
        if target is None:
            raise AdvisoryError(f"unparseable version range clause: {clause!r}")
        c = _cmp(ver, target)
        ok = {
            "<": c < 0, "<=": c <= 0, ">": c > 0, ">=": c >= 0,
            "=": c == 0, "==": c == 0, "!=": c != 0,
        }[op]
        if not ok:
            return False
    return True


# --- declared-dependency collection -------------------------------------------


def _dep(name, ecosystem, version, spec, source_file, line=1) -> Dict:
    return {
        "name": name,
        "ecosystem": ecosystem,
        "version": version,
        "version_spec": spec,
        "source_file": source_file,
        "line": line,
    }


def _parse_package_json(sf) -> List[Dict]:
    doc = json.loads(sf.text)
    if not isinstance(doc, dict):
        raise ValueError("package.json is not a JSON object")
    deps = []
    for section in ("dependencies", "devDependencies"):
        block = doc.get(section) or {}
        if not isinstance(block, dict):
            raise ValueError(f"package.json '{section}' is not an object")
        for name, spec in sorted(block.items()):
            spec = str(spec)
            if spec.startswith(("file:", "link:", "workspace:", "portal:")):
                continue  # local workspace dependency, not a registry package
            deps.append(_dep(name, "npm", parse_version(spec), spec, sf.rel))
    return deps


def _parse_requirements(sf) -> List[Dict]:
    deps = []
    for i, raw in enumerate(sf.text.splitlines(), start=1):
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith(("-", "--")):
            continue
        line = line.split(";", 1)[0].strip()  # drop environment markers
        m = re.match(r"([A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]*\])?\s*(.*)$", line)
        if not m:
            continue
        name = re.sub(r"[-_.]+", "-", m.group(1)).lower()
        spec = m.group(3).strip()
        pin = re.search(r"==\s*([^\s,]+)", spec)
        version = parse_version(pin.group(1)) if pin else None
        deps.append(_dep(name, "pypi", version, spec or None, sf.rel, i))
    return deps


def _parse_pom(sf) -> List[Dict]:
    root = ET.fromstring(sf.text)

    def tag(el):
        return el.tag.split("}")[-1]

    deps = []
    for child in root:
        if tag(child) != "dependencies":
            continue
        for dep in child:
            if tag(dep) != "dependency":
                continue
            fields = {tag(c): (c.text or "").strip() for c in dep}
            g, a = fields.get("groupId", ""), fields.get("artifactId", "")
            if not g or not a:
                continue
            v = fields.get("version", "")
            version = None if (not v or v.startswith("${")) else parse_version(v)
            needle = f"<artifactId>{a}</artifactId>"
            idx = sf.text.find(needle)
            line = sf.text.count("\n", 0, idx) + 1 if idx >= 0 else 1
            deps.append(_dep(f"{g}:{a}", "maven", version, v or None, sf.rel, line))
    return deps


def _parse_go_mod(sf) -> List[Dict]:
    deps = []
    for m in re.finditer(r"require\s+(?:\(([^)]*)\)|([^\s(]+)\s+([^\s]+))", sf.text):
        if m.group(1) is not None:
            for line in m.group(1).splitlines():
                line = line.split("//", 1)[0].strip()
                parts = line.split()
                if len(parts) >= 2:
                    deps.append(_dep(parts[0], "go", parse_version(parts[1]), parts[1], sf.rel))
        else:
            deps.append(_dep(m.group(2), "go", parse_version(m.group(3)), m.group(3), sf.rel))
    return deps


def collect_dependencies(project_root: Path, cfg, manifests) -> Tuple[List[Dict], List[str]]:
    """Collect declared dependencies. Returns (deps, parse_errors).

    parse_errors are fail-closed UNKNOWN material: an unreadable manifest means
    the declared dependency set cannot be fully determined.
    """
    deps: List[Dict] = []
    errors: List[str] = []
    parsers = {
        "package.json": _parse_package_json,
        "pom.xml": _parse_pom,
        "go.mod": _parse_go_mod,
    }
    for sf in manifests:
        name = sf.path.name
        parser = parsers.get(name)
        if parser is None and name.startswith("requirements") and name.endswith(".txt"):
            parser = _parse_requirements
        if parser is None:
            continue  # recognised manifest family without a parser yet (see ADR-0009)
        try:
            deps.extend(parser(sf))
        except (ValueError, ET.ParseError, json.JSONDecodeError) as exc:
            errors.append(f"dependency manifest unreadable: {sf.rel}: {exc}")
    # Config-declared internal module dependencies (generic names, no versions).
    cfg_rel = Path(cfg.config_file).name if getattr(cfg, "config_file", None) else "aegis-project.yaml"
    for mod in cfg.modules:
        for dep_id in mod.allowed_dependencies:
            deps.append(_dep(dep_id, "module", None, None, cfg_rel))
    return deps, errors


# --- matching ------------------------------------------------------------------


def match_advisories(advisories: List[Dict], deps: List[Dict]) -> List[Dict]:
    """Form findings ONLY for actual matches; UNKNOWN when undeterminable."""
    findings = []
    for adv in advisories:
        for dep in deps:
            if dep["name"].casefold() != adv["package"].casefold():
                continue
            if adv["ecosystem"] not in ANY_ECOSYSTEM and adv["ecosystem"] != dep["ecosystem"].casefold():
                continue
            specs = adv["affected_versions"]
            unconstrained = all(s.strip() in ("*", "any", "") for s in specs)
            verdict = None
            if unconstrained:
                verdict = "match"
            else:
                raw_ver = dep["version"]
                # collectors already parse to tuples; only re-parse raw specs
                ver = raw_ver if isinstance(raw_ver, tuple) else parse_version(raw_ver)
                if ver is None:
                    verdict = "unknown"
                elif any(version_in_range(ver, s) for s in specs):
                    verdict = "match"
            if verdict is None:
                continue
            declared = dep["version_spec"] or dep["version"] or "version not declared"
            if verdict == "match":
                classification = "ADVISORY_MATCH"
                evidence = (
                    f"advisory {adv['advisory_id']} ({adv['severity']}): "
                    f"{adv['title'] or adv['package']} — declared {dep['ecosystem']}:"
                    f"{dep['name']} {declared} is within affected range "
                    f"{', '.join(specs)}"
                    + (f"; fixed in {adv['fixed_version']}" if adv["fixed_version"] else "")
                )
                blocking = adv["severity"] in BLOCKING_SEVERITIES
            else:
                classification = "UNKNOWN"
                evidence = (
                    f"advisory {adv['advisory_id']} targets {dep['ecosystem']}:{dep['name']} "
                    f"(affected {', '.join(specs)}) but the declared version "
                    f"({declared}) could not be determined; match can be neither "
                    "confirmed nor ruled out (fail-closed UNKNOWN)"
                )
                blocking = False
            findings.append(
                {
                    "rule_id": adv["advisory_id"],
                    "category": "advisory",
                    "classification": classification,
                    "severity": adv["severity"] if verdict == "match" else "medium",
                    "blocking": blocking,
                    "file": dep["source_file"],
                    "line": dep["line"],
                    "evidence": evidence,
                    "advisory_id": adv["advisory_id"],
                    "package": dep["name"],
                    "ecosystem": dep["ecosystem"],
                    "declared_version": dep["version_spec"] or dep["version"],
                    "affected_versions": list(specs),
                    "fixed_version": adv["fixed_version"],
                    "references": list(adv["references"]),
                }
            )
    return sorted(findings, key=lambda f: (f["file"], f["line"], f["rule_id"]))