"""Loader for <project>/.aegis/aegis-project.yaml.

Contract (AEGIS-V11-P1-I01 §3/§4):
- YAML is parsed with yaml.safe_load ONLY. No config content is ever executed
  (no eval/exec/subprocess/os.system anywhere in this package).
- Project root is resolved from the CONFIG FILE'S DIRECTORY, never os.getcwd().
- All paths are lexically normalized and containment-checked (no escape).
- Loading never runs build commands; commands are data (argv vectors).
- Every problem is reported as a categorized ConfigIssue; nothing is silently
  ignored and no unexecuted check is reported as PASS.

Public API:
    load_config(path, *, check_environment=False) -> ConfigResult
    load_config_or_raise(path, ...) -> ProjectConfig   (raises ConfigValidationError)
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, List, Optional, Tuple

from .errors import Category, Code, ConfigIssue, ConfigValidationError
from .models import Command, Governance, Module, ProjectConfig
from . import validator

try:
    import yaml  # PyYAML — the only third-party dependency (pre-existing in env)
except ImportError:  # pragma: no cover - exercised via monkeypatch in tests
    yaml = None

_PROFILES_DIR = Path(__file__).resolve().parent.parent / "governance" / "profiles"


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
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        issues.append(ConfigIssue(Category.ENVIRONMENT, Code.CONFIG_READ_ERROR, "$",
                                  f"cannot read config file: {exc}"))
        return ConfigResult(None, tuple(issues))

    try:
        raw = yaml.safe_load(text)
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

    modules: List[Module] = []
    for i, mod in enumerate(data.get("modules", [])):
        module_dir = _norm(project_root, mod["module_path"])
        validator.ensure_within(module_dir, project_root, f"modules[{i}].module_path",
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
        applicable_profiles=tuple(gov.get("applicable_profiles", [])),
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
    )

    # Phase 4: optional environment existence probes (never commands).
    if check_environment:
        issues.extend(validator.check_environment(
            project_root,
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
