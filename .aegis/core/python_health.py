"""Source-only health signals for Python. No import, eval or project execution."""
from __future__ import annotations

import ast
from pathlib import Path


class _Branches(ast.NodeVisitor):
    """Count choices in one function, excluding definitions with their own scope."""

    def __init__(self):
        self.count = 1

    def generic_visit(self, node):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            return
        if isinstance(node, (ast.If, ast.IfExp, ast.For, ast.AsyncFor, ast.While, ast.ExceptHandler)):
            self.count += 1
        elif isinstance(node, ast.BoolOp):
            self.count += len(node.values) - 1
        elif isinstance(node, ast.comprehension):
            self.count += 1 + len(node.ifs)
        elif isinstance(node, ast.Match):
            self.count += max(0, len(node.cases) - 1)
        super().generic_visit(node)


def analyze_python(file: Path, root: Path, content: bytes | None = None) -> dict:
    data = file.read_bytes() if content is None else content
    tree = ast.parse(data, filename=file.name)
    loc = len(data.splitlines())
    functions = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    max_length = max_params = complexity = 0
    observations = []

    def review(signal: str, value: int, threshold: int, line: int):
        if value > threshold:
            observations.append({"signal": signal, "value": value, "line": line,
                                 "detail": f"{signal} exceeds {threshold}"})

    review("file_lines", loc, 800, 1)
    for fn in functions:
        args = fn.args
        parameters = (len(args.posonlyargs) + len(args.args) + len(args.kwonlyargs)
                      + int(bool(args.vararg)) + int(bool(args.kwarg)))
        length = (fn.end_lineno or fn.lineno) - fn.lineno + 1
        branches = _Branches()
        for stmt in fn.body:
            branches.visit(stmt)
        max_length = max(max_length, length)
        max_params = max(max_params, parameters)
        complexity = max(complexity, branches.count)
        review("function_lines", length, 100, fn.lineno)
        review("complexity", branches.count, 15, fn.lineno)
        review("parameters", parameters, 5, fn.lineno)
    return {
        "file": file.resolve().relative_to(root.resolve()).as_posix(), "type": "python",
        "loc": loc, "function_count": len(functions), "max_function_lines": max_length,
        "max_parameters": max_params, "complexity": complexity, "observations": observations,
        "tier": "REVIEW" if observations else "INFO", "score": len(observations),
    }
