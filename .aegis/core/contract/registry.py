"""Contract registry loading + structural validation (WP-C, UER-08).

The registry is OPT-IN project data, normally at
``<project_root>/.aegis/governance/registries/contract.yaml``. It declares the
contracts a project exposes/consumes:

    version: 1
    contracts:
      - id: asset-query-api          # unique within the registry
        kind: rest_api               # rest_api|rpc|dto|message_event|
                                     # db_schema|file_format|third_party
        version: "2.0.0"             # contract version (non-empty string)
        producer: asset-service      # module id from aegis-project.yaml
        consumers: [inventory-service, web-frontend]
        spec:                        # file path (project-root-relative) OR
          file: docs/api/asset.yaml  # inline OpenAPI/JSON-Schema/db_schema
        previous_spec:               # optional; enables breaking-change diff
          file: docs/api/asset.v1.yaml
        previous_version: "1.3.0"    # optional; semver bump verification
        compatibility:               # optional metadata
          strategy: semver           # semver|date|custom
          deprecated: false
          sunset: "2027-01-01"
        links:                       # optional traceability
          tests: [src/test/java/.../AssetApiContractTest.java]
          findings: [F-2026-001]
          adrs: [ADR-0006]

Structural problems are RegistryIssues; a registry with ANY issue is BLOCKED
(fail-closed: an untrustworthy registry is never partially evaluated).
Semantic problems discovered during evaluation (undeclared producer, breaking
changes, ...) are findings produced by the checker, not registry issues.

Parsing hardening reuses the FROZEN core.loader pre-passes (duplicate explicit
keys F-26, recursive aliases P1.1.1) — EQ-05 single authority, no parallel
YAML-safety implementation.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, List, Optional, Tuple

try:
    import yaml
except ImportError:  # pragma: no cover - environment BLOCKED path
    yaml = None

KINDS = (
    "rest_api", "rpc", "dto", "message_event",
    "db_schema", "file_format", "third_party",
)
COMPAT_STRATEGIES = ("semver", "date", "custom")

_ENTRY_FIELDS = {
    "id", "kind", "version", "producer", "consumers", "spec",
    "previous_spec", "previous_version", "compatibility", "links",
}
_COMPAT_FIELDS = {"strategy", "deprecated", "sunset"}
_LINK_FIELDS = {"tests", "findings", "adrs"}
_TOP_FIELDS = {"version", "contracts"}

_SEMVER_RE = re.compile(
    r"^(\d+)\.(\d+)\.(\d+)(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$")


def parse_semver(text: Any) -> Optional[Tuple[int, int, int]]:
    """(major, minor, patch) for a semver string, else None. Never raises."""
    if not isinstance(text, str):
        return None
    m = _SEMVER_RE.match(text.strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2)), int(m.group(3))


@dataclass(frozen=True)
class SpecRef:
    """A spec reference: exactly one of file (project-root-relative path) or
    inline (the spec document itself)."""
    file: Optional[str] = None
    inline: Optional[dict] = None


@dataclass(frozen=True)
class ContractEntry:
    id: str
    kind: str
    version: str
    producer: str
    consumers: Tuple[str, ...]
    spec: SpecRef
    previous_spec: Optional[SpecRef] = None
    previous_version: Optional[str] = None
    compatibility: dict = field(default_factory=dict)
    links: dict = field(default_factory=dict)
    index: int = 0


@dataclass(frozen=True)
class RegistryIssue:
    code: str
    message: str
    location: str


@dataclass
class RegistryResult:
    entries: List[ContractEntry] = field(default_factory=list)
    issues: List[RegistryIssue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.issues


def _within_root(project_root: Path, rel: str) -> bool:
    """Lexical containment: project-relative, normalized, no escape."""
    if not rel or os.path.isabs(rel):
        return False
    root = os.path.normpath(str(project_root))
    joined = os.path.normpath(os.path.join(root, rel))
    return joined == root or joined.startswith(root + os.sep)


def _spec_ref(value: Any, where: str, project_root: Path,
              issues: List[RegistryIssue]) -> Optional[SpecRef]:
    if isinstance(value, str):
        if not value.strip():
            issues.append(RegistryIssue(
                "SPEC_REF_EMPTY", f"{where}: empty spec file path", where))
            return None
        if not _within_root(project_root, value):
            issues.append(RegistryIssue(
                "SPEC_PATH_ESCAPE",
                f"{where}: spec path must be project-root-relative and stay "
                f"inside the project: {value!r}", where))
            return None
        return SpecRef(file=value)
    if isinstance(value, dict):
        has_file, has_inline = "file" in value, "inline" in value
        if has_file == has_inline:  # both or neither
            issues.append(RegistryIssue(
                "SPEC_REF_SHAPE",
                f"{where}: spec mapping needs exactly one of 'file' or "
                f"'inline'", where))
            return None
        if has_file:
            return _spec_ref(value["file"], where + ".file",
                             project_root, issues)
        inline = value["inline"]
        if not isinstance(inline, dict) or not inline:
            issues.append(RegistryIssue(
                "SPEC_INLINE_SHAPE",
                f"{where}.inline: inline spec must be a non-empty mapping",
                where))
            return None
        return SpecRef(inline=inline)
    issues.append(RegistryIssue(
        "SPEC_REF_SHAPE",
        f"{where}: spec must be a file path string or a "
        f"{{file|inline}} mapping", where))
    return None


def _str_list(value: Any, where: str,
              issues: List[RegistryIssue]) -> Optional[Tuple[str, ...]]:
    if not isinstance(value, list) or any(
            not isinstance(x, str) or not x.strip() for x in value):
        issues.append(RegistryIssue(
            "FIELD_SHAPE",
            f"{where}: must be a list of non-empty strings", where))
        return None
    return tuple(value)


def load_registry(registry_path: Path, project_root: Path) -> RegistryResult:
    """Read + structurally validate a contract registry.

    Never raises for bad input: every problem becomes a RegistryIssue and the
    caller treats a non-ok result as BLOCKED (fail-closed).
    """
    res = RegistryResult()
    issues = res.issues
    where = str(registry_path)

    if yaml is None:
        issues.append(RegistryIssue(
            "ENVIRONMENT", "PyYAML is not installed; cannot parse registry",
            where))
        return res
    try:
        text = registry_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        issues.append(RegistryIssue(
            "REGISTRY_READ_ERROR", f"cannot read registry: {exc}", where))
        return res

    # Reuse the frozen loader's construction-stage safety pre-passes (EQ-05).
    # They RAISE yaml.YAMLError subclasses on violation (F-26 duplicate keys,
    # P1.1.1 recursive aliases); convert to registry issues, fail-closed.
    from core import loader as _loader
    try:
        _loader._check_recursive_aliases(text)
        _loader._check_duplicate_keys(text)
    except yaml.YAMLError as exc:
        code = ("RECURSIVE_YAML_ALIAS"
                if type(exc).__name__ == "_RecursiveAliasError"
                else "DUPLICATE_YAML_KEY"
                if type(exc).__name__ == "_DuplicateKeyError"
                else "YAML_PARSE_ERROR")
        issues.append(RegistryIssue(code, f"registry YAML: {exc}", where))
        return res

    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        issues.append(RegistryIssue(
            "YAML_PARSE_ERROR", f"registry YAML parse error: {exc}", where))
        return res

    if not isinstance(doc, dict):
        issues.append(RegistryIssue(
            "REGISTRY_SHAPE", "registry top level must be a mapping", where))
        return res
    for key in doc:
        if key not in _TOP_FIELDS:
            issues.append(RegistryIssue(
                "UNKNOWN_FIELD", f"unknown registry field: {key!r}", where))
    if "version" in doc and doc["version"] != 1:
        issues.append(RegistryIssue(
            "REGISTRY_VERSION",
            f"unsupported registry version: {doc['version']!r} (expected 1)",
            where))
    if "contracts" not in doc:
        issues.append(RegistryIssue(
            "REGISTRY_SHAPE", "registry is missing 'contracts'", where))
        return res
    contracts = doc["contracts"]
    if not isinstance(contracts, list):
        issues.append(RegistryIssue(
            "REGISTRY_SHAPE", "'contracts' must be a list", where))
        return res

    seen_ids = set()
    for i, raw in enumerate(contracts):
        loc = f"{where}#contracts[{i}]"
        if not isinstance(raw, dict):
            issues.append(RegistryIssue(
                "ENTRY_SHAPE", f"{loc}: contract entry must be a mapping",
                loc))
            continue
        for key in raw:
            if key not in _ENTRY_FIELDS:
                issues.append(RegistryIssue(
                    "UNKNOWN_FIELD", f"{loc}: unknown contract field {key!r}",
                    loc))

        cid = raw.get("id")
        if not isinstance(cid, str) or not cid.strip():
            issues.append(RegistryIssue(
                "FIELD_MISSING", f"{loc}: 'id' must be a non-empty string",
                loc))
            cid = None
        elif cid in seen_ids:
            issues.append(RegistryIssue(
                "DUPLICATE_CONTRACT_ID",
                f"{loc}: duplicate contract id {cid!r}", loc))
        else:
            seen_ids.add(cid)

        kind = raw.get("kind")
        if kind not in KINDS:
            issues.append(RegistryIssue(
                "FIELD_INVALID",
                f"{loc}: 'kind' must be one of {', '.join(KINDS)} "
                f"(got {kind!r})", loc))
            kind = None
        version = raw.get("version")
        if not isinstance(version, str) or not version.strip():
            issues.append(RegistryIssue(
                "FIELD_MISSING",
                f"{loc}: 'version' must be a non-empty string", loc))
            version = None
        producer = raw.get("producer")
        if not isinstance(producer, str) or not producer.strip():
            issues.append(RegistryIssue(
                "FIELD_MISSING",
                f"{loc}: 'producer' must be a non-empty string", loc))
            producer = None
        consumers = None
        if "consumers" not in raw:
            issues.append(RegistryIssue(
                "FIELD_MISSING",
                f"{loc}: 'consumers' list is required (may be empty)", loc))
        else:
            consumers = _str_list(raw["consumers"], loc + ".consumers",
                                  issues)
        spec = None
        if "spec" not in raw:
            issues.append(RegistryIssue(
                "FIELD_MISSING", f"{loc}: 'spec' reference is required", loc))
        else:
            spec = _spec_ref(raw["spec"], loc + ".spec", project_root, issues)

        previous_spec = None
        if "previous_spec" in raw:
            previous_spec = _spec_ref(raw["previous_spec"],
                                      loc + ".previous_spec", project_root,
                                      issues)
        previous_version = raw.get("previous_version")
        if previous_version is not None and (
                not isinstance(previous_version, str)
                or not previous_version.strip()):
            issues.append(RegistryIssue(
                "FIELD_INVALID",
                f"{loc}: 'previous_version' must be a non-empty string", loc))
            previous_version = None

        compat: dict = {}
        if "compatibility" in raw:
            c = raw["compatibility"]
            if not isinstance(c, dict):
                issues.append(RegistryIssue(
                    "FIELD_SHAPE",
                    f"{loc}.compatibility: must be a mapping", loc))
            else:
                for key in c:
                    if key not in _COMPAT_FIELDS:
                        issues.append(RegistryIssue(
                            "UNKNOWN_FIELD",
                            f"{loc}.compatibility: unknown field {key!r}",
                            loc))
                strategy = c.get("strategy")
                if strategy is not None and strategy not in COMPAT_STRATEGIES:
                    issues.append(RegistryIssue(
                        "FIELD_INVALID",
                        f"{loc}.compatibility.strategy: must be one of "
                        f"{', '.join(COMPAT_STRATEGIES)} (got {strategy!r})",
                        loc))
                if "deprecated" in c and not isinstance(c["deprecated"], bool):
                    issues.append(RegistryIssue(
                        "FIELD_SHAPE",
                        f"{loc}.compatibility.deprecated: must be a boolean",
                        loc))
                if "sunset" in c and (
                        not isinstance(c["sunset"], str)
                        or not c["sunset"].strip()):
                    issues.append(RegistryIssue(
                        "FIELD_SHAPE",
                        f"{loc}.compatibility.sunset: must be a non-empty "
                        f"string (date)", loc))
                compat = {k: v for k, v in c.items() if k in _COMPAT_FIELDS}

        links: dict = {}
        if "links" in raw:
            ln = raw["links"]
            if not isinstance(ln, dict):
                issues.append(RegistryIssue(
                    "FIELD_SHAPE", f"{loc}.links: must be a mapping", loc))
            else:
                for key in ln:
                    if key not in _LINK_FIELDS:
                        issues.append(RegistryIssue(
                            "UNKNOWN_FIELD",
                            f"{loc}.links: unknown field {key!r}", loc))
                for key in _LINK_FIELDS:
                    if key not in ln:
                        continue
                    values = _str_list(ln[key], f"{loc}.links.{key}", issues)
                    if values is None:
                        continue
                    if key == "tests":
                        for p in values:
                            if not _within_root(project_root, p):
                                issues.append(RegistryIssue(
                                    "SPEC_PATH_ESCAPE",
                                    f"{loc}.links.tests: path must stay "
                                    f"inside the project: {p!r}", loc))
                    links[key] = values

        if not (cid and kind and version and producer
                and consumers is not None and spec is not None):
            continue  # issues already recorded; entry not evaluable
        res.entries.append(ContractEntry(
            id=cid, kind=kind, version=version, producer=producer,
            consumers=consumers, spec=spec, previous_spec=previous_spec,
            previous_version=previous_version, compatibility=compat,
            links=links, index=i))
    return res
