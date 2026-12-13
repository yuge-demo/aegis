"""Canonical asset and test discovery for the checker and coverage audit."""
import os
from pathlib import Path
import logging

_LOG = logging.getLogger(__name__)

ASSET_EXTS = {".sql", ".ddl", ".json", ".csv", ".yaml", ".yml"}
TEST_LANG = {
    ".java": "java",
    ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".ts": "typescript", ".tsx": "typescript", ".mts": "typescript", ".cts": "typescript",
    ".py": "python",
}
# Non-code files that may sit under test_roots but are fixtures/resources, not test
# code: they must NOT be reported as an unsupported test language.
RESOURCE_EXTS = ASSET_EXTS | {
    ".xml", ".properties", ".txt", ".md", ".html", ".css", ".png", ".jpg", ".jpeg",
    ".svg", ".gif", ".ico", ".woff", ".woff2", ".ttf", ".lock", ".gitkeep", ".bmp",
}
EXCLUDE_DIRS = {
    ".git", ".aegis", "node_modules", "target", "dist", "build", "out", ".venv",
    "venv", "env", "__pycache__", ".idea", ".gradle", ".mvn", "coverage", ".next",
    ".nuxt", ".pytest_cache", ".mypy_cache", ".tox", "bower_components",
}
# B3 / ADR-0002: generated / backup / release trees pruned by EXACT directory-name
# match at a path boundary (never a basename glob — '*backup*' would wrongly prune
# a real 'my_backup_service' business directory). Suppressed for any subtree the
# project explicitly declares (an asset_roots entry, or a module source/test/mapper
# root, including the ancestor chain leading to it), so a formal migration under a
# directory named 'backup' is still scanned. Real business SQL/DDL/migrations and
# test fixtures are never excluded by a name heuristic alone.
DEFAULT_SCAN_EXCLUDE_DIRS = {
    "output", "backups", "backup", "dump", "release", "docs",
    ".playwright-mcp", ".playwright-cli",
}

def _rel(p, root):
    try:
        return Path(p).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return Path(p).as_posix()


def _within_root(path, root_real):
    """F-40: True iff the normalized REAL path (symlinks resolved) stays inside
    the project root. Lexical '..' escapes and symlinks pointing outside fail."""
    try:
        rp = Path(path).resolve()
        rp.relative_to(root_real)
        return True
    except (ValueError, OSError, RuntimeError):
        return False


def _count_asset_files(dirpath):
    """Name-only count of asset-ext files under dirpath (NO content read).

    Reports excluded_files for a pruned tree without parsing it — the performance
    problem was reading/parsing huge backup SQL, not walking names. Symlinks are
    not followed (metadata only); build/VCS dirs are pruned.
    """
    n = 0
    for dp, dns, fns in os.walk(dirpath, followlinks=False):
        dns[:] = [d for d in dns if d not in EXCLUDE_DIRS]
        for fn in fns:
            if os.path.splitext(fn)[1].lower() in ASSET_EXTS:
                n += 1
    return n


def _scope_roots(project_root, cfg, settings):
    """Resolve B3 scan-scope inputs (ADR-0002).

    Returns (walk_bases, protected_roots, exclude_set, scope_issues):
      walk_bases      — explicit asset_roots (resolved, containment-checked) when
                        declared, else [project_root] (whole-tree discovery).
      protected_roots — real paths of explicit asset_roots + every declared module
                        source/test/mapper root; default exclusion is suppressed
                        for these subtrees AND their ancestor chain.
      exclude_set     — normalized project-relative exclude_paths (boundary match).
      scope_issues    — explainable problems (escaping/missing roots), never silent.
    """
    root = Path(project_root).resolve()
    settings = settings or {}
    issues, protected, walk_bases = [], set(), []
    for ar in settings.get("asset_roots", []) or []:
        p = root / ar
        try:
            real = p.resolve()
            real.relative_to(root)
        except (ValueError, OSError, RuntimeError):
            issues.append({"path": str(ar), "rule": "asset_roots",
                           "reason": "asset_root escapes project root or is unreadable"})
            continue
        if not real.is_dir():
            issues.append({"path": str(ar), "rule": "asset_roots",
                           "reason": "asset_root directory missing"})
            continue
        walk_bases.append(real)
        protected.add(str(real))
    if cfg is not None:
        for m in cfg.modules:
            for coll in (m.source_roots, m.test_roots, m.mapper_roots):
                for r in coll:
                    try:
                        protected.add(str(Path(r).resolve()))
                    except (OSError, RuntimeError) as exc:
                        _LOG.warning("Unresolvable module root (%s), skipping protection", type(exc).__name__)
                        continue
    exclude_set = set()
    for ep in settings.get("exclude_paths", []) or []:
        norm = os.path.normpath(str(ep)).replace(os.sep, "/")
        if norm and norm != ".":
            exclude_set.add(norm)
    if not walk_bases:
        walk_bases = [root]
    return walk_bases, protected, exclude_set, issues


