"""Bounded, read-only project file discovery for the security checker (WP-F).

No execution, no network. Traversal is deterministic (sorted), skips VCS/build/
dependency directories, refuses symlinks that escape the project root, and caps
file size so a hostile tree cannot exhaust memory. Binary files are skipped.

The checker scans the *project* tree. The project's own ``.aegis`` governance
directory is skipped by default: it holds config/artifacts, not product source,
and re-scanning our own redacted artifacts would be noise. Callers may override.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Optional, Sequence

# Directories never descended into. Generic across stacks (no framework names).
SKIP_DIRS = frozenset(
    {
        ".git", ".hg", ".svn", ".aegis", "node_modules", "bower_components",
        "target", "build", "dist", "out", ".gradle", ".idea", ".vscode",
        "__pycache__", ".venv", "venv", "env", ".tox", ".mypy_cache",
        ".pytest_cache", "vendor", "coverage", ".next", ".nuxt",
    }
)

# Source extensions considered for secret / code-pattern scanning. Generic.
SOURCE_EXTENSIONS = frozenset(
    {
        ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs",
        ".java", ".kt", ".kts", ".scala", ".groovy", ".go", ".rs",
        ".rb", ".php", ".cs", ".c", ".h", ".cpp", ".cc", ".hpp",
        ".m", ".mm", ".swift", ".sh", ".bash", ".zsh", ".ps1",
        ".sql", ".yaml", ".yml", ".json", ".toml", ".ini", ".cfg",
        ".conf", ".properties", ".env", ".xml", ".tf", ".hcl",
        ".vue", ".svelte", ".gradle", ".txt", ".md", ".pem", ".key",
    }
)

# Migration / DDL file extensions.
SQL_EXTENSIONS = frozenset({".sql", ".ddl"})

# Dependency manifest filenames recognised across ecosystems (generic).
DEPENDENCY_MANIFESTS = frozenset(
    {
        "package.json", "requirements.txt", "Pipfile", "pyproject.toml",
        "pom.xml", "build.gradle", "build.gradle.kts", "go.mod",
        "Cargo.toml", "Gemfile", "composer.json", "*.csproj",
        "packages.config", "ivy.xml",
    }
)

MAX_FILE_BYTES = 2_000_000  # 2 MB cap per file


@dataclass(frozen=True)
class SourceFile:
    """A readable text file inside the project root."""

    path: Path          # absolute
    rel: str            # project-root-relative, POSIX separators
    text: str


def _is_binary(sample: bytes) -> bool:
    return b"\x00" in sample


def iter_source_files(
    project_root: Path,
    extensions: Optional[frozenset] = None,
    skip_dirs: frozenset = SKIP_DIRS,
    max_bytes: int = MAX_FILE_BYTES,
) -> Iterator[SourceFile]:
    """Yield readable text files under ``project_root`` with matching extension.

    ``extensions=None`` uses :data:`SOURCE_EXTENSIONS`. Dotfiles whose name ends
    in a known extension (``.env``) are included. Symlinks are not followed.
    """
    exts = SOURCE_EXTENSIONS if extensions is None else extensions
    root = Path(project_root).resolve()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in skip_dirs)
        for name in sorted(filenames):
            p = Path(dirpath) / name
            if p.is_symlink():
                continue
            suffix = p.suffix.lower()
            is_env = name == ".env" or name.startswith(".env.")
            if suffix not in exts and not is_env:
                continue
            try:
                if p.stat().st_size > max_bytes:
                    continue
                raw = p.read_bytes()
            except OSError:
                continue
            if _is_binary(raw[:4096]):
                continue
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                try:
                    text = raw.decode("latin-1")
                except UnicodeDecodeError:
                    continue
            rel = p.relative_to(root).as_posix()
            yield SourceFile(path=p, rel=rel, text=text)


def find_manifests(project_root: Path) -> Sequence[SourceFile]:
    """Return dependency-manifest files present in the project (generic).

    Name-based discovery (manifests such as ``Pipfile``/``go.mod`` have no
    useful extension). Read-only; unreadable manifests are skipped here and
    surfaced as UNKNOWN by the advisory matcher when it cannot parse them.
    """
    names = {n for n in DEPENDENCY_MANIFESTS if not n.startswith("*")}
    root = Path(project_root).resolve()
    found = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            if name not in names and not name.endswith(".csproj"):
                continue
            p = Path(dirpath) / name
            if p.is_symlink():
                continue
            try:
                if p.stat().st_size > MAX_FILE_BYTES:
                    continue
                text = p.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            rel = p.relative_to(root).as_posix()
            found[rel] = SourceFile(path=p, rel=rel, text=text)
    return [found[k] for k in sorted(found)]