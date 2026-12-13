"""Shared discovery for mapper XML outside explicitly declared roots."""
import logging
from pathlib import Path
import xml.etree.ElementTree as ET


def declared_xml(folder: Path, project_root: Path):
    for path in folder.rglob("*.xml"):
        if path.is_file() and not {"target", "build"}.intersection(path.relative_to(project_root).parts):
            yield path


def _discover_resource_mappers(java_modules, project_root):
    """Candidate production-resource XML under each java module's Maven
    src/main/resources (excludes target/build/test). Uses the existing
    module_path + Maven convention — no schema expansion (task §4)."""
    cands = set()
    for m in java_modules:
        res = Path(m.module_path) / "src" / "main" / "resources"
        if not res.is_dir():
            continue
        for x in declared_xml(res, project_root):
            if {"test", "tests"}.intersection(x.relative_to(project_root).parts):
                continue
            cands.add(x.resolve())
    return cands


def _is_mapper_xml(path):
    """True only for a MyBatis <mapper> root document — ordinary XML (spring
    config, etc.) is never mistaken for a Mapper (task §4)."""
    try:
        root = ET.parse(str(path)).getroot()
    except (ET.ParseError, OSError) as exc:
        logging.getLogger(__name__).warning(
            "Cannot classify XML outside declared mapper roots (%s), skipping candidate", type(exc).__name__)
        return False
    return isinstance(root.tag, str) and root.tag.lower() == "mapper"
