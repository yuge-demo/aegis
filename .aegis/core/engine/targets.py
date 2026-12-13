"""Reconstruct the paths each built-in checker must report, before it runs."""
from __future__ import annotations

from pathlib import Path

from ..asset_scope import discover_assets, discover_tests
from ..health_scope import EXTENSIONS, is_generated, _module_languages
from ..mapper_scope import _discover_resource_mappers, _is_mapper_xml, declared_xml
from ..models import ProjectConfig


def declared_mappers(config: ProjectConfig) -> set[Path]:
    return {f.resolve() for m in config.modules if m.kind == "java" for folder in m.mapper_roots
            for f in declared_xml(Path(str(folder).removesuffix("?")), config.scan_root)}


def mapper_targets(config: ProjectConfig) -> set[Path]:
    modules = [m for m in config.modules if m.kind == "java"]
    declared = declared_mappers(config)
    other = _discover_resource_mappers(modules, config.scan_root) - declared
    root = config.scan_root.resolve()
    return declared | {f for f in other if f.is_relative_to(root) and _is_mapper_xml(f)}


def expected_paths(config: ProjectConfig, selected: set[str]) -> dict[str, set[str]]:
    root = config.scan_root.resolve()
    targets = {}

    def relative(path: Path) -> str:
        return path.resolve().relative_to(root).as_posix()

    if "asset" in selected:
        settings = config.governance.checker_settings.get("asset", {})
        assets, _, _, _ = discover_assets(root, config, settings)
        tests, _, _ = discover_tests(config, root)
        targets["asset"] = set(assets) | {t["relpath"] for t in tests}
    if "mapper" in selected:
        targets["mapper"] = {relative(f) for f in mapper_targets(config)}
    for name in selected.intersection({"arch", "health"}):
        targets[name] = set()
    if selected.intersection({"arch", "health"}):
        for module in config.modules:
            langs, _ = _module_languages(module, config.technology)
            extensions = set().union(*(EXTENSIONS[l] for l in langs))
            for folder in module.source_roots:
                for f in folder.rglob("*"):
                    if not f.is_file():
                        continue
                    if "arch" in targets and module.kind == "java" and f.suffix == ".java":
                        targets["arch"].add(relative(f))
                    if "health" in targets and f.suffix.lower() in extensions and not is_generated(f, config.scan_root):
                        targets["health"].add(relative(f))
    return targets


def audit_paths(expected: set[str], report: dict) -> dict:
    paths = report.get("scanned_paths")
    count = report.get("scanned_count")
    valid = isinstance(paths, list) and all(isinstance(p, str) for p in paths)
    actual = set(paths) if valid else set()
    unique = valid and len(paths) == len(actual)
    missing = expected - actual
    return {
        "expected": len(expected), "covered": len(expected & actual),
        "missing": len(missing), "unexpected": len(actual - expected),
        "missing_paths": sorted(missing)[:50],
        "complete": unique and type(count) is int and count == len(actual) and expected == actual,
    }