def _is_protected(real_str, protected):
    """True iff real_str is under a protected root OR is an ancestor of one."""
    for pr in protected:
        if real_str == pr or real_str.startswith(pr + os.sep) or pr.startswith(real_str + os.sep):
            return True
    return False


def _excluded_by_paths(rel, exclude_set):
    """Exact project-relative path-boundary match (never basename fuzzy)."""
    return any(rel == e or rel.startswith(e + "/") for e in exclude_set)


def discover_assets(project_root, cfg=None, settings=None):
    """F-44 + B3/ADR-0002: walk for asset files with symlink boundary control AND
    project-configurable scan scope.

    Returns (assets, out_of_scope, scan_stats, exclusions). External / dangling /
    looping symlinks never enter assets (their content is never read, so external
    DDL cannot pollute table ownership); each is an OUT_OF_SCOPE finding. Internal
    symlinks resolve to their canonical real project-relative key and dedup.

    Scope: explicit asset_roots limit the walk; exclude_paths always prunes by path
    boundary; DEFAULT_SCAN_EXCLUDE_DIRS prunes generated/backup/release trees unless
    the project explicitly declares them (asset_roots / module roots). Exclusions are
    recorded with rule + reason; scan_stats proves a large backup tree is not read.
    """
    root = Path(project_root).resolve()
    walk_bases, protected, exclude_set, scope_issues = _scope_roots(root, cfg, settings)
    assets = {}
    out_of_scope = []
    exclusions = list(scope_issues)
    visited_dirs = set()
    discovered = excluded = skipped = 0

    def link_rel(p):
        try:
            return str(Path(p).relative_to(root)).replace(os.sep, "/")
        except ValueError:
            return Path(p).as_posix()

    def rel_of(p):
        try:
            return Path(p).relative_to(root).as_posix()
        except ValueError:
            return Path(p).as_posix()

    for base in walk_bases:
        for dirpath, dirnames, filenames in os.walk(base, followlinks=True):
            dp_real = str(Path(dirpath).resolve())
            if dp_real in visited_dirs:        # symlink loop back into a walked dir
                dirnames[:] = []
                continue
            visited_dirs.add(dp_real)
            keep = []
            for d in sorted(dirnames):
                if d in EXCLUDE_DIRS:
                    continue
                full = Path(dirpath) / d
                rel_d = rel_of(full)
                if _excluded_by_paths(rel_d, exclude_set):
                    cnt = _count_asset_files(full) if full.is_dir() else 0
                    excluded += cnt; discovered += cnt
                    exclusions.append({"path": rel_d, "rule": "exclude_paths",
                                       "reason": "project exclude_paths", "excluded_files": cnt})
                    continue
                if d in DEFAULT_SCAN_EXCLUDE_DIRS:
                    full_real = str(full.resolve()) if full.exists() else str(full)
                    if not _is_protected(full_real, protected):
                        cnt = _count_asset_files(full) if full.is_dir() else 0
                        excluded += cnt; discovered += cnt
                        exclusions.append({"path": rel_d, "rule": "default_generated_backup",
                                           "reason": "generated/backup/release directory (default exclusion)",
                                           "excluded_files": cnt})
                        continue
                if full.is_symlink():
                    try:
                        real = full.resolve()
                    except (OSError, RuntimeError):
                        out_of_scope.append({"path": link_rel(full), "kind": "directory",
                                             "reason": "symlink_loop"})
                        continue
                    if not full.exists():
                        out_of_scope.append({"path": link_rel(full), "kind": "directory",
                                             "reason": "dangling_symlink"})
                        continue
                    if not _within_root(full, root):
                        out_of_scope.append({"path": link_rel(full), "kind": "directory",
                                             "reason": "external_symlink", "target": str(real)})
                        continue
                    if str(real) == dp_real or dp_real.startswith(str(real) + os.sep):
                        out_of_scope.append({"path": link_rel(full), "kind": "directory",
                                             "reason": "symlink_loop"})   # ancestor cycle
                        continue
                    if str(real) in visited_dirs:
                        continue   # cross-link to an already-walked dir: dedup, not a loop
                keep.append(d)
            dirnames[:] = keep
            for fn in sorted(filenames):
                ext = os.path.splitext(fn)[1].lower()
                if ext not in ASSET_EXTS:
                    continue
                ap = Path(dirpath) / fn
                rel_f = rel_of(ap)
                discovered += 1
                if _excluded_by_paths(rel_f, exclude_set):
                    excluded += 1
                    exclusions.append({"path": rel_f, "rule": "exclude_paths",
                                       "reason": "project exclude_paths", "excluded_files": 1})
                    continue
                if ap.is_symlink():
                    try:
                        real = ap.resolve()
                    except (OSError, RuntimeError):
                        out_of_scope.append({"path": link_rel(ap), "kind": "file",
                                             "reason": "symlink_loop"})
                        skipped += 1
                        continue
                    if not ap.exists():
                        out_of_scope.append({"path": link_rel(ap), "kind": "file",
                                             "reason": "dangling_symlink"})
                        skipped += 1
                        continue
                    if not _within_root(ap, root):
                        out_of_scope.append({"path": link_rel(ap), "kind": "file",
                                             "reason": "external_symlink", "target": str(real)})
                        skipped += 1
                        continue
                rp = _rel(ap, root)
                assets.setdefault(rp, str(ap.resolve()))   # dedup by canonical real key
    scan_stats = {
        "discovered_files": discovered,
        "scanned_files": len(assets),
        "excluded_files": excluded,
        "skipped_files": skipped,
    }
    return assets, out_of_scope, scan_stats, exclusions


