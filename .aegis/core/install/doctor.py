"""AEGIS environment doctor (WP-I).

Reports OK / MISSING per item and NEVER raises: every probe is individually
guarded, and a probe that errors is reported as MISSING with the error detail
(fail-closed reporting — an unexecuted check is never OK).

Required items: python >= 3.10, PyYAML, git, AEGIS schema + templates present.
Optional items: gitleaks, maven (mvn), node — missing optionals do not fail
the doctor exit code; they are reported so adopters know what is unavailable.

Presence probes only (shutil.which / importlib / stat). No tool is executed,
no config content is evaluated — consistent with the core loader contract.
"""

from __future__ import annotations

import importlib.util
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List

AEGIS_ROOT = Path(__file__).resolve().parents[2]

_MIN_PYTHON = (3, 10)

# Optional tools: (item name, executable names tried in order).
_OPTIONAL_TOOLS = (
    ("gitleaks", ("gitleaks",)),
    ("maven", ("mvn",)),
    ("node", ("node",)),
)


def _item(name: str, required: bool, status: str, detail: str) -> Dict[str, Any]:
    return {"item": name, "required": required, "status": status, "detail": detail}


def _probe(name: str, required: bool, fn) -> Dict[str, Any]:
    """Run one probe; any exception becomes MISSING with detail (never crash)."""
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 — doctor must never crash
        return _item(name, required, "MISSING", f"probe error: {exc}")


def _python_probe() -> Dict[str, Any]:
    version = ".".join(str(p) for p in sys.version_info[:3])
    if sys.version_info[:2] >= _MIN_PYTHON:
        return _item("python", True, "OK", f"Python {version} (>= 3.10)")
    return _item("python", True, "MISSING",
                 f"Python {version} is below the required 3.10")


def _pyyaml_probe() -> Dict[str, Any]:
    if importlib.util.find_spec("yaml") is None:
        return _item("pyyaml", True, "MISSING",
                     "PyYAML not importable (install pyyaml)")
    import yaml  # find_spec succeeded; import is safe here
    return _item("pyyaml", True, "OK", f"PyYAML {yaml.__version__}")


def _which_probe(name: str, required: bool, executables) -> Dict[str, Any]:
    for exe in executables:
        path = shutil.which(exe)
        if path:
            return _item(name, required, "OK", path)
    return _item(name, required, "MISSING",
                 f"none of {', '.join(executables)} found on PATH")


def _file_probe(name: str, path: Path) -> Dict[str, Any]:
    if path.is_file():
        return _item(name, True, "OK", str(path))
    return _item(name, True, "MISSING", f"missing: {path}")


def doctor() -> Dict[str, Any]:
    """Run all environment probes. Returns {"ok", "items": [...]}.

    ``ok`` is True only when EVERY required item is OK. Optional items never
    influence ``ok``. This function never raises.
    """
    items: List[Dict[str, Any]] = [
        _probe("python", True, _python_probe),
        _probe("pyyaml", True, _pyyaml_probe),
        _probe("git", True, lambda: _which_probe("git", True, ("git",))),
        _probe("aegis-schema", True, lambda: _file_probe(
            "aegis-schema", AEGIS_ROOT / "schema" / "aegis-project.schema.yaml")),
        _probe("aegis-templates", True, lambda: _file_probe(
            "aegis-templates",
            AEGIS_ROOT / "templates" / "aegis-project.template.yaml")),
    ]
    for name, exes in _OPTIONAL_TOOLS:
        items.append(_probe(name, False,
                            lambda n=name, e=exes: _which_probe(n, False, e)))
    ok = all(i["status"] == "OK" for i in items if i["required"])
    return {"ok": ok, "items": items}