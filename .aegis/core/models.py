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
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple


@dataclass(frozen=True)
class Command:
    """One build/test command. argv is exec-style (never shell-interpreted)."""

    id: str
    argv: Tuple[str, ...]
    working_dir: Path
    timeout_seconds: int = 600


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
    owned_tables: Tuple[str, ...] = ()
    allowed_dependencies: Tuple[str, ...] = ()
    public_services: Tuple[str, ...] = ()


@dataclass(frozen=True)
class Governance:
    """Governance wiring. Paths are absolute and resolved against project root."""

    mode: str = "observe"
    applicable_profiles: Tuple[str, ...] = ()
    baseline_path: Optional[Path] = None
    exceptions_path: Optional[Path] = None
    checker_settings: Mapping[str, Any] = field(default_factory=dict)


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
