"""Business Invariant Registry — model and fail-closed parser (WP-B).

The registry is an OPT-IN, project-owned YAML file (default location
``<project_root>/.aegis/governance/registries/business.yaml``). It declares
business invariants as machine-checkable data, never as prose-only rules:

    schema_version: 1
    invariants:
      - id: BIZ-ORDER-001            # unique, stable identifier
        module: order                # owning module (string), or a list of
                                     # strings — >1 owner is a VIOLATION
        description: "Order lifecycle"
        kind: state_machine          # state_machine | permission |
                                     # transaction_boundary | ownership |
                                     # cross_module_flow | general
        severity: blocking           # blocking (default) | advisory
        code_paths: ["modules/order/src"]     # project-root-relative
        test_paths: ["modules/order/tests/test_order_lifecycle.py"]
        contracts: ["CT-ORDER-001"]  # contract ids (recorded, format-checked)
        state_machine:               # REQUIRED iff kind == state_machine
          states: [DRAFT, SUBMITTED, APPROVED, REJECTED]
          initial: DRAFT
          terminal: [APPROVED, REJECTED]
          transitions:
            - {from: DRAFT, to: SUBMITTED}
            - {from: SUBMITTED, to: APPROVED}
            - {from: SUBMITTED, to: REJECTED}
        observed_transitions:        # optional recorded observations
          - {from: DRAFT, to: SUBMITTED, source: "OrderService.submit"}

Design (ADR-0005):
- Structural problems (bad YAML, wrong shapes, duplicate ids, unknown keys,
  invalid enums, missing required fields, path escapes) are REGISTRY ERRORS:
  the checker reports BLOCKED (exit 4). An ambiguous registry is never
  partially evaluated — fail-closed.
- Semantic violations of a well-formed registry (illegal transitions,
  duplicate ownership, missing executable evidence, ...) are FINDINGS
  produced by the check modules, not parse errors.
- ``yaml.safe_load`` only; no config content is ever executed (EQ-11).
- Unknown keys are rejected so a misspelled field can never silently drop
  an invariant's evidence or constraints.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, List, Optional, Tuple

if TYPE_CHECKING:
    from typing import TypeGuard

try:
    import yaml
except ImportError:  # pragma: no cover - environment without PyYAML
    yaml = None  # type: ignore[assignment]

KINDS = (
    "state_machine",
    "permission",
    "transaction_boundary",
    "ownership",
    "cross_module_flow",
    "general",
)
SEVERITIES = ("blocking", "advisory")
SCHEMA_VERSION = 1

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_STATE_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")

_INVARIANT_KEYS = {
    "id", "module", "description", "kind", "severity",
    "code_paths", "test_paths", "contracts",
    "state_machine", "observed_transitions",
}
_SM_KEYS = {"states", "transitions", "initial", "terminal"}
_TRANSITION_KEYS = {"from", "to", "source"}
_ROOT_KEYS = {"schema_version", "invariants"}


@dataclass(frozen=True)
class Transition:
    """One declared allowed transition, or one recorded observation."""

    from_state: str
    to_state: str
    source: Optional[str] = None


@dataclass(frozen=True)
class StateMachineSpec:
    states: Tuple[str, ...]
    transitions: Tuple[Transition, ...]
    initial: Optional[str] = None
    terminal: Tuple[str, ...] = ()


@dataclass(frozen=True)
class Invariant:
    id: str
    owners: Tuple[str, ...]
    description: str
    kind: str
    severity: str
    code_paths: Tuple[str, ...]
    test_paths: Tuple[str, ...]
    contracts: Tuple[str, ...]
    state_machine: Optional[StateMachineSpec]
    observed_transitions: Tuple[Transition, ...]
    index: int

    @property
    def module(self) -> str:
        """Primary owning module label (first declared owner)."""
        return self.owners[0] if self.owners else ""


@dataclass(frozen=True)
class RegistryError:
    code: str
    message: str
    location: str


@dataclass(frozen=True)
class BusinessRegistry:
    invariants: Tuple[Invariant, ...]
    errors: Tuple[RegistryError, ...]

    @property
    def ok(self) -> bool:
        return not self.errors


def _err(errors: List[RegistryError], code: str, message: str, location: str) -> None:
    errors.append(RegistryError(code, message, location))


def _is_nonempty_str(value: Any) -> TypeGuard[str]:
    return isinstance(value, str) and value.strip() != ""


def _check_path(errors: List[RegistryError], value: Any, location: str) -> bool:
    """Registry paths must be project-root-relative, contained, non-empty."""
    if not _is_nonempty_str(value):
        _err(errors, "REGISTRY_SHAPE", f"{location} must be a non-empty string", location)
        return False
    if value.startswith("/") or re.match(r"^[A-Za-z]:[\\/]", value):
        _err(errors, "REGISTRY_PATH",
             f"{location} must be project-root-relative, got absolute path '{value}'", location)
        return False
    parts = value.replace("\\", "/").split("/")
    if ".." in parts:
        _err(errors, "REGISTRY_PATH",
             f"{location} must not escape the project root ('..'): '{value}'", location)
        return False
    return True


def _parse_str_list(errors: List[RegistryError], raw: Any, location: str,
                    *, path: bool = False) -> Tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        _err(errors, "REGISTRY_SHAPE", f"{location} must be a list of strings", location)
        return ()
    out: List[str] = []
    for i, item in enumerate(raw):
        loc = f"{location}[{i}]"
        if path:
            if _check_path(errors, item, loc):
                out.append(item)
        elif _is_nonempty_str(item):
            out.append(item)
        else:
            _err(errors, "REGISTRY_SHAPE",
                 f"{loc} must be a non-empty string", loc)
    return tuple(out)


def _parse_transitions(errors: List[RegistryError], raw: Any,
                       location: str) -> Tuple[Transition, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        _err(errors, "REGISTRY_SHAPE", f"{location} must be a list", location)
        return ()
    out: List[Transition] = []
    for i, item in enumerate(raw):
        loc = f"{location}[{i}]"
        if not isinstance(item, dict):
            _err(errors, "REGISTRY_SHAPE",
                 f"{loc} must be a mapping with 'from' and 'to'", loc)
            continue
        unknown = set(item) - _TRANSITION_KEYS
        if unknown:
            _err(errors, "REGISTRY_UNKNOWN_KEY",
                 f"{loc} has unknown keys: {', '.join(sorted(unknown))}", loc)
        frm, to = item.get("from"), item.get("to")
        if not (_is_nonempty_str(frm) and _STATE_RE.match(frm)):
            _err(errors, "REGISTRY_SHAPE",
                 f"{loc}.from must be a non-empty state identifier", f"{loc}.from")
            continue
        if not (_is_nonempty_str(to) and _STATE_RE.match(to)):
            _err(errors, "REGISTRY_SHAPE",
                 f"{loc}.to must be a non-empty state identifier", f"{loc}.to")
            continue
        source = item.get("source")
        if source is not None and not _is_nonempty_str(source):
            _err(errors, "REGISTRY_SHAPE",
                 f"{loc}.source must be a non-empty string when present", f"{loc}.source")
            source = None
        out.append(Transition(frm, to, source))
    return tuple(out)


def _parse_state_machine(errors: List[RegistryError], raw: Any,
                         location: str) -> Optional[StateMachineSpec]:
    if not isinstance(raw, dict):
        _err(errors, "REGISTRY_SHAPE",
             f"{location} must be a mapping (states/transitions/initial/terminal)", location)
        return None
    unknown = set(raw) - _SM_KEYS
    if unknown:
        _err(errors, "REGISTRY_UNKNOWN_KEY",
             f"{location} has unknown keys: {', '.join(sorted(unknown))}", location)
    states_raw = raw.get("states")
    states: Tuple[str, ...] = ()
    if not isinstance(states_raw, list) or not states_raw:
        _err(errors, "REGISTRY_SHAPE",
             f"{location}.states must be a non-empty list of state identifiers",
             f"{location}.states")
    else:
        collected: List[str] = []
        seen = set()
        for i, s in enumerate(states_raw):
            loc = f"{location}.states[{i}]"
            if not (_is_nonempty_str(s) and _STATE_RE.match(s)):
                _err(errors, "REGISTRY_SHAPE",
                     f"{loc} must be a non-empty state identifier", loc)
                continue
            if s in seen:
                _err(errors, "REGISTRY_SHAPE",
                     f"{loc} duplicates state '{s}'", loc)
                continue
            seen.add(s)
            collected.append(s)
        states = tuple(collected)
    transitions = _parse_transitions(errors, raw.get("transitions"),
                                     f"{location}.transitions")
    initial = raw.get("initial")
    if initial is not None and not (_is_nonempty_str(initial) and _STATE_RE.match(initial)):
        _err(errors, "REGISTRY_SHAPE",
             f"{location}.initial must be a state identifier", f"{location}.initial")
        initial = None
    terminal = _parse_str_list(errors, raw.get("terminal"), f"{location}.terminal")
    if not states:
        return None
    return StateMachineSpec(states, transitions, initial, terminal)


def parse_registry(text: str) -> BusinessRegistry:
    """Parse and structurally validate registry YAML text.

    Returns a BusinessRegistry; any structural problem is collected in
    ``errors`` (fail-closed: the caller must report BLOCKED, never evaluate
    a partially-understood registry).
    """
    errors: List[RegistryError] = []
    if yaml is None:  # pragma: no cover
        return BusinessRegistry((), (RegistryError(
            "REGISTRY_DEPENDENCY", "PyYAML is required to parse the registry",
            "registry"),))
    from core.loader import safe_load_yaml, RegistryParseError
    try:
        data = safe_load_yaml(text)
    except RegistryParseError as exc:
        return BusinessRegistry((), (RegistryError(
            "REGISTRY_YAML_ERROR", f"registry YAML: {exc.code}: {exc.message}",
            "registry"),))
    if data is None:
        return BusinessRegistry((), (RegistryError(
            "REGISTRY_SHAPE", "registry is empty", "registry"),))
    if not isinstance(data, dict):
        return BusinessRegistry((), (RegistryError(
            "REGISTRY_SHAPE", "registry root must be a mapping", "registry"),))

    unknown = set(data) - _ROOT_KEYS
    if unknown:
        _err(errors, "REGISTRY_UNKNOWN_KEY",
             f"registry root has unknown keys: {', '.join(sorted(unknown))}", "registry")
    version = data.get("schema_version")
    if version != SCHEMA_VERSION:
        _err(errors, "REGISTRY_SCHEMA_VERSION",
             f"schema_version must be {SCHEMA_VERSION}, got {version!r}",
             "registry.schema_version")
    inv_raw = data.get("invariants")
    if not isinstance(inv_raw, list):
        _err(errors, "REGISTRY_SHAPE",
             "invariants must be a list (may be empty)", "registry.invariants")
        return BusinessRegistry((), tuple(errors))

    invariants: List[Invariant] = []
    seen_ids = set()
    for i, item in enumerate(inv_raw):
        loc = f"invariants[{i}]"
        if not isinstance(item, dict):
            _err(errors, "REGISTRY_SHAPE", f"{loc} must be a mapping", loc)
            continue
        unknown = set(item) - _INVARIANT_KEYS
        if unknown:
            _err(errors, "REGISTRY_UNKNOWN_KEY",
                 f"{loc} has unknown keys: {', '.join(sorted(unknown))}", loc)

        inv_id = item.get("id")
        if not (_is_nonempty_str(inv_id) and _ID_RE.match(inv_id)):
            _err(errors, "REGISTRY_SHAPE",
                 f"{loc}.id must be a non-empty identifier "
                 "(letters/digits/._-, starting alphanumeric)", f"{loc}.id")
            continue
        if inv_id in seen_ids:
            _err(errors, "REGISTRY_DUPLICATE_ID",
                 f"{loc}.id '{inv_id}' is declared more than once; invariant ids "
                 "must be unique", f"{loc}.id")
            continue
        seen_ids.add(inv_id)

        module_raw = item.get("module")
        owners: Tuple[str, ...]
        if _is_nonempty_str(module_raw):
            owners = (module_raw,)
        elif isinstance(module_raw, list) and module_raw:
            owners = _parse_str_list(errors, module_raw, f"{loc}.module")
            if not owners:
                continue
        else:
            _err(errors, "REGISTRY_SHAPE",
                 f"{loc}.module must be a non-empty module id or a non-empty list "
                 "of module ids", f"{loc}.module")
            continue

        description = item.get("description")
        if not _is_nonempty_str(description):
            _err(errors, "REGISTRY_SHAPE",
                 f"{loc}.description must be a non-empty string", f"{loc}.description")
            continue
        kind = item.get("kind")
        if kind not in KINDS:
            _err(errors, "REGISTRY_KIND",
                 f"{loc}.kind must be one of {', '.join(KINDS)}, got {kind!r}",
                 f"{loc}.kind")
            continue
        severity = item.get("severity", "blocking")
        if severity not in SEVERITIES:
            _err(errors, "REGISTRY_SEVERITY",
                 f"{loc}.severity must be one of {', '.join(SEVERITIES)}, "
                 f"got {severity!r}", f"{loc}.severity")
            continue

        code_paths = _parse_str_list(errors, item.get("code_paths"),
                                     f"{loc}.code_paths", path=True)
        test_paths = _parse_str_list(errors, item.get("test_paths"),
                                     f"{loc}.test_paths", path=True)
        contracts = _parse_str_list(errors, item.get("contracts"),
                                    f"{loc}.contracts")

        sm_raw = item.get("state_machine")
        state_machine: Optional[StateMachineSpec] = None
        if kind == "state_machine":
            if sm_raw is None:
                _err(errors, "REGISTRY_SHAPE",
                     f"{loc}: kind 'state_machine' requires a state_machine block "
                     "(states + transitions)", f"{loc}.state_machine")
                continue
            state_machine = _parse_state_machine(errors, sm_raw, f"{loc}.state_machine")
        elif sm_raw is not None:
            _err(errors, "REGISTRY_SHAPE",
                 f"{loc}: state_machine block is only valid for kind 'state_machine'",
                 f"{loc}.state_machine")
            continue

        observed_raw = item.get("observed_transitions")
        if observed_raw is not None and kind != "state_machine":
            _err(errors, "REGISTRY_SHAPE",
                 f"{loc}: observed_transitions is only valid for kind 'state_machine'",
                 f"{loc}.observed_transitions")
            continue
        observed = _parse_transitions(errors, observed_raw,
                                      f"{loc}.observed_transitions")

        invariants.append(Invariant(
            id=inv_id, owners=owners, description=description, kind=kind,
            severity=severity, code_paths=code_paths, test_paths=test_paths,
            contracts=contracts, state_machine=state_machine,
            observed_transitions=observed, index=i,
        ))

    return BusinessRegistry(tuple(invariants), tuple(errors))
