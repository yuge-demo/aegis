"""Supported source languages and module selection shared by discovery and audit."""
from pathlib import Path

EXTENSIONS = {
    "python": {".py"}, "java": {".java"}, "vue": {".vue"},
    "typescript": {".ts", ".tsx", ".mts", ".cts"},
    "javascript": {".js", ".jsx", ".mjs", ".cjs"},
}

GENERATED_DIRS = {"node_modules", "target", "dist", "build", ".git",
                  "out", ".gradle", ".idea", "coverage", "bin",
                  ".venv", ".tox", "__pycache__"}


def is_generated(path: Path, project_root: Path) -> bool:
    # Checkout ancestors (such as /build/workspace) are not part of the project.
    return not GENERATED_DIRS.isdisjoint(path.relative_to(project_root).parts)


def _module_languages(module, tech):
    """Config-driven language dispatch (F-39 fix). Reads REAL technology fields:
    frontend.framework [vue,react,none] and frontend.language [typescript,javascript].
    """
    java_enabled = bool((tech.get("java") or {}).get("enabled", False))
    fe = tech.get("frontend") or {}
    frontend_enabled = bool(fe.get("enabled", False))
    python_enabled = bool((tech.get("python") or {}).get("enabled", False))
    kind = module.kind
    if kind in ("java", "library"):
        if not java_enabled:
            return set(), "technology.java.enabled is false — Java profile not active"
        return {"java"}, None
    if kind == "frontend":
        if not frontend_enabled:
            return set(), "technology.frontend.enabled is false — frontend profile not active"
        framework = fe.get("framework") or "none"
        language = fe.get("language")
        if language == "typescript":
            script = {"typescript"}
        elif language == "javascript":
            script = {"javascript"}
        else:
            # language unset → scan BOTH script families so nothing is silently missed.
            script = {"javascript", "typescript"}
        if framework == "vue":
            return {"vue"} | script, None
        # react / none → script languages only (.vue not assumed).
        return script, None
    if kind == "python":
        if python_enabled:
            return {"python"}, None
        return set(), "technology.python.enabled is false — Python profile not active"
    return set(), f"kind={kind} has no source language for health scanning"
