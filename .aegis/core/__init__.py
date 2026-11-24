"""AEGIS Core — project configuration foundation (AEGIS-V11-P1-I01).

Public surface for downstream consumers (I-02 discovery, I-03 gate, I-09 CLI):

    from core import load_config, load_config_or_raise
    result = load_config("<project>/.aegis/aegis-project.yaml")
    if result.ok:
        cfg = result.config          # frozen ProjectConfig, absolute paths
    else:
        for issue in result.issues:  # categorized STRUCTURE / PATH / ENVIRONMENT
            ...

Core/Project separation: this package contains NO project-specific values.
All project facts live in the project's own .aegis/aegis-project.yaml.
"""

from .errors import Category, Code, ConfigIssue, ConfigValidationError
from .loader import ConfigResult, load_config, load_config_or_raise
from .models import Command, Governance, Module, ProjectConfig

__all__ = [
    "Category",
    "Code",
    "ConfigIssue",
    "ConfigValidationError",
    "ConfigResult",
    "load_config",
    "load_config_or_raise",
    "Command",
    "Governance",
    "Module",
    "ProjectConfig",
]
