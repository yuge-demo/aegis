"""WP-D quality registry — opt-in per-project thresholds, strictly validated.

The registry lives at <project_root>/.aegis/governance/registries/quality.yaml
(or an explicit --registry path). Absent -> the checker SKIPs (opt-in).
Malformed -> BLOCKED (fail-closed): unknown keys, wrong types, out-of-range
values and unsafe paths are all rejected, never silently ignored (EQ-08).

All shipped defaults are ADVISORY (observe posture). A project promotes a
signal to `blocking` explicitly, after it understands its baseline and false
positive rate (workflows/code-health-assessment.md).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import List, Tuple

try:
    import yaml
except ImportError:  # pragma: no cover - PyYAML is a project dependency
    yaml = None

REGISTRY_RELPATH = os.path.join(".aegis", "governance", "registries", "quality.yaml")
SUPPORTED_VERSION = 1
SEVERITIES = ("blocking", "advisory")

DEFAULTS = {
    "change_coupling": {
        "enabled": True,
        "max_commits": 500,
        "min_cochange_commits": 3,
        "min_support": 0.0,
        "cross_module_severity": "advisory",
    },
    "hotspots": {
        "enabled": True,
        "min_changes": 5,
        "top": 20,
        "severity": "advisory",
    },
    "duplication": {
        "enabled": True,
        "min_block_lines": 6,
        "min_block_tokens": 30,
        "severity": "advisory",
    },
    "private_helper_dup": {
        "enabled": True,
        "min_arity": 1,
        "severity": "advisory",
    },
    "complexity": {
        "enabled": True,
        "max_branch_density": 0.30,
        "min_function_lines": 8,
        "severity": "advisory",
    },
    "baseline": {
        "enabled": True,
        "path": os.path.join(".aegis", "assessments", "quality",
                             "quality-baseline.json"),
        "regression_severity": "advisory",
        "tolerance": 0.0,
    },
}

_TOP_KEYS = {"version", "checker", "settings"}


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_num(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_registry(data, project_root: Path) -> Tuple[dict, List[str]]:
    """Validate parsed registry data; return (normalized_settings, issues)."""
    issues: List[str] = []
    root = Path(project_root).resolve()
    if not isinstance(data, dict):
        return {}, ["registry must be a YAML mapping"]
    for key in data:
        if key not in _TOP_KEYS:
            issues.append(f"unknown top-level key '{key}'")
    version = data.get("version")
    if not _is_int(version) or version != SUPPORTED_VERSION:
        issues.append(f"version must be the integer {SUPPORTED_VERSION}")
    if "checker" in data and data["checker"] != "quality":
        issues.append("checker must be 'quality'")
    settings = data.get("settings")
    if not isinstance(settings, dict):
        issues.append("settings must be a mapping")
        return {}, issues

    normalized = {domain: dict(defaults) for domain, defaults in DEFAULTS.items()}
    for domain, values in settings.items():
        if domain not in DEFAULTS:
            issues.append(f"unknown settings domain '{domain}'")
            continue
        if not isinstance(values, dict):
            issues.append(f"settings.{domain} must be a mapping")
            continue
        for key, value in values.items():
            if key not in DEFAULTS[domain]:
                issues.append(f"unknown key settings.{domain}.{key}")
                continue
            field = f"settings.{domain}.{key}"
            if key == "enabled":
                if not isinstance(value, bool):
                    issues.append(f"{field} must be a boolean")
                    continue
            elif key in ("cross_module_severity", "severity", "regression_severity"):
                if value not in SEVERITIES:
                    issues.append(f"{field} must be one of {SEVERITIES}")
                    continue
            elif key == "path":
                if not isinstance(value, str) or not value.strip():
                    issues.append(f"{field} must be a non-empty relative path")
                    continue
                if os.path.isabs(value):
                    issues.append(f"{field} must be relative to the project root")
                    continue
                candidate = Path(os.path.normpath(os.path.join(str(root), value)))
                try:
                    candidate.relative_to(root)
                except ValueError:
                    issues.append(f"{field} escapes the project root")
                    continue
                value = os.path.normpath(value)
            elif key == "min_support":
                if not _is_num(value) or not 0.0 <= value <= 1.0:
                    issues.append(f"{field} must be a number in [0, 1]")
                    continue
            elif key == "max_branch_density":
                if not _is_num(value) or value <= 0:
                    issues.append(f"{field} must be a number > 0")
                    continue
            elif key == "tolerance":
                if not _is_num(value) or value < 0:
                    issues.append(f"{field} must be a number >= 0")
                    continue
            else:  # integer thresholds
                minimum = 2 if key == "min_cochange_commits" else (
                    3 if key == "min_block_lines" else 1)
                if not _is_int(value) or value < minimum:
                    issues.append(f"{field} must be an integer >= {minimum}")
                    continue
            normalized[domain][key] = value
    return normalized, issues


def load_registry(path: Path, project_root: Path) -> Tuple[dict, List[str]]:
    """Read + parse + validate a registry file. Never raises for bad content."""
    if yaml is None:
        return {}, ["PyYAML is not installed; cannot parse the quality registry"]
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        return {}, [f"registry read failed: {exc}"]
    from core.loader import safe_load_yaml, RegistryParseError
    try:
        data = safe_load_yaml(text)
    except RegistryParseError as exc:
        return {}, [f"registry {exc.code}: {exc.message}"]
    return validate_registry(data, project_root)