def discover_tests(cfg, project_root):
    """Per-module test_roots, multi-language. Returns (tests, gaps, missing_roots).

    tests: list of {relpath, abspath, language, module_id}
    gaps:  unsupported test-language capability gaps (never silently ignored)
    missing_roots: configured test_roots that do not exist
    """
    tests, gaps, missing_roots = [], [], []
    seen = set()
    root = Path(project_root).resolve()
    for m in sorted(cfg.modules, key=lambda x: x.module_id):
        if not m.test_roots:
            # B3-C: a module that declares no test_roots is NOT a missing-root
            # finding. Its coverage state (NOT_APPLICABLE for an explicit library
            # capability, UNKNOWN otherwise) is decided by classify_module_coverage.
            continue
        for tr in m.test_roots:
            trp = Path(tr)
            if not trp.is_dir():
                missing_roots.append({"module_id": m.module_id,
                                      "test_root": _rel(tr, root),
                                      "reason": "configured test_root missing"})
                continue
            for dirpath, dirnames, filenames in os.walk(trp):
                dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS)
                for fn in sorted(filenames):
                    ext = os.path.splitext(fn)[1].lower()
                    ap = (Path(dirpath) / fn).resolve()
                    if str(ap) in seen:
                        continue
                    seen.add(str(ap))
                    rp = _rel(ap, root)
                    if ext in TEST_LANG:
                        tests.append({"relpath": rp, "abspath": str(ap),
                                      "language": TEST_LANG[ext], "module_id": m.module_id})
                    elif ext in RESOURCE_EXTS or ext == "":
                        continue  # fixture/resource, not test code
                    else:
                        gaps.append({"file": rp, "module_id": m.module_id,
                                     "extension": ext,
                                     "reason": "unsupported test language"})
    return tests, gaps, missing_roots
