"""AEGIS core.contract — Interface & Contract Governance helpers (WP-C, UER-08).

Pure, stack-agnostic building blocks consumed by scripts/contract-check.py:

    registry.py   contract registry YAML loading + structural validation,
                  semver parsing (metadata validation)
    specs.py      spec document reading (OpenAPI 3.x / JSON-Schema / db_schema),
                  format detection, internal $ref resolution (fail-closed)
    diff.py       breaking-change detection between a previous and a current
                  spec, with consumer-impact-ready Change records

Design rules (ADR-0006):
  - GENERIC: no business/project hardcoding; everything is driven by the
    project's registry YAML + aegis-project.yaml.
  - FAIL-CLOSED: anything indeterminate is an UNKNOWN change, never silently
    treated as compatible; uncertain findings are never dropped.
  - EQ-05: config loading stays owned by core.loader (frozen); finding
    identity is delegated to core.finding.identity by the script adapter.
"""

from .registry import (  # noqa: F401
    KINDS,
    ContractEntry,
    RegistryIssue,
    RegistryResult,
    SpecRef,
    load_registry,
    parse_semver,
)
from .specs import RefResolver, detect_format, read_spec_file  # noqa: F401
from .diff import (  # noqa: F401
    ADDITIVE,
    BREAKING,
    RELAXATION,
    UNKNOWN,
    Change,
    compare_specs,
    diff_db_schema,
    diff_openapi,
    diff_schema,
)
