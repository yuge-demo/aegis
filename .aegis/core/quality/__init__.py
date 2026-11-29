"""WP-D quality helpers — change coupling, hotspots, duplication, complexity, baseline.

Each signal owns one module (EQ-02). All helpers are generic (no project-specific
values) and fail-closed: an inability to evaluate is an explicit error result,
never a silent empty success (EQ-08 / EQ-14).
"""

from . import baseline, complexity, duplication, git_history, registry

__all__ = ["baseline", "complexity", "duplication", "git_history", "registry"]
