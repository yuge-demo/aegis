"""Dependency rules for the execution engine. Check actual modules and import paths."""
import ast
import graphlib
import unittest
from importlib.util import resolve_name
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class EngineDependencies(unittest.TestCase):
    def test_engine_import_graph_is_acyclic_and_independent_of_cli(self):
        files = {f"core.engine.{path.stem}": path
                 for path in (ROOT / "core/engine").glob("*.py") if path.stem != "__init__"}
        self.assertIn("core.engine.run", files)
        graph = {}
        for module, path in files.items():
            edges = set()
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.ImportFrom):
                    base = resolve_name("." * node.level + (node.module or ""), "core.engine")
                    edges.add(base)
                    edges.update(f"{base}.{name.name}" for name in node.names)
                if isinstance(node, ast.Import):
                    edges.update(name.name for name in node.names)
                if isinstance(node, ast.Attribute):
                    self.assertNotEqual(node.attr, "spec_from_file_location",
                                        f"{module} dynamically loads executable code")
            self.assertFalse(any(name == "scripts" or name.startswith("scripts.") for name in edges), module)
            graph[module] = edges.intersection(files)
        self.assertEqual(set(graphlib.TopologicalSorter(graph).static_order()), set(files))
