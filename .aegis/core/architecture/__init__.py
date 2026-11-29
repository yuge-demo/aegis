"""AEGIS v1.1 WP-A — architecture role governance helpers (opt-in, additive).

See core/architecture/roles.py and governance/adr/ADR-0012-module-role-model.md.
The frozen core Module model / project schema are intentionally untouched.
"""

from .roles import (  # noqa: F401
    ArchitectureInputError,
    DriftRecord,
    RoleDeclaration,
    RolePolicy,
    RoleRegistry,
    SnapshotEntry,
    VERDICT_ILLEGAL,
    VERDICT_LEGAL,
    VERDICT_UNKNOWN,
    compare_snapshot,
    edge_verdict,
    find_adr_file,
    load_role_policy,
    load_role_registry,
    load_snapshot,
    normalize_adr_id,
    project_relative,
)
