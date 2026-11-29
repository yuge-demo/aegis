"""AEGIS v1.1 WP-A — architecture role governance helpers (core layer).

Pure parsing/validation/evaluation of the OPT-IN module role inputs:

- role registry   (governance/registries/architecture.yaml in a project)
- role policy     (governance/role-policy.yaml, shipped generic or custom)
- role snapshot   (prior declaration state, for drift detection)

The frozen core Module model and project schema are NOT extended: module roles
live exclusively in the separate registry file (ADR-0012). This module never
imports scripts and never touches the project config loader; the checker script
composes these helpers with the reused arch-check rule helpers (ARCH-001/002/003).

All loaders raise ArchitectureInputError(code, detail) on malformed input; the
checker maps that to BLOCKED (fail-closed, EQ-08). Uncertain evaluation outcomes
are returned as explicit verdicts/records, never silently dropped.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Tuple

try:
    import yaml
except ImportError:  # pragma: no cover - environment probe
    yaml = None

__all__ = [
    "ArchitectureInputError",
    "RoleDeclaration", "RoleRegistry", "RolePolicy", "SnapshotEntry", "DriftRecord",
    "load_role_registry", "load_role_policy", "load_snapshot",
    "edge_verdict", "compare_snapshot",
    "normalize_adr_id", "find_adr_file", "project_relative",
    "VERDICT_LEGAL", "VERDICT_ILLEGAL", "VERDICT_UNKNOWN",
]

VERDICT_LEGAL = "legal"
VERDICT_ILLEGAL = "illegal"
VERDICT_UNKNOWN = "unknown"

_REGISTRY_TOP_KEYS = {"version", "modules", "role_policy", "snapshot", "adr"}
_REGISTRY_ENTRY_KEYS = {"role", "responsibilities", "public_interfaces", "adr"}
_POLICY_TOP_KEYS = {"version", "policy_id", "roles", "allowed_edges"}
_SNAPSHOT_TOP_KEYS = {"version", "captured_at", "modules"}
_SNAPSHOT_ENTRY_KEYS = {"role", "allowed_dependencies"}

_ADR_TOKEN_RE = re.compile(r"ADR-\d+")


class ArchitectureInputError(Exception):
    """A role-governance input file is unreadable or malformed (-> BLOCKED)."""

    def __init__(self, code: str, detail: str, path: Optional[Path] = None):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail
        self.path = path


@dataclass(frozen=True)
class RoleDeclaration:
    """One module's opt-in role declaration (registry entry)."""
    module_id: str
    role: str
    responsibilities: Tuple[str, ...] = ()
    public_interfaces: Tuple[str, ...] = ()
    adr: Tuple[str, ...] = ()


@dataclass(frozen=True)
class RoleRegistry:
    """Parsed role registry. ``modules`` is read-only (MappingProxyType)."""
    version: int
    modules: Mapping[str, RoleDeclaration]
    role_policy: Optional[str] = None   # project-root-relative override path
    snapshot: Optional[str] = None      # project-root-relative override path
    adr: Tuple[str, ...] = ()
    source: Optional[Path] = None


@dataclass(frozen=True)
class RolePolicy:
    """Whitelist of legal role->role dependency edges (generic or custom)."""
    version: int
    policy_id: str
    roles: FrozenSet[str]
    allowed_edges: FrozenSet[Tuple[str, str]]
    source: Optional[Path] = None

    @property
    def known_roles(self) -> FrozenSet[str]:
        """Roles the policy can adjudicate: declared roles + edge endpoints.

        A role absent from this set is a policy gap -> UNKNOWN (fail-closed),
        never an implicit permission or prohibition.
        """
        endpoints = {r for edge in self.allowed_edges for r in edge}
        return self.roles | endpoints


@dataclass(frozen=True)
class SnapshotEntry:
    """One module's prior declaration state (drift baseline)."""
    role: Optional[str]
    allowed_dependencies: FrozenSet[str]


