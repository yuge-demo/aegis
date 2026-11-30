"""Loader for <project>/.aegis/aegis-project.yaml.

Contract (AEGIS-V11-P1-I01 §3/§4):
- YAML is parsed only with an AEGIS SafeLoader subclass. No config content is ever executed
  (no eval/exec/subprocess/os.system anywhere in this package).
- Project root is resolved from the CONFIG FILE'S DIRECTORY, never os.getcwd().
- All paths are lexically normalized and containment-checked (no escape).
- Loading never runs build commands; commands are data (argv vectors).
- Every problem is reported as a categorized ConfigIssue; nothing is silently
  ignored and no unexecuted check is reported as PASS.

Public API:
    load_config(path, *, check_environment=False) -> ConfigResult
    load_config_or_raise(path, ...) -> ProjectConfig   (raises ConfigValidationError)

Integrity hardening (AEGIS-V11-P1.1):
- F-26: yaml.safe_load silently lets a later duplicate mapping key win. A
  SafeLoader subclass (_AegisSafeLoader) adds duplicate-key rejection in
  construct_mapping and runs as a construction PRE-PASS; the canonical parse
  below stays yaml.safe_load and SafeLoader's safe constructors are never
  relaxed. Duplicate-key semantics:
    * duplicate EXPLICIT keys in any mapping at any depth -> rejected with
      the key and both 1-based line numbers;
    * '<<' merge keys keep standard YAML semantics: merged keys are defaults,
      explicit keys legally override them (not a duplicate); with several
      merge sources the earlier source wins; each merge source mapping —
      anchored OR inline anonymous — is itself checked for duplicate explicit
      keys, recursively (including sources inside a merge sequence);
    * aliases (&anchor / *ref) are legal; two keys resolving to the same
      value (even via an alias) are duplicates and rejected.
- F-27: the file is read as utf-8-sig (a leading UTF-8 BOM is tolerated and
  stripped). UnicodeDecodeError is captured as a STRUCTURE issue with code
  CONFIG_ENCODING_ERROR and a controlled message (no raw exception leaks).

Recursive alias protection (AEGIS-V11-P1.1.1):
- Cyclic &anchor/*alias structures (self merge sources, self-referencing
  mappings/sequences, nested cycles) are rejected BEFORE construction with
  code RECURSIVE_YAML_ALIAS (STRUCTURE). Detection walks the COMPOSED node
  graph (yaml.compose, no Python objects built) tracking ancestor identity:
  an alias composes to the same node object as its anchor, so a node that is
  its own ancestor is a cycle, while a shared alias on sibling branches is
  legal and stays valid. No RecursionError can escape load_config().
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, List, Optional, Set, Tuple

from .errors import Category, Code, ConfigIssue, ConfigValidationError
from .models import Command, Governance, Module, ProjectConfig
from . import validator

try:
    import yaml  # PyYAML — the only third-party dependency (pre-existing in env)
except ImportError:  # pragma: no cover - exercised via monkeypatch in tests
    yaml = None

_PROFILES_DIR = Path(__file__).resolve().parent.parent / "governance" / "profiles"


if yaml is not None:
    # Captured while 'yaml' is narrowed to non-None: Pyright does not carry
    # the Optional narrowing into method bodies of the class below.
    _MappingNode = yaml.MappingNode
    _SequenceNode = yaml.SequenceNode

    class _DuplicateKeyError(yaml.YAMLError):
        """A mapping declared the same explicit key twice (F-26)."""

        def __init__(self, key: Any, first_line: int, duplicate_line: int):
            self.key = key
            self.first_line = first_line
            self.duplicate_line = duplicate_line
            super().__init__(
                f"duplicate mapping key {key!r} "
                f"(first defined at line {first_line}, repeated at line {duplicate_line})"
            )

    class _RecursiveAliasError(yaml.YAMLError):
        """A YAML alias refers back to one of its own ancestors (P1.1.1)."""

        def __init__(self, line: int):
            self.line = line
            super().__init__(
                f"recursive YAML alias: the node at line {line} refers back to "
                f"an ancestor mapping/sequence (cyclic &anchor/*alias or << "
                f"merge); recursive structures are not supported"
            )

    class _AegisSafeLoader(yaml.SafeLoader):
        """SafeLoader + duplicate-key rejection (F-26).

        Only construct_mapping is overridden; every other constructor is
        inherited unchanged from SafeLoader, so !!python/... tags remain
        rejected exactly as with yaml.safe_load. No unsafe constructor is
        ever added.
        """

        def flatten_mapping(self, node):
            """Flatten YAML merge keys with spec-compliant first-source-wins.

            PyYAML 6.0.4 changed merge deduplication and sequence ordering,
            causing multi-character keys to become last-source-wins. Deduplicate
            by pair identity (not scalar value identity), process sequence sources
            in reverse, and retain the last occurrence of each pair. This also
            bounds repeated-alias expansion while preserving explicit-key priority.
            """
            merge = {}
            index = 0
            while index < len(node.value):
                key_node, value_node = node.value[index]
                if key_node.tag == "tag:yaml.org,2002:merge":
                    del node.value[index]
                    if isinstance(value_node, _MappingNode):
                        self.flatten_mapping(value_node)
                        for pair in value_node.value:
                            merge.pop(id(pair), None)
                            merge[id(pair)] = pair
                    elif isinstance(value_node, _SequenceNode):
                        for subnode in reversed(value_node.value):
                            if not isinstance(subnode, _MappingNode):
                                raise yaml.constructor.ConstructorError(
                                    "while constructing a mapping", node.start_mark,
                                    "expected a mapping for merging, but found %s" % subnode.id,
                                    subnode.start_mark)
                            self.flatten_mapping(subnode)
                            for pair in subnode.value:
                                merge.pop(id(pair), None)
                                merge[id(pair)] = pair
                    else:
                        raise yaml.constructor.ConstructorError(
                            "while constructing a mapping", node.start_mark,
                            "expected a mapping or list of mappings for merging, but found %s"
                            % value_node.id, value_node.start_mark)
                elif key_node.tag == "tag:yaml.org,2002:value":
                    key_node.tag = "tag:yaml.org,2002:str"
                    index += 1
                else:
                    index += 1
            if merge:
                node.value = list(merge.values()) + node.value

        def construct_mapping(self, node, deep=False):
            self._reject_duplicate_keys(node, deep)
            return super().construct_mapping(node, deep=deep)

        def _reject_duplicate_keys(self, node, deep):
            # Check EXPLICIT keys before merge expansion. '<<' entries are
            # skipped in the parent: merged defaults may legally be overridden
            # by explicit keys (standard YAML merge semantics). Each merge
            # source's OWN explicit keys are walked recursively here —
            # flatten_mapping splices inline (anonymous) sources into the
            # parent without ever constructing them as standalone mappings,
            # so a source-internal duplicate would otherwise slip through.
            seen = {}
            for key_node, value_node in node.value:
                if key_node.tag == "tag:yaml.org,2002:merge":
                    if isinstance(value_node, _MappingNode):
                        self._reject_duplicate_keys(value_node, deep)
                    elif isinstance(value_node, _SequenceNode):
                        for sub in value_node.value:
                            if isinstance(sub, _MappingNode):
                                self._reject_duplicate_keys(sub, deep)
                    continue
                key = self.construct_object(key_node, deep=deep)
                try:
                    hash(key)
                except TypeError:
                    # Unhashable key: SafeLoader raises its standard error.
                    continue
                line = key_node.start_mark.line + 1
                if key in seen:
                    raise _DuplicateKeyError(key, seen[key], line)
                seen[key] = line


def _check_duplicate_keys(text: str) -> None:
    """Construction pre-pass whose only purpose is duplicate-key rejection.

    Drives a SafeLoader subclass instance directly — the same machinery
    yaml.safe_load uses internally. The constructed data is discarded; the
    canonical parse in load_config remains yaml.safe_load.
    """
    loader = _AegisSafeLoader(text)
    try:
        loader.get_single_data()
    finally:
        loader.dispose()


def _check_recursive_aliases(text: str) -> None:
    """Composition pre-pass rejecting cyclic YAML aliases (P1.1.1).

    yaml.compose builds the node graph WITHOUT constructing Python objects:
    every *alias resolves to the very same node object as its &anchor, so a
    cycle is exactly a container node reachable from itself. Walking with an
    ancestor-path set keyed on id(node) distinguishes a true cycle from a
    legal shared alias: the same node may appear on sibling branches (it is
    removed from the path when its subtree finishes); it is only illegal
    when it is its own ancestor. Runs before construction, so neither the
    duplicate-key pre-pass nor downstream validators ever see a cyclic
    structure. Composition only — no constructor is added or relaxed.
    """
    if yaml is None:  # load_config already guards this; narrow for Pyright
        return
    node = yaml.compose(text, Loader=_AegisSafeLoader)
    if node is None:
        return
    ancestors: Set[int] = set()

    def walk(n) -> None:
        if not isinstance(n, (_MappingNode, _SequenceNode)):
            return  # scalars cannot participate in a cycle
        if id(n) in ancestors:
            raise _RecursiveAliasError(n.start_mark.line + 1)
        ancestors.add(id(n))
        if isinstance(n, _MappingNode):
            for key_node, value_node in n.value:
                walk(key_node)
                walk(value_node)
        else:
            for item in n.value:
                walk(item)
        ancestors.remove(id(n))

    walk(node)


class RegistryParseError(ValueError):
    """A governance registry / policy could not be safely parsed (R4).

    Carries a stable ``code`` so every caller maps it to the same fail-closed
    semantics (BLOCKED), never to an empty config that could PASS.
    """

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


def safe_load_yaml(text: str) -> Any:
    """Unified safe YAML parse for governance registries/policies (R4).

    Reuses the SAME machinery as load_config (EQ-05 single authority, no second
    implementation): recursive-alias pre-pass, duplicate-key pre-pass, then the
    canonical _AegisSafeLoader parse. Raises RegistryParseError with a stable
    code on any structural problem; never returns a partial/empty document on
    error. Callers add their own top-level/version/unknown-field checks.
    """
    if yaml is None:
        raise RegistryParseError("YAML_DEPENDENCY_MISSING", "PyYAML is required")
    try:
        _check_recursive_aliases(text)
        _check_duplicate_keys(text)
    except _RecursiveAliasError as exc:
        raise RegistryParseError("RECURSIVE_YAML_ALIAS", str(exc)) from exc
    except _DuplicateKeyError as exc:
        raise RegistryParseError("DUPLICATE_YAML_KEY", str(exc)) from exc
    except yaml.YAMLError as exc:
        raise RegistryParseError("YAML_PARSE_ERROR", str(exc)) from exc
    try:
        loader = _AegisSafeLoader(text)
        try:
            return loader.get_single_data()
        finally:
            loader.dispose()
    except yaml.YAMLError as exc:
        raise RegistryParseError("YAML_PARSE_ERROR", str(exc)) from exc


def load_yaml_file(path: Any) -> Any:
    """Read a UTF-8 (BOM-tolerant) YAML file and safe-parse it (R4).

    Missing file / read error / encoding error / parse error all raise
    RegistryParseError with a stable code — fail-closed, never empty-on-error.
    """
    p = Path(path)
    if not p.is_file():
        raise RegistryParseError("FILE_NOT_FOUND", f"file not found: {p}")
    try:
        text = p.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise RegistryParseError(
            "ENCODING_ERROR",
            f"not valid UTF-8 (offset {exc.start}..{exc.end}); re-save as UTF-8") from exc
    except OSError as exc:
        raise RegistryParseError("READ_ERROR", f"cannot read file: {exc}") from exc
    return safe_load_yaml(text)


@dataclass
class ConfigResult:
    """Outcome of load_config.

    ok == True only when a config was built AND zero issues were found.
    ENVIRONMENT-only issues still yield a usable config (for doctor-style
    reporting) but ok stays False — missing environment is never PASS.
    """

    config: Optional[ProjectConfig]
    issues: Tuple[ConfigIssue, ...] = ()

    @property
    def ok(self) -> bool:
        return self.config is not None and not self.issues

    def issues_by_category(self, category: str) -> Tuple[ConfigIssue, ...]:
        return tuple(i for i in self.issues if i.category == category)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "config": self.config.summary() if self.config else None,
            "issues": [i.to_dict() for i in self.issues],
        }


def _norm(base: str, relative: str) -> str:
    """Join + lexical normalization. No realpath (no symlink/disk dependence)."""
    return os.path.normpath(os.path.join(base, relative))


def _resolve_env_root(value: Optional[str]) -> Optional[str]:
    """Resolve a trusted-runner-injected root (AEGIS_SOURCE_ROOT / AEGIS_RUNTIME_ROOT)
    to an absolute normalized path. Empty/whitespace -> None (single-root fallback).
    The value comes ONLY from the trusted execution environment, never the PR yaml."""
    if value is None:
        return None
    value = value.strip()
    if not value:
        return None
    return os.path.normpath(os.path.abspath(value))


def _materialize_checker_settings(schema: dict, user: dict) -> dict:
    """Fill every known checker with schema defaults, overlaying user values."""
    spec = schema.get("fields", {}).get("governance", {}).get("fields", {}).get(
        "checker_settings", {})
    skeleton = {name: {} for name in spec.get("fields", {})}
    skeleton.update(user or {})
    return validator.apply_defaults(skeleton, spec)


def load_config(config_path: Any, *, check_environment: bool = False) -> ConfigResult:
    """Load, validate and resolve a project configuration. Never raises for
    config problems; all findings are returned in ConfigResult.issues."""
    issues: List[ConfigIssue] = []

    if yaml is None:
        issues.append(ConfigIssue(Category.ENVIRONMENT, Code.YAML_DEPENDENCY_MISSING, "$",
                                  "PyYAML is required to parse aegis-project.yaml "
                                  "(install pyyaml; no other dependency is needed)"))
        return ConfigResult(None, tuple(issues))

    path = Path(os.path.abspath(str(config_path)))
    if not path.is_file():
        issues.append(ConfigIssue(Category.ENVIRONMENT, Code.CONFIG_NOT_FOUND, "$",
                                  f"config file not found: {path}"))
        return ConfigResult(None, tuple(issues))
    # F-27: utf-8-sig tolerates/strips a leading UTF-8 BOM; invalid bytes are
    # a STRUCTURE issue, never an escaping UnicodeDecodeError.
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        issues.append(ConfigIssue(
            Category.STRUCTURE, Code.CONFIG_ENCODING_ERROR, "$",
            f"config file is not valid UTF-8 (invalid byte(s) at offset "
            f"{exc.start}..{exc.end}); re-save the file as UTF-8"))
        return ConfigResult(None, tuple(issues))
    except OSError as exc:
        issues.append(ConfigIssue(Category.ENVIRONMENT, Code.CONFIG_READ_ERROR, "$",
                                  f"cannot read config file: {exc}"))
        return ConfigResult(None, tuple(issues))

    # P1.1.1: cyclic-alias pre-pass on the composed node graph (identity-based
    # ancestor tracking), then the F-26 duplicate-key pre-pass (SafeLoader
    # subclass). The canonical parse below remains yaml.safe_load; parse
    # failures use the same issue shape.
    try:
        _check_recursive_aliases(text)
        _check_duplicate_keys(text)
    except _RecursiveAliasError as exc:
        issues.append(ConfigIssue(Category.STRUCTURE, Code.RECURSIVE_YAML_ALIAS, "$",
                                  str(exc)))
        return ConfigResult(None, tuple(issues))
    except _DuplicateKeyError as exc:
        issues.append(ConfigIssue(Category.STRUCTURE, Code.DUPLICATE_YAML_KEY, "$",
                                  str(exc)))
        return ConfigResult(None, tuple(issues))
    except yaml.YAMLError as exc:
        issues.append(ConfigIssue(Category.STRUCTURE, Code.YAML_PARSE_ERROR, "$",
                                  f"YAML parse failed (safe_load only; arbitrary tags are "
                                  f"rejected): {exc}"))
        return ConfigResult(None, tuple(issues))

    try:
        canonical_loader = _AegisSafeLoader(text)
        try:
            raw = canonical_loader.get_single_data()
        finally:
            canonical_loader.dispose()
    except yaml.YAMLError as exc:
        issues.append(ConfigIssue(Category.STRUCTURE, Code.YAML_PARSE_ERROR, "$",
                                  f"YAML parse failed (safe_load only; arbitrary tags are "
                                  f"rejected): {exc}"))
        return ConfigResult(None, tuple(issues))

    try:
        schema = validator.load_schema()
    except (FileNotFoundError, OSError) as exc:
        issues.append(ConfigIssue(Category.ENVIRONMENT, Code.SCHEMA_NOT_FOUND, "$",
                                  f"core schema unavailable: {exc}"))
        return ConfigResult(None, tuple(issues))

    # Phase 1: structure + secrets (on raw content).
    issues.extend(validator.validate_structure(raw, schema))
    issues.extend(validator.scan_secrets(raw))
    if issues:
        return ConfigResult(None, tuple(issues))

    # Phase 2: defaults + semantics.
    data = validator.apply_defaults(raw, {"type": "map", "fields": schema.get("fields", {})})
    issues.extend(validator.validate_semantics(data))
    if issues:
        return ConfigResult(None, tuple(issues))

    # Phase 3: path resolution + containment (anchors per P1 §3).
    config_dir = str(path.parent)
    project_root = _norm(config_dir, data["project"]["root"])

    # WP-05 FINAL dual-root: the UNTRUSTED scan target and isolated runtime base
    # are injected ONLY by the trusted runner via environment (AEGIS_SOURCE_ROOT /
    # AEGIS_RUNTIME_ROOT) — NEVER read from the project yaml, so an untrusted PR
    # config cannot redirect the trusted execution path. Absent -> single-root
    # (scan_base == project_root), preserving historical behavior.
    source_root = _resolve_env_root(os.environ.get("AEGIS_SOURCE_ROOT"))
    runtime_root = _resolve_env_root(os.environ.get("AEGIS_RUNTIME_ROOT"))
    scan_base = source_root if source_root is not None else project_root

    modules: List[Module] = []
    for i, mod in enumerate(data.get("modules", [])):
        # Module SOURCE roots rebase onto the untrusted scan_base; governance
        # metadata (owned_tables/allowed_dependencies/...) stays declarative.
        module_dir = _norm(scan_base, mod["module_path"])
        validator.ensure_within(module_dir, scan_base, f"modules[{i}].module_path",
                                Code.MODULE_ESCAPE, issues)
        roots = {}
        for key in ("source_roots", "test_roots", "mapper_roots"):
            resolved = []
            for j, rel in enumerate(mod.get(key, [])):
                abs_root = _norm(module_dir, rel)
                validator.ensure_within(abs_root, module_dir,
                                        f"modules[{i}].{key}[{j}]",
                                        Code.ROOT_ESCAPE, issues)
                resolved.append(Path(abs_root))
            roots[key] = tuple(resolved)
        modules.append(Module(
            module_id=mod["module_id"],
            module_path=Path(module_dir),
            kind=mod.get("kind", "java"),
            source_roots=roots["source_roots"],
            test_roots=roots["test_roots"],
            mapper_roots=roots["mapper_roots"],
            package_prefix=mod.get("package_prefix"),
            package_prefixes=tuple(mod.get("package_prefixes", [])),
            owned_tables=tuple(mod.get("owned_tables", [])),
            allowed_dependencies=tuple(mod.get("allowed_dependencies", [])),
            public_services=tuple(mod.get("public_services", [])),
        ))

    commands: List[Command] = []
    for i, cmd in enumerate(data.get("build", {}).get("commands", [])):
        wd = _norm(project_root, cmd.get("working_dir", "."))
        validator.ensure_within(wd, project_root, f"build.commands[{i}].working_dir",
                                Code.WORKING_DIR_ESCAPE, issues)
        commands.append(Command(
            id=cmd["id"],
            argv=tuple(cmd["argv"]),
            working_dir=Path(wd),
            timeout_seconds=cmd.get("timeout_seconds", 600),
        ))

    gov = data.get("governance", {})
    baseline_path = _norm(project_root, gov.get(
        "baseline_path", ".aegis/assessments/architecture/baseline.yaml"))
    exceptions_path = _norm(project_root, gov.get(
        "exceptions_path", ".aegis/assessments/architecture/exceptions.yaml"))
    validator.ensure_within(baseline_path, project_root, "governance.baseline_path",
                            Code.GOVERNANCE_PATH_ESCAPE, issues)
    validator.ensure_within(exceptions_path, project_root, "governance.exceptions_path",
                            Code.GOVERNANCE_PATH_ESCAPE, issues)

    if issues:
        return ConfigResult(None, tuple(issues))

    governance = Governance(
        mode=gov.get("mode", "observe"),
        observe_non_blocking=bool(gov.get("observe_non_blocking", False)),
        applicable_profiles=tuple(gov.get("applicable_profiles", [])),
        adopted_domains=tuple(gov.get("adopted_domains", [])),
        baseline_path=Path(baseline_path),
        exceptions_path=Path(exceptions_path),
        checker_settings=_materialize_checker_settings(schema, gov.get("checker_settings", {})),
    )
    config = ProjectConfig(
        schema_version=data["schema_version"],
        project_id=data["project"]["project_id"],
        project_name=data["project"]["project_name"],
        project_root=Path(project_root),
        config_file=path,
        technology=data.get("technology", {}),
        modules=tuple(modules),
        commands=tuple(commands),
        governance=governance,
        source_root=Path(source_root) if source_root is not None else None,
        runtime_root=Path(runtime_root) if runtime_root is not None else None,
    )

    # Phase 4: optional environment existence probes (never commands).
    if check_environment:
        issues.extend(validator.check_environment(
            scan_base,
            [str(m.module_path) for m in config.modules],
            list(config.governance.applicable_profiles),
            _PROFILES_DIR,
        ))

    return ConfigResult(config, tuple(issues))


def load_config_or_raise(config_path: Any, *, check_environment: bool = False) -> ProjectConfig:
    """Convenience wrapper: return the config or raise ConfigValidationError."""
    result = load_config(config_path, check_environment=check_environment)
    if not result.ok:
        raise ConfigValidationError(result.issues)
    assert result.config is not None
    return result.config
