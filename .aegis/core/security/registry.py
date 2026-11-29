"""Opt-in security registry loading for WP-F (fail-closed).

The security checker is OPT-IN: it evaluates a project only when a registry
file exists at ``<project_root>/.aegis/governance/registries/security.yaml``
(or an explicit ``--registry`` path). Absent default registry => SKIPPED.
Malformed registry => BLOCKED (never a guess, never a silent PASS).

Schema (all keys validated; unknown keys rejected):

    version: 1                     # required, integer 1
    checker: security              # optional, must equal "security"
    settings:                      # optional; every sub-scan defaults enabled
      secret_scan:
        enabled: true
        use_gitleaks: true         # shell out if installed; built-in always runs
        gitleaks_timeout_seconds: 120
      advisory_scan:
        enabled: true
        advisory_sources:          # optional override; paths relative to the
          - ../advisories          # registry file's directory; [] disables
      code_patterns:
        enabled: true
      migration_scan:
        enabled: true
        migration_roots:           # optional; project-root-relative dirs
          - db/migration
      data_deletion:
        enabled: true

YAML is parsed with yaml.safe_load only; no config content is ever executed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional

import yaml

REGISTRY_RELPATH = ".aegis/governance/registries/security.yaml"

_SUBSCAN_KEYS = {
    "secret_scan": {"enabled", "use_gitleaks", "gitleaks_timeout_seconds"},
    "advisory_scan": {"enabled", "advisory_sources"},
    "code_patterns": {"enabled"},
    "migration_scan": {"enabled", "migration_roots"},
    "data_deletion": {"enabled"},
}


class RegistryError(ValueError):
    """Malformed security registry (caller maps this to BLOCKED, exit 4)."""


def _bool(value, where: str) -> bool:
    if not isinstance(value, bool):
        raise RegistryError(f"{where} must be a boolean, got {value!r}")
    return value


def _str_list(value, where: str) -> List[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise RegistryError(f"{where} must be a list of non-empty strings")
    return [v.strip() for v in value]


def load_registry(path: Path) -> Dict:
    """Load + validate the registry. Returns normalized settings dict.

    Normalized shape::

        {
          "secret_scan": {"enabled": bool, "use_gitleaks": bool,
                          "gitleaks_timeout_seconds": int},
          "advisory_scan": {"enabled": bool, "advisory_sources": list|None},
          "code_patterns": {"enabled": bool},
          "migration_scan": {"enabled": bool, "migration_roots": list|None},
          "data_deletion": {"enabled": bool},
        }

    ``advisory_sources=None`` means "use the defaults" (shipped AEGIS advisory
    dir + project-local advisory dir if present); ``[]`` means explicitly no
    advisory database.
    """
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise RegistryError(f"registry unreadable: {path}: {exc}")
    from core.loader import safe_load_yaml, RegistryParseError
    try:
        doc = safe_load_yaml(text)
    except RegistryParseError as exc:
        raise RegistryError(f"registry {exc.code}: {path}: {exc.message}")
    if not isinstance(doc, dict):
        raise RegistryError(f"registry must be a YAML mapping: {path}")
    unknown = set(doc) - {"version", "checker", "settings"}
    if unknown:
        raise RegistryError(f"registry has unknown top-level keys: {sorted(unknown)}")
    version = doc.get("version")
    if version != 1:
        raise RegistryError(f"registry 'version' must be 1, got {version!r}")
    checker = doc.get("checker", "security")
    if checker != "security":
        raise RegistryError(f"registry 'checker' must be 'security', got {checker!r}")
    settings = doc.get("settings", {})
    if not isinstance(settings, dict):
        raise RegistryError("registry 'settings' must be a mapping")
    unknown = set(settings) - set(_SUBSCAN_KEYS)
    if unknown:
        raise RegistryError(f"registry settings has unknown keys: {sorted(unknown)}")

    norm: Dict = {}
    for name, allowed in _SUBSCAN_KEYS.items():
        block = settings.get(name, {})
        if not isinstance(block, dict):
            raise RegistryError(f"settings.{name} must be a mapping")
        unknown = set(block) - allowed
        if unknown:
            raise RegistryError(f"settings.{name} has unknown keys: {sorted(unknown)}")
        entry: Dict = {"enabled": _bool(block.get("enabled", True), f"settings.{name}.enabled")}
        if name == "secret_scan":
            entry["use_gitleaks"] = _bool(
                block.get("use_gitleaks", True), "settings.secret_scan.use_gitleaks"
            )
            timeout = block.get("gitleaks_timeout_seconds", 120)
            if not isinstance(timeout, int) or isinstance(timeout, bool) or not (1 <= timeout <= 3600):
                raise RegistryError(
                    "settings.secret_scan.gitleaks_timeout_seconds must be an integer in 1..3600"
                )
            entry["gitleaks_timeout_seconds"] = timeout
        elif name == "advisory_scan":
            entry["advisory_sources"] = (
                _str_list(block["advisory_sources"], "settings.advisory_scan.advisory_sources")
                if "advisory_sources" in block else None
            )
        elif name == "migration_scan":
            entry["migration_roots"] = (
                _str_list(block["migration_roots"], "settings.migration_scan.migration_roots")
                if "migration_roots" in block else None
            )
        norm[name] = entry
    return norm