@dataclass(frozen=True)
class DriftRecord:
    """One declaration drift between snapshot and current state."""
    module_id: str
    kind: str                     # role | dependencies | module-added | module-removed
    old_role: Optional[str] = None
    new_role: Optional[str] = None
    added_dependencies: Tuple[str, ...] = ()
    removed_dependencies: Tuple[str, ...] = ()


# ---- shared validation helpers -------------------------------------------

def _read_yaml_mapping(path: Path, code_prefix: str) -> Dict[str, Any]:
    if yaml is None:
        raise ArchitectureInputError(
            f"{code_prefix}_YAML_DEPENDENCY_MISSING",
            "PyYAML is required to parse role governance inputs", path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise ArchitectureInputError(
            f"{code_prefix}_READ_ERROR", f"cannot read {path}: {exc}", path)
    from core.loader import safe_load_yaml, RegistryParseError
    try:
        data = safe_load_yaml(text)
    except RegistryParseError as exc:
        raise ArchitectureInputError(
            f"{code_prefix}_{exc.code}", f"{path}: {exc.message}", path)
    if not isinstance(data, dict):
        raise ArchitectureInputError(
            f"{code_prefix}_STRUCTURE",
            f"{path}: top level must be a mapping", path)
    return data


def _check_version(data: Mapping[str, Any], path: Path, code_prefix: str) -> int:
    version = data.get("version")
    if not isinstance(version, int) or isinstance(version, bool) or version != 1:
        raise ArchitectureInputError(
            f"{code_prefix}_VERSION",
            f"{path}: version must be the integer 1 (got {version!r})", path)
    return version


def _check_keys(data: Mapping[str, Any], allowed: set, path: Path,
                code_prefix: str, where: str) -> None:
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise ArchitectureInputError(
            f"{code_prefix}_UNKNOWN_FIELD",
            f"{path}: unknown field(s) in {where}: {', '.join(unknown)}", path)


def _str_list(value: Any, path: Path, code_prefix: str,
              field: str, required: bool = False) -> Tuple[str, ...]:
    if value is None:
        if required:
            raise ArchitectureInputError(
                f"{code_prefix}_STRUCTURE", f"{path}: {field} is required", path)
        return ()
    if not isinstance(value, list):
        raise ArchitectureInputError(
            f"{code_prefix}_STRUCTURE",
            f"{path}: {field} must be a list of strings", path)
    out: List[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ArchitectureInputError(
                f"{code_prefix}_STRUCTURE",
                f"{path}: {field} entries must be non-empty strings "
                f"(got {item!r})", path)
        out.append(item)
    return tuple(out)


def _nonempty_str(value: Any, path: Path, code_prefix: str,
                  field: str, required: bool) -> Optional[str]:
    if value is None:
        if required:
            raise ArchitectureInputError(
                f"{code_prefix}_STRUCTURE", f"{path}: {field} is required", path)
        return None
    if not isinstance(value, str) or not value.strip():
        raise ArchitectureInputError(
            f"{code_prefix}_STRUCTURE",
            f"{path}: {field} must be a non-empty string (got {value!r})", path)
    return value


def _required_str(value: Any, path: Path, code_prefix: str, field: str) -> str:
    result = _nonempty_str(value, path, code_prefix, field, required=True)
    assert result is not None  # required=True guarantees a value or a raise
    return result


# ---- loaders --------------------------------------------------------------

def load_role_registry(path: Path) -> RoleRegistry:
    """Parse + strictly validate an opt-in module role registry.

    Any module_id is accepted here; membership against cfg.modules is checked
    by the caller (script layer) because core helpers never see the config.
    Custom role names are accepted verbatim — the policy, not this loader,
    decides which role edges are legal.
    """
    path = Path(path)
    data = _read_yaml_mapping(path, "REGISTRY")
    _check_keys(data, _REGISTRY_TOP_KEYS, path, "REGISTRY", "registry")
    version = _check_version(data, path, "REGISTRY")

    modules_raw = data.get("modules")
    if not isinstance(modules_raw, dict):
        raise ArchitectureInputError(
            "REGISTRY_STRUCTURE",
            f"{path}: modules must be a mapping of module_id -> declaration", path)

    modules: Dict[str, RoleDeclaration] = {}
    for mid, entry in modules_raw.items():
        if not isinstance(mid, str) or not mid.strip():
            raise ArchitectureInputError(
                "REGISTRY_STRUCTURE",
                f"{path}: module ids must be non-empty strings (got {mid!r})", path)
        if not isinstance(entry, dict):
            raise ArchitectureInputError(
                "REGISTRY_STRUCTURE",
                f"{path}: modules.{mid} must be a mapping", path)
        _check_keys(entry, _REGISTRY_ENTRY_KEYS, path, "REGISTRY", f"modules.{mid}")
        role = _required_str(entry.get("role"), path, "REGISTRY",
                             f"modules.{mid}.role")
        modules[mid] = RoleDeclaration(
            module_id=mid,
            role=role,
            responsibilities=_str_list(entry.get("responsibilities"), path,
                                       "REGISTRY", f"modules.{mid}.responsibilities"),
            public_interfaces=_str_list(entry.get("public_interfaces"), path,
                                        "REGISTRY", f"modules.{mid}.public_interfaces"),
            adr=_str_list(entry.get("adr"), path, "REGISTRY", f"modules.{mid}.adr"),
        )

    return RoleRegistry(
        version=version,
        modules=MappingProxyType(modules),
        role_policy=_nonempty_str(data.get("role_policy"), path, "REGISTRY",
                                  "role_policy", required=False),
        snapshot=_nonempty_str(data.get("snapshot"), path, "REGISTRY",
                               "snapshot", required=False),
        adr=_str_list(data.get("adr"), path, "REGISTRY", "adr"),
        source=path,
    )


def load_role_policy(path: Path) -> RolePolicy:
    """Parse + strictly validate a role dependency policy (edge whitelist)."""
    path = Path(path)
    data = _read_yaml_mapping(path, "POLICY")
    _check_keys(data, _POLICY_TOP_KEYS, path, "POLICY", "policy")
    version = _check_version(data, path, "POLICY")
    policy_id = _nonempty_str(data.get("policy_id"), path, "POLICY",
                              "policy_id", required=False) or "aegis.role_policy"
    roles = frozenset(_str_list(data.get("roles"), path, "POLICY", "roles"))

    edges_raw = data.get("allowed_edges")
    if not isinstance(edges_raw, list):
        raise ArchitectureInputError(
            "POLICY_STRUCTURE",
            f"{path}: allowed_edges is required and must be a list "
            f"of {{from, to}} mappings", path)
    edges: List[Tuple[str, str]] = []
    for i, edge in enumerate(edges_raw):
        if not isinstance(edge, dict) or set(edge) != {"from", "to"}:
            raise ArchitectureInputError(
                "POLICY_STRUCTURE",
                f"{path}: allowed_edges[{i}] must be a mapping with exactly "
                f"'from' and 'to' keys", path)
        src = _required_str(edge.get("from"), path, "POLICY",
                            f"allowed_edges[{i}].from")
        tgt = _required_str(edge.get("to"), path, "POLICY",
                            f"allowed_edges[{i}].to")
        edges.append((src, tgt))

    return RolePolicy(
        version=version,
        policy_id=policy_id,
        roles=roles,
        allowed_edges=frozenset(edges),
        source=path,
    )


def load_snapshot(path: Path) -> Dict[str, SnapshotEntry]:
    """Parse + strictly validate a prior declaration snapshot (drift input)."""
    path = Path(path)
    data = _read_yaml_mapping(path, "SNAPSHOT")
    _check_keys(data, _SNAPSHOT_TOP_KEYS, path, "SNAPSHOT", "snapshot")
    _check_version(data, path, "SNAPSHOT")
    captured_at = data.get("captured_at")
    if captured_at is not None and not isinstance(captured_at, str):
        raise ArchitectureInputError(
            "SNAPSHOT_STRUCTURE",
            f"{path}: captured_at must be a string when present", path)
    modules_raw = data.get("modules")
    if not isinstance(modules_raw, dict):
        raise ArchitectureInputError(
            "SNAPSHOT_STRUCTURE",
            f"{path}: modules must be a mapping of module_id -> prior state", path)
    out: Dict[str, SnapshotEntry] = {}
    for mid, entry in modules_raw.items():
        if not isinstance(mid, str) or not mid.strip():
            raise ArchitectureInputError(
                "SNAPSHOT_STRUCTURE",
                f"{path}: module ids must be non-empty strings", path)
        if not isinstance(entry, dict):
            raise ArchitectureInputError(
                "SNAPSHOT_STRUCTURE",
                f"{path}: modules.{mid} must be a mapping", path)
        _check_keys(entry, _SNAPSHOT_ENTRY_KEYS, path, "SNAPSHOT", f"modules.{mid}")
        role = _nonempty_str(entry.get("role"), path, "SNAPSHOT",
                             f"modules.{mid}.role", required=False)
        deps = _str_list(entry.get("allowed_dependencies"), path, "SNAPSHOT",
                         f"modules.{mid}.allowed_dependencies")
        out[mid] = SnapshotEntry(role=role, allowed_dependencies=frozenset(deps))
    return out


# ---- pure evaluation -------------------------------------------------------

def edge_verdict(policy: RolePolicy, src_role: str, tgt_role: str) -> str:
    """Adjudicate one declared role->role dependency edge.

    legal   — edge whitelisted by the policy
    illegal — both roles known to the policy, edge not whitelisted (ARCH-002)
    unknown — a role is absent from the policy: fail-closed, never PASS
    """
    known = policy.known_roles
    if src_role not in known or tgt_role not in known:
        return VERDICT_UNKNOWN
    if (src_role, tgt_role) in policy.allowed_edges:
        return VERDICT_LEGAL
    return VERDICT_ILLEGAL


def compare_snapshot(
    snapshot: Mapping[str, SnapshotEntry],
    current: Mapping[str, Tuple[Optional[str], FrozenSet[str]]],
) -> List[DriftRecord]:
    """Compare prior snapshot vs current (role, allowed_dependencies) state.

    ``current`` maps module_id -> (role or None when unregistered, declared
    dependency set). Deterministic order: module id, then kind.
    """
    records: List[DriftRecord] = []
    for mid in sorted(set(snapshot) | set(current)):
        if mid not in snapshot:
            records.append(DriftRecord(module_id=mid, kind="module-added"))
            continue
        if mid not in current:
            records.append(DriftRecord(module_id=mid, kind="module-removed"))
            continue
        snap = snapshot[mid]
        cur_role, cur_deps = current[mid]
        if snap.role != cur_role:
            records.append(DriftRecord(module_id=mid, kind="role",
                                       old_role=snap.role, new_role=cur_role))
        added = tuple(sorted(cur_deps - snap.allowed_dependencies))
        removed = tuple(sorted(snap.allowed_dependencies - cur_deps))
        if added or removed:
            records.append(DriftRecord(module_id=mid, kind="dependencies",
                                       added_dependencies=added,
                                       removed_dependencies=removed))
    return records


# ---- ADR linkage helpers ----------------------------------------------------

def normalize_adr_id(token: str) -> Optional[str]:
    """Extract an ADR-<n> id from a bare id or a file name; None if absent."""
    match = _ADR_TOKEN_RE.search(token)
    return match.group(0) if match else None


def find_adr_file(adr_id: str, adr_dirs: List[Path]) -> Optional[Path]:
    """First ADR file matching ``adr_id`` across the given directories.

    Search order is the caller's precedence (project ADR dir before the AEGIS
    governance ADR dir). Matches ``ADR-0012*.md`` style file names.
    """
    for directory in adr_dirs:
        try:
            if not directory.is_dir():
                continue
            matches = sorted(directory.glob(f"{adr_id}*.md"))
        except OSError:
            continue
        if matches:
            return matches[0]
    return None


def project_relative(path: Path, project_root: Path) -> str:
    """Project-root-relative location string (never absolute when avoidable)."""
    path = Path(path)
    project_root = Path(project_root)
    try:
        return str(path.relative_to(project_root))
    except ValueError:
        return os.path.relpath(str(path), str(project_root))
