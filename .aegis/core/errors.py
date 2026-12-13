"""Error taxonomy for AEGIS project configuration loading/validation.

Three issue categories (per AEGIS-V11-P1-I01 §6):

- STRUCTURE:   the configuration content violates the schema or semantic rules
               (types, required fields, unknown fields, enums, duplicates,
               dependency references, secrets, YAML syntax).
- PATH:        a configured path is absolute, escapes its containment root,
               or otherwise violates the path resolution contract.
- ENVIRONMENT: the configuration is well-formed but the surrounding world is
               missing something (config file absent, PyYAML absent, project
               root / module directory absent, schema file absent).

Issues are collected, never silently swallowed (EQ-08: no Tier-2 silent
recovery). A result with any issue is NOT ok; unexecuted checks are never
reported as PASS.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple


class Category:
    """Issue categories. Plain string constants for easy JSON serialization."""

    STRUCTURE = "STRUCTURE"
    PATH = "PATH"
    ENVIRONMENT = "ENVIRONMENT"

    ALL = (STRUCTURE, PATH, ENVIRONMENT)


# Stable machine-readable codes. Tests and downstream consumers (I-03 gate,
# I-09 CLI doctor) key off these codes, not message text.
class Code:
    # STRUCTURE — schema-driven
    REQUIRED_FIELD_MISSING = "REQUIRED_FIELD_MISSING"
    TYPE_MISMATCH = "TYPE_MISMATCH"
    UNKNOWN_FIELD = "UNKNOWN_FIELD"
    INVALID_ENUM = "INVALID_ENUM"
    PATTERN_MISMATCH = "PATTERN_MISMATCH"
    MIN_ITEMS = "MIN_ITEMS"
    MIN_LENGTH = "MIN_LENGTH"
    MINIMUM = "MINIMUM"
    YAML_PARSE_ERROR = "YAML_PARSE_ERROR"
    NOT_A_MAPPING = "NOT_A_MAPPING"
    DUPLICATE_YAML_KEY = "DUPLICATE_YAML_KEY"        # F-26: duplicate mapping key
    CONFIG_ENCODING_ERROR = "CONFIG_ENCODING_ERROR"  # F-27: invalid UTF-8 bytes
    RECURSIVE_YAML_ALIAS = "RECURSIVE_YAML_ALIAS"    # P1.1.1: cyclic alias/merge
    # STRUCTURE — semantic
    DUPLICATE_MODULE_ID = "DUPLICATE_MODULE_ID"
    DUPLICATE_COMMAND_ID = "DUPLICATE_COMMAND_ID"
    DUPLICATE_PROFILE = "DUPLICATE_PROFILE"
    UNKNOWN_DEPENDENCY = "UNKNOWN_DEPENDENCY"
    SELF_DEPENDENCY = "SELF_DEPENDENCY"
    DUPLICATE_TABLE_OWNER = "DUPLICATE_TABLE_OWNER"
    PACKAGE_PREFIX_CONFLICT = "PACKAGE_PREFIX_CONFLICT"  # B2: prefix claimed by >1 module
    INVALID_ARGV = "INVALID_ARGV"
    SECRET_IN_CONFIG = "SECRET_IN_CONFIG"
    # PATH
    ABSOLUTE_PATH_NOT_ALLOWED = "ABSOLUTE_PATH_NOT_ALLOWED"
    EMPTY_PATH = "EMPTY_PATH"
    MODULE_ESCAPE = "MODULE_ESCAPE"
    ROOT_ESCAPE = "ROOT_ESCAPE"
    WORKING_DIR_ESCAPE = "WORKING_DIR_ESCAPE"
    GOVERNANCE_PATH_ESCAPE = "GOVERNANCE_PATH_ESCAPE"
    # ENVIRONMENT
    CONFIG_NOT_FOUND = "CONFIG_NOT_FOUND"
    CONFIG_READ_ERROR = "CONFIG_READ_ERROR"
    CONFIG_CHANGED_DURING_SCAN = "CONFIG_CHANGED_DURING_SCAN"
    YAML_DEPENDENCY_MISSING = "YAML_DEPENDENCY_MISSING"
    SCHEMA_NOT_FOUND = "SCHEMA_NOT_FOUND"
    PROJECT_ROOT_MISSING = "PROJECT_ROOT_MISSING"
    MODULE_PATH_MISSING = "MODULE_PATH_MISSING"
    PROFILE_MISSING = "PROFILE_MISSING"


@dataclass(frozen=True)
class ConfigIssue:
    """One validation finding.

    category: Category.STRUCTURE | Category.PATH | Category.ENVIRONMENT
    code:     stable machine-readable code (see Code)
    field:    dotted config field path, e.g. ``modules[1].module_path``
    message:  human-readable explanation (English, tool-facing)
    """

    category: str
    code: str
    field: str
    message: str

    def to_dict(self) -> dict:
        return {
            "category": self.category,
            "code": self.code,
            "field": self.field,
            "message": self.message,
        }


class ConfigValidationError(Exception):
    """Raised by load_config_or_raise when the result is not ok."""

    def __init__(self, issues: Tuple[ConfigIssue, ...]):
        self.issues = tuple(issues)
        summary = "; ".join(f"[{i.category}/{i.code}] {i.field}: {i.message}" for i in issues)
        super().__init__(f"invalid AEGIS project configuration: {summary}")
