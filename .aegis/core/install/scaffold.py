"""AEGIS init scaffolding (WP-I).

Scaffolds a minimal, VALID .aegis/ skeleton into a target project:

    .aegis/aegis-project.yaml        (from templates/aegis-project.template.yaml)
    .aegis/governance/registries/    (project rule registry home)
    .aegis/assessments/architecture/ (baseline / exceptions home)
    .aegis/hooks/pre-commit          (hook template, executable)
    .aegis/ci/aegis-ci.yaml          (CI workflow template)
    .aegis/state/aegis-version.lock  (version lock)
    AGENTS.md                        (governance entry doc, project root)
    .git/hooks/pre-commit            (ONLY with --git-hook, delegate wrapper)

HARD RULE (WP-I / EQ-06 / EQ-11): an existing file is NEVER overwritten —
not AGENTS.md, not the project config, not hooks, not CI, not the lock.
Every such item is reported as SKIPPED_EXISTS. Directories are created with
exist_ok (a directory is never a user asset being clobbered). The generated
config is validated with the REAL core.loader before it is written, so init
can never leave an invalid config behind.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..loader import load_config
from .lock import lock_path, write_lock

AEGIS_ROOT = Path(__file__).resolve().parents[2]
TEMPLATES_DIR = AEGIS_ROOT / "templates"

_PROJECT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")

# Skeleton directories (created, never destructive).
_SKELETON_DIRS = (
    ".aegis/governance/registries",
    ".aegis/assessments/architecture",
)

# Template copies: (template relative path, target relative path, executable).
_TEMPLATE_COPIES = (
    ("hooks/pre-commit", ".aegis/hooks/pre-commit", True),
    ("ci/aegis-ci.yaml", ".aegis/ci/aegis-ci.yaml", False),
    ("AGENTS.template.md", "AGENTS.md", False),
)

_GIT_HOOK_WRAPPER = """\
#!/bin/sh
# Installed by `aegis-install init --git-hook`. Delegates to the AEGIS-managed
# hook; an existing .git/hooks/pre-commit is never overwritten by init.
ROOT="$(git rev-parse --show-toplevel 2>/dev/null || pwd)"
exec sh "$ROOT/.aegis/hooks/pre-commit"
"""


# WP-04: idempotent, non-clobbering .aegis/.gitignore merge. Only the marked managed
# block is owned by AEGIS; user entries outside it are always preserved. Mirrors
# core.engine.runtime_paths.GITIGNORE_RUNTIME_ENTRIES (kept local so install/doctor
# stays dependency-free). assessments/ stays tracked (authoritative baseline home).
_GITIGNORE_REL = ".aegis/.gitignore"
_GITIGNORE_ENTRIES = ("state/", "evidence/")
_GITIGNORE_BEGIN = "# >>> AEGIS runtime (managed) >>>"
_GITIGNORE_END = "# <<< AEGIS runtime (managed) <<<"
_GITIGNORE_BLOCK_RE = re.compile(
    re.escape(_GITIGNORE_BEGIN) + r".*?" + re.escape(_GITIGNORE_END) + r"\n?",
    re.DOTALL)


def _gitignore_block() -> str:
    return "\n".join((_GITIGNORE_BEGIN, *_GITIGNORE_ENTRIES, _GITIGNORE_END)) + "\n"


def _merge_gitignore(actions: List[Dict[str, Any]], root: Path) -> None:
    """Create or merge the managed runtime-ignore block; never remove user lines."""
    dest = root / _GITIGNORE_REL
    block = _gitignore_block()
    if not dest.exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(block, encoding="utf-8")
        actions.append({"path": _GITIGNORE_REL, "action": "CREATED"})
        return
    text = dest.read_text(encoding="utf-8")
    if _GITIGNORE_BEGIN in text and _GITIGNORE_END in text:
        new = _GITIGNORE_BLOCK_RE.sub(block, text, count=1)
        if new == text:
            actions.append({"path": _GITIGNORE_REL, "action": "UNCHANGED"})
            return
        dest.write_text(new, encoding="utf-8")
        actions.append({"path": _GITIGNORE_REL, "action": "UPDATED"})
        return
    sep = "" if (not text or text.endswith("\n")) else "\n"
    dest.write_text(text + sep + block, encoding="utf-8")
    actions.append({"path": _GITIGNORE_REL, "action": "UPDATED"})


class InitError(Exception):
    """Controlled init failure (bad target, bad project id, missing template)."""


def slugify(name: str) -> str:
    """Best-effort project-id slug from a directory name (lowercase, [a-z0-9_-])."""
    slug = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)[:64].rstrip("-")
    return slug


def _render_config(project_id: str, project_name: str) -> str:
    template = TEMPLATES_DIR / "aegis-project.template.yaml"
    if not template.is_file():
        raise InitError(f"config template missing: {template}")
    # Names are sanitized so the double-quoted YAML scalars stay well-formed.
    safe_name = " ".join(project_name.split()).replace('"', "'")
    return (template.read_text(encoding="utf-8")
            .replace("{{PROJECT_ID}}", project_id)
            .replace("{{PROJECT_NAME}}", safe_name))


def _copy_if_absent(actions: List[Dict[str, Any]], target: Path,
                    rel: str, content: str, executable: bool) -> None:
    dest = target / rel
    if dest.exists():
        actions.append({"path": rel, "action": "SKIPPED_EXISTS"})
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(content, encoding="utf-8")
    if executable:
        dest.chmod(0o755)
    actions.append({"path": rel, "action": "CREATED"})


def init_project(target: Any, *, project_id: Optional[str] = None,
                 project_name: Optional[str] = None,
                 git_hook: bool = False) -> Dict[str, Any]:
    """Scaffold the AEGIS skeleton into ``target``. Never overwrites files.

    Returns a report: {"target", "project_id", "actions": [{path, action}],
    "created", "skipped"}. Raises InitError for controlled failures.
    """
    root = Path(target).resolve()
    if root.exists() and not root.is_dir():
        raise InitError(f"target exists but is not a directory: {root}")
    root.mkdir(parents=True, exist_ok=True)

    pid = project_id or slugify(root.name)
    if not _PROJECT_ID_RE.fullmatch(pid):
        raise InitError(
            f"project_id '{pid}' does not match {_PROJECT_ID_RE.pattern}; "
            "pass --project-id explicitly")
    pname = project_name or root.name

    actions: List[Dict[str, Any]] = []

    # 1. Project config — rendered, validated with the REAL loader, then
    #    written only if absent. Validation happens on a probe file inside
    #    the target so path resolution matches the final location.
    config_rel = ".aegis/aegis-project.yaml"
    config_dest = root / config_rel
    if config_dest.exists():
        actions.append({"path": config_rel, "action": "SKIPPED_EXISTS"})
    else:
        rendered = _render_config(pid, pname)
        config_dest.parent.mkdir(parents=True, exist_ok=True)
        probe = config_dest.with_name(".aegis-project.init-probe.yaml")
        try:
            probe.write_text(rendered, encoding="utf-8")
            result = load_config(probe)
            if not result.ok:
                raise InitError(
                    "rendered template config failed validation: "
                    + "; ".join(f"[{i.code}] {i.field}: {i.message}"
                                for i in result.issues))
        finally:
            if probe.exists():
                probe.unlink()
        config_dest.write_text(rendered, encoding="utf-8")
        actions.append({"path": config_rel, "action": "CREATED"})

    # 2. Skeleton directories (+ .gitkeep so they survive git cloning).
    for rel in _SKELETON_DIRS:
        d = root / rel
        d.mkdir(parents=True, exist_ok=True)
        keep = d / ".gitkeep"
        if not keep.exists():
            keep.write_text("", encoding="utf-8")
        actions.append({"path": rel + "/", "action": "ENSURED_DIR"})

    # 3. Template copies (hook, CI, AGENTS.md) — skip-if-exists.
    for tpl_rel, dest_rel, executable in _TEMPLATE_COPIES:
        tpl = TEMPLATES_DIR / tpl_rel
        if not tpl.is_file():
            raise InitError(f"template missing: {tpl}")
        _copy_if_absent(actions, root, dest_rel,
                        tpl.read_text(encoding="utf-8"), executable)

    # 4. Version lock — skip if present (upgrade owns lock refresh).
    if lock_path(root).exists():
        actions.append({"path": ".aegis/state/aegis-version.lock",
                        "action": "SKIPPED_EXISTS"})
    else:
        write_lock(root, AEGIS_ROOT)
        actions.append({"path": ".aegis/state/aegis-version.lock",
                        "action": "CREATED"})

    # 5. Optional git hook wiring (opt-in; never overwrites a user hook).
    if git_hook:
        git_dir = root / ".git"
        if not git_dir.is_dir():
            actions.append({"path": ".git/hooks/pre-commit",
                            "action": "SKIPPED_NO_GIT"})
        else:
            _copy_if_absent(actions, root, ".git/hooks/pre-commit",
                            _GIT_HOOK_WRAPPER, True)

    # 6. Runtime .gitignore — idempotent safe merge (never clobbers user entries).
    _merge_gitignore(actions, root)

    created = sum(1 for a in actions if a["action"] == "CREATED")
    skipped = sum(1 for a in actions if a["action"].startswith("SKIPPED"))
    return {"target": str(root), "project_id": pid, "actions": actions,
            "created": created, "skipped": skipped}