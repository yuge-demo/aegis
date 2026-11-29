"""core.business — machine-checkable business-invariant governance (WP-B).

Pure governance logic for the business domain checker. Modules:

- registry:      Business Invariant Registry model + fail-closed YAML parser
- ownership:     unique-ownership validation (EQ-05)
- state_machine: declared-model constraints + observed-transition validation
- linkage:       executable-evidence linkage validation (fail-closed)
- impact:        change-impact intersection stub
- evaluate:      orchestration -> shared domain-checker report
- findings:      finding construction (blocking / advisory / unknown)

Depends only on the standard library and PyYAML (registry parsing). No
imports of scripts, the engine, or other checkers; nothing here executes
project code or commands (EQ-11). See governance/adr/ADR-0005.
"""
from .registry import (
    KINDS,
    SEVERITIES,
    BusinessRegistry,
    Invariant,
    RegistryError,
    StateMachineSpec,
    Transition,
    parse_registry,
)
from .findings import ADVISORY, BLOCKING, UNKNOWN, make_finding
from .ownership import check_ownership
from .state_machine import (
    Marker,
    Observation,
    check_state_machine,
    extract_transition_markers,
)
from .linkage import DOC_EXTENSIONS, check_linkage
from .impact import impacted_invariants, normalize_relpath, path_intersects
from .evaluate import (
    VERSION,
    blocked_report,
    evaluate_registry,
    skipped_report,
)

__all__ = [
    "KINDS", "SEVERITIES", "BusinessRegistry", "Invariant", "RegistryError",
    "StateMachineSpec", "Transition", "parse_registry",
    "ADVISORY", "BLOCKING", "UNKNOWN", "make_finding",
    "check_ownership",
    "Marker", "Observation", "check_state_machine", "extract_transition_markers",
    "DOC_EXTENSIONS", "check_linkage",
    "impacted_invariants", "normalize_relpath", "path_intersects",
    "VERSION", "blocked_report", "evaluate_registry", "skipped_report",
]
