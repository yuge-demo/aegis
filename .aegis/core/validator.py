"""Validation for AEGIS project configuration.

Layers (all produce ConfigIssue lists; nothing is silently ignored):

1. validate_structure  — generic walk driven by schema/aegis-project.schema.yaml
                         (types, required, unknown-field policy, enums, patterns,
                         list minima, relative-path form).
2. scan_secrets        — rejects credential-like keys/values anywhere in the config.
3. validate_semantics  — cross-field rules the schema cannot express: uniqueness,
                         dependency references, self-dependency, table ownership,
                         argv sanity, profile duplicates.
4. check_environment   — optional on-disk existence checks (project root, module
                         dirs, technology profiles). Never runs commands.

Path CONTAINMENT (escape detection) is enforced by the loader during resolution,
using ensure_within() below, because it needs the resolved absolute anchors.

This module never executes commands, never evaluates config content as code,
and never depends on os.getcwd().
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from .errors import Category, Code, ConfigIssue

# Schema lives next to the core package, resolved from __file__ (never cwd).
_SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schema" / "aegis-project.schema.yaml"
_SCHEMA_CACHE: Optional[dict] = None

_SECRET_KEY_RE = re.compile(
    r"(password|passwd|secret|token|api_?key|private_?key|credential|access_?key)",
    re.IGNORECASE,
)
_PEM_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_URL_CRED_RE = re.compile(r"://[^/\s:@]+:[^/\s@]+@")
_WIN_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")


def load_schema(schema_path: Optional[Path] = None) -> dict:
    """Load the structural schema (cached). Raises FileNotFoundError if absent.

    The caller (loader) translates absence into an ENVIRONMENT issue.
    """
    global _SCHEMA_CACHE
    if schema_path is None and _SCHEMA_CACHE is not None:
        return _SCHEMA_CACHE
    import yaml  # guarded by loader before any validation runs

    path = Path(schema_path) if schema_path is not None else _SCHEMA_PATH
    with open(path, "r", encoding="utf-8") as fh:
        schema = yaml.safe_load(fh)
    if schema_path is None:
        _SCHEMA_CACHE = schema
    return schema


def _issue(category: str, code: str, field: str, message: str) -> ConfigIssue:
    return ConfigIssue(category=category, code=code, field=field or "$", message=message)


def _is_absolute_form(value: str) -> bool:
    return os.path.isabs(value) or value.startswith("~") or bool(_WIN_DRIVE_RE.match(value))


def _walk(value: Any, spec: dict, field: str, policy: str, issues: List[ConfigIssue]) -> None:
    """Generic schema-driven structural validation of one node."""
    t = spec.get("type")
    if t == "map":
        if not isinstance(value, dict):
            issues.append(_issue(Category.STRUCTURE, Code.TYPE_MISMATCH, field,
                                 f"expected mapping, got {type(value).__name__}"))
            return
        fields = spec.get("fields", {})
        for key in value:
            if key not in fields and policy == "reject":
                issues.append(_issue(Category.STRUCTURE, Code.UNKNOWN_FIELD,
                                     f"{field}.{key}" if field else str(key),
                                     f"unknown field '{key}' (policy: {policy}); "
                                     "extend the schema via a reviewed schema_version bump"))
        for name, fspec in fields.items():
            child_field = f"{field}.{name}" if field else name
            if name in value:
                _walk(value[name], fspec, child_field, policy, issues)
            elif fspec.get("required", False):
                issues.append(_issue(Category.STRUCTURE, Code.REQUIRED_FIELD_MISSING,
                                     child_field, "required field is missing"))
    elif t == "list":
        if not isinstance(value, list):
            issues.append(_issue(Category.STRUCTURE, Code.TYPE_MISMATCH, field,
                                 f"expected list, got {type(value).__name__}"))
            return
        min_items = spec.get("min_items")
        if min_items is not None and len(value) < min_items:
            issues.append(_issue(Category.STRUCTURE, Code.MIN_ITEMS, field,
                                 f"expected at least {min_items} item(s), got {len(value)}"))
        item_spec = spec.get("items")
        if item_spec:
            for i, item in enumerate(value):
                _walk(item, item_spec, f"{field}[{i}]", policy, issues)
    elif t in ("string", "path"):
        if not isinstance(value, str):
            issues.append(_issue(Category.STRUCTURE, Code.TYPE_MISMATCH, field,
                                 f"expected string, got {type(value).__name__}"))
            return
        min_length = spec.get("min_length")
        if min_length is not None and len(value) < min_length:
            issues.append(_issue(Category.STRUCTURE, Code.MIN_LENGTH, field,
                                 f"expected non-empty string (min_length={min_length})"))
        pattern = spec.get("pattern")
        if pattern and not re.fullmatch(pattern, value):
            issues.append(_issue(Category.STRUCTURE, Code.PATTERN_MISMATCH, field,
                                 f"value '{value}' does not match required pattern {pattern}"))
        enum = spec.get("enum")
        if enum is not None and value not in enum:
            issues.append(_issue(Category.STRUCTURE, Code.INVALID_ENUM, field,
                                 f"value '{value}' not in allowed values {enum}"))
        if t == "path":
            if value == "":
                issues.append(_issue(Category.PATH, Code.EMPTY_PATH, field,
                                     "path must not be empty"))
            elif _is_absolute_form(value):
                issues.append(_issue(Category.PATH, Code.ABSOLUTE_PATH_NOT_ALLOWED, field,
                                     f"path '{value}' must be relative (absolute paths, '~' "
                                     "and drive letters are rejected for portability)"))
    elif t == "integer":
        if not isinstance(value, int) or isinstance(value, bool):
            issues.append(_issue(Category.STRUCTURE, Code.TYPE_MISMATCH, field,
                                 f"expected integer, got {type(value).__name__}"))
            return
        minimum = spec.get("minimum")
        if minimum is not None and value < minimum:
            issues.append(_issue(Category.STRUCTURE, Code.MINIMUM, field,
                                 f"value {value} below minimum {minimum}"))
        enum = spec.get("enum")
        if enum is not None and value not in enum:
            issues.append(_issue(Category.STRUCTURE, Code.INVALID_ENUM, field,
                                 f"value {value} not in allowed values {enum}"))
    elif t == "boolean":
        if not isinstance(value, bool):
            issues.append(_issue(Category.STRUCTURE, Code.TYPE_MISMATCH, field,
                                 f"expected boolean, got {type(value).__name__}"))
    else:
        # Schema authoring error — surface, never ignore.
        issues.append(_issue(Category.ENVIRONMENT, Code.SCHEMA_NOT_FOUND, field,
                             f"schema declares unsupported type '{t}'"))


def validate_structure(raw: Any, schema: dict) -> List[ConfigIssue]:
    """Validate raw parsed YAML against the schema. Returns all findings."""
    issues: List[ConfigIssue] = []
    if not isinstance(raw, dict):
        issues.append(_issue(Category.STRUCTURE, Code.NOT_A_MAPPING, "$",
                             "config root must be a YAML mapping"))
        return issues
    policy = schema.get("unknown_fields_policy", "reject")
    _walk(raw, {"type": "map", "fields": schema.get("fields", {})}, "", policy, issues)
    return issues


def apply_defaults(raw: Any, spec: dict) -> Any:
    """Return a deep copy of raw with schema defaults filled in (no mutation)."""
    t = spec.get("type")
    if t == "map" and isinstance(raw, dict):
        out: Dict[str, Any] = {}
        fields = spec.get("fields", {})
        for key, value in raw.items():
            out[key] = apply_defaults(value, fields[key]) if key in fields else value
        for name, fspec in fields.items():
            if name not in out and "default" in fspec:
                out[name] = _copy_default(fspec["default"])
        return out
    if t == "list" and isinstance(raw, list):
        item_spec = spec.get("items")
        return [apply_defaults(item, item_spec) if item_spec else item for item in raw]
    return raw


def _copy_default(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _copy_default(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_copy_default(v) for v in value]
    return value


def scan_secrets(raw: Any, field: str = "") -> List[ConfigIssue]:
    """Reject credential-like keys and values anywhere in the config.

    Policy (P1 §4): production secrets must never live in aegis-project.yaml.
    Keys matching secret indicators and values containing PEM private keys or
    URL-embedded credentials are structural errors.
    """
    issues: List[ConfigIssue] = []
    if isinstance(raw, dict):
        for key, value in raw.items():
            child = f"{field}.{key}" if field else str(key)
            if _SECRET_KEY_RE.search(str(key)):
                issues.append(_issue(Category.STRUCTURE, Code.SECRET_IN_CONFIG, child,
                                     f"field name '{key}' looks like a credential; secrets must "
                                     "never be stored in aegis-project.yaml"))
            issues.extend(scan_secrets(value, child))
    elif isinstance(raw, list):
        for i, item in enumerate(raw):
            issues.extend(scan_secrets(item, f"{field}[{i}]"))
    elif isinstance(raw, str):
        if _PEM_RE.search(raw) or _URL_CRED_RE.search(raw):
            issues.append(_issue(Category.STRUCTURE, Code.SECRET_IN_CONFIG, field,
                                 "value contains an embedded credential (PEM private key "
                                 "or URL user:password); secrets must never be stored in "
                                 "aegis-project.yaml"))
    return issues


def validate_semantics(data: dict) -> List[ConfigIssue]:
    """Cross-field semantic rules on the defaults-applied config."""
    issues: List[ConfigIssue] = []
    modules = data.get("modules", [])
    module_ids = set()
    for i, mod in enumerate(modules):
        mid = mod.get("module_id")
        if mid in module_ids:
            issues.append(_issue(Category.STRUCTURE, Code.DUPLICATE_MODULE_ID,
                                 f"modules[{i}].module_id",
                                 f"module_id '{mid}' is declared more than once"))
        module_ids.add(mid)

    for i, mod in enumerate(modules):
        for j, dep in enumerate(mod.get("allowed_dependencies", [])):
            field = f"modules[{i}].allowed_dependencies[{j}]"
            if dep == mod.get("module_id"):
                issues.append(_issue(Category.STRUCTURE, Code.SELF_DEPENDENCY, field,
                                     f"module '{dep}' depends on itself"))
            elif dep not in module_ids:
                issues.append(_issue(Category.STRUCTURE, Code.UNKNOWN_DEPENDENCY, field,
                                     f"allowed_dependencies references undeclared module '{dep}'"))

    table_owner: Dict[str, str] = {}
    for i, mod in enumerate(modules):
        for j, table in enumerate(mod.get("owned_tables", [])):
            field = f"modules[{i}].owned_tables[{j}]"
            if table in table_owner:
                issues.append(_issue(Category.STRUCTURE, Code.DUPLICATE_TABLE_OWNER, field,
                                     f"table '{table}' already owned by module "
                                     f"'{table_owner[table]}'; a table has exactly one owner"))
            else:
                table_owner[table] = mod.get("module_id")

    # B2 / ADR-0001: a package prefix maps to exactly one logical module. The
    # effective set is the union of singular package_prefix + package_prefixes;
    # an identical effective prefix claimed by two different modules is a
    # conflict (nested prefixes across modules stay legal — longest wins).
    prefix_owner: Dict[str, str] = {}
    for i, mod in enumerate(modules):
        effective = set(mod.get("package_prefixes", []))
        if mod.get("package_prefix"):
            effective.add(mod["package_prefix"])
        for prefix in sorted(effective):
            if prefix in prefix_owner and prefix_owner[prefix] != mod.get("module_id"):
                issues.append(_issue(
                    Category.STRUCTURE, Code.PACKAGE_PREFIX_CONFLICT,
                    f"modules[{i}].package_prefixes",
                    f"package prefix '{prefix}' is claimed by both "
                    f"'{prefix_owner[prefix]}' and '{mod.get('module_id')}'; "
                    f"a package prefix maps to exactly one logical module"))
            else:
                prefix_owner.setdefault(prefix, mod.get("module_id"))

    commands = data.get("build", {}).get("commands", [])
    command_ids = set()
    for i, cmd in enumerate(commands):
        cid = cmd.get("id")
        if cid in command_ids:
            issues.append(_issue(Category.STRUCTURE, Code.DUPLICATE_COMMAND_ID,
                                 f"build.commands[{i}].id",
                                 f"command id '{cid}' is declared more than once"))
        command_ids.add(cid)
        for j, arg in enumerate(cmd.get("argv", [])):
            if not isinstance(arg, str) or arg.strip() == "":
                issues.append(_issue(Category.STRUCTURE, Code.INVALID_ARGV,
                                     f"build.commands[{i}].argv[{j}]",
                                     "argv items must be non-empty, non-whitespace strings"))

    profiles = data.get("governance", {}).get("applicable_profiles", [])
    seen_profiles = set()
    for i, profile in enumerate(profiles):
        if profile in seen_profiles:
            issues.append(_issue(Category.STRUCTURE, Code.DUPLICATE_PROFILE,
                                 f"governance.applicable_profiles[{i}]",
                                 f"profile '{profile}' listed more than once"))
        seen_profiles.add(profile)
    return issues


def ensure_within(child: str, parent: str, field: str, code: str,
                  issues: List[ConfigIssue]) -> None:
    """Lexical containment check on absolute normalized paths (no disk access)."""
    if not Path(child).is_relative_to(Path(parent)):
        issues.append(_issue(Category.PATH, code, field,
                             f"path '{child}' escapes its containment root '{parent}'"))


def check_environment(project_root: str, module_paths: List[str],
                      profiles: List[str], profiles_dir: Path) -> List[ConfigIssue]:
    """Optional existence checks. Distinguishes ENVIRONMENT from STRUCTURE/PATH.

    Never executes anything; only stat-like existence probes.
    """
    issues: List[ConfigIssue] = []
    if not Path(project_root).is_dir():
        issues.append(_issue(Category.ENVIRONMENT, Code.PROJECT_ROOT_MISSING, "project.root",
                             f"project root directory does not exist: {project_root}"))
    for i, mp in enumerate(module_paths):
        if not Path(mp).is_dir():
            issues.append(_issue(Category.ENVIRONMENT, Code.MODULE_PATH_MISSING,
                                 f"modules[{i}].module_path",
                                 f"module directory does not exist: {mp}"))
    for i, name in enumerate(profiles):
        if not (profiles_dir / name / "profile.yaml").is_file():
            issues.append(_issue(Category.ENVIRONMENT, Code.PROFILE_MISSING,
                                 f"governance.applicable_profiles[{i}]",
                                 f"technology profile not found in core: {name}"))
    return issues
