"""Immutable models for a resolved AEGIS project configuration.

All Path fields are ABSOLUTE, lexically normalized (os.path.normpath) paths
resolved according to the P1 path contract:

    project.root            -> relative to the config file's directory
    module_path             -> relative to project root
    source/test/mapper roots-> relative to module_path
    commands[].working_dir  -> relative to project root
    governance.*_path       -> relative to project root

Models are produced only after structural + semantic + path validation pass.
They are frozen: consumers (checkers, gate, CLI) cannot mutate shared state.

Deep immutability (AEGIS-V11-P1.1 F-28): dataclass(frozen=True) alone only
stops attribute rebinding; nested dict/list values used to stay mutable.
Every container field is now recursively frozen at construction time via
deep_freeze (Mapping -> MappingProxyType over FRESH copies, list -> tuple),
so mutating the original input afterwards cannot affect a model.
MappingProxyType is not serializable by json.dumps, therefore each model
exposes to_dict() (recursive thaw); summary() keeps its original shape.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from pathlib import Path
from types import MappingProxyType
from typing import Any, Dict, Optional, Tuple


def deep_freeze(value: Any) -> Any:
    """Recursively freeze containers, COPYING them (F-28).

    Mapping -> MappingProxyType over a fresh dict; list/tuple -> tuple;
    set/frozenset -> frozenset; anything else passes through unchanged.
    Because every container is copied, mutating the original input after
    model construction cannot affect the model.
    """
    if isinstance(value, Mapping):
        return MappingProxyType({k: deep_freeze(v) for k, v in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(deep_freeze(v) for v in value)
    if isinstance(value, (set, frozenset)):
        return frozenset(deep_freeze(v) for v in value)
    return value


def thaw(value: Any) -> Any:
    """Inverse of deep_freeze for JSON serialization (F-28).

    Mapping -> dict, tuple -> list, frozenset -> deterministic list,
    Path -> str; anything else passes through unchanged. MappingProxyType
    is not serializable by json.dumps, so models expose to_dict().
    """
    if isinstance(value, Mapping):
        return {k: thaw(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return [thaw(v) for v in value]
    if isinstance(value, frozenset):
        return [thaw(v) for v in sorted(value, key=repr)]
    if isinstance(value, Path):
        return str(value)
    return value


def _freeze_container_fields(obj: Any) -> None:
    """__post_init__ helper: deep-freeze every container field in place.

    Uses object.__setattr__ because the dataclasses are frozen; scalar and
    Path fields are untouched.
    """
    for f in fields(obj):
        value = getattr(obj, f.name)
        if isinstance(value, (Mapping, list, tuple, set, frozenset)):
            object.__setattr__(obj, f.name, deep_freeze(value))


@dataclass(frozen=True)
class Command:
    """One build/test command. argv is exec-style (never shell-interpreted)."""

    id: str
    argv: Tuple[str, ...]
    working_dir: Path
    timeout_seconds: int = 600

    def __post_init__(self) -> None:
        _freeze_container_fields(self)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "argv": list(self.argv),
            "working_dir": str(self.working_dir),
            "timeout_seconds": self.timeout_seconds,
        }


@dataclass(frozen=True)
class Module:
    """One governance module. A project may declare any number of modules."""

    module_id: str
    module_path: Path
    kind: str = "java"
    source_roots: Tuple[Path, ...] = ()
    test_roots: Tuple[Path, ...] = ()
    mapper_roots: Tuple[Path, ...] = ()
    package_prefix: Optional[str] = None
    package_prefixes: Tuple[str, ...] = ()
    owned_tables: Tuple[str, ...] = ()
    allowed_dependencies: Tuple[str, ...] = ()
    public_services: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _freeze_container_fields(self)

    @property
    def effective_package_prefixes(self) -> Tuple[str, ...]:
        """B2 / ADR-0001: explicit union of the singular package_prefix and the
        plural package_prefixes, deduplicated and deterministically ordered.
        Singular-only configs yield {prefix}; plural-only yield the list; both
        present merge by union (never silent override)."""
        merged = set(self.package_prefixes)
        if self.package_prefix:
            merged.add(self.package_prefix)
        return tuple(sorted(merged))

    def to_dict(self) -> Dict[str, Any]:
        return {
            "module_id": self.module_id,
            "module_path": str(self.module_path),
            "kind": self.kind,
            "source_roots": [str(p) for p in self.source_roots],
            "test_roots": [str(p) for p in self.test_roots],
            "mapper_roots": [str(p) for p in self.mapper_roots],
            "package_prefix": self.package_prefix,
            "package_prefixes": list(self.package_prefixes),
            "effective_package_prefixes": list(self.effective_package_prefixes),
            "owned_tables": list(self.owned_tables),
            "allowed_dependencies": list(self.allowed_dependencies),
            "public_services": list(self.public_services),
        }


@dataclass(frozen=True)
class Governance:
    """Governance wiring. Paths are absolute and resolved against project root."""

    mode: str = "observe"
    # WP-13 WP-03: observe relaxation is EXPLICIT opt-in. Absent (default false)
    # observe keeps the current strict gate (findings still FAIL) so adding
    # governance.mode never silently lowers an existing project's gate.
    observe_non_blocking: bool = False
    applicable_profiles: Tuple[str, ...] = ()
    adopted_domains: Tuple[str, ...] = ()
    baseline_path: Optional[Path] = None
    exceptions_path: Optional[Path] = None
    checker_settings: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        _freeze_container_fields(self)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "mode": self.mode,
            "applicable_profiles": list(self.applicable_profiles),
            "adopted_domains": list(self.adopted_domains),
            "baseline_path": str(self.baseline_path) if self.baseline_path is not None else None,
            "exceptions_path": str(self.exceptions_path) if self.exceptions_path is not None else None,
            "checker_settings": thaw(self.checker_settings),
        }


@dataclass(frozen=True)
class ProjectConfig:
    """A fully resolved, validated project configuration."""

    schema_version: int
    project_id: str
    project_name: str
    project_root: Path
    config_file: Path
    technology: Mapping[str, Any]
    modules: Tuple[Module, ...]
    commands: Tuple[Command, ...]
    governance: Governance
    # WP-05 FINAL dual-root (additive, opt-in). source_root = UNTRUSTED PR scan
    # target, injected ONLY by the trusted runner via env AEGIS_SOURCE_ROOT (never
    # from PR yaml). runtime_root = isolated artifact/evidence base (env
    # AEGIS_RUNTIME_ROOT). Both default None -> fall back to project_root, so the
    # single-root behavior (and the historical test baseline) is unchanged.
    source_root: Optional[Path] = None
    runtime_root: Optional[Path] = None

    def __post_init__(self) -> None:
        _freeze_container_fields(self)

    @property
    def scan_root(self) -> Path:
        """Root whose SOURCE files checkers scan: untrusted source_root when the
        trusted runner injected one, else the trusted project_root (single-root)."""
        return self.source_root if self.source_root is not None else self.project_root

    @property
    def artifact_root(self) -> Path:
        """Isolated runtime base for artifacts/evidence/quarantine. Defaults to
        project_root (trusted) when no runtime_root was injected."""
        return self.runtime_root if self.runtime_root is not None else self.project_root

    def to_dict(self) -> Dict[str, Any]:
        """Full JSON-serializable representation (recursive thaw, F-28)."""
        return {
            "schema_version": self.schema_version,
            "project_id": self.project_id,
            "project_name": self.project_name,
            "project_root": str(self.project_root),
            "config_file": str(self.config_file),
            "source_root": str(self.source_root) if self.source_root is not None else None,
            "runtime_root": str(self.runtime_root) if self.runtime_root is not None else None,
            "scan_root": str(self.scan_root),
            "technology": thaw(self.technology),
            "modules": [m.to_dict() for m in self.modules],
            "commands": [c.to_dict() for c in self.commands],
            "governance": self.governance.to_dict(),
        }

    def module(self, module_id: str) -> Optional[Module]:
        """Look up a module by id; None when absent."""
        for m in self.modules:
            if m.module_id == module_id:
                return m
        return None

    def command(self, command_id: str) -> Optional[Command]:
        """Look up a build command by id; None when absent."""
        for c in self.commands:
            if c.id == command_id:
                return c
        return None

    def summary(self) -> Dict[str, Any]:
        """JSON-serializable overview for reports and CLI output."""
        return {
            "schema_version": self.schema_version,
            "project_id": self.project_id,
            "project_name": self.project_name,
            "project_root": str(self.project_root),
            "config_file": str(self.config_file),
            "modules": [m.module_id for m in self.modules],
            "commands": [c.id for c in self.commands],
            "governance_mode": self.governance.mode,
            "applicable_profiles": list(self.governance.applicable_profiles),
        }
