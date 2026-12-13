"""Produce a standalone, passive snapshot from the run history display projection."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from ..models import ProjectConfig
from ..storage import atomic_write_text
from .history import history
from .runtime_paths import validate_report_path


def render_dashboard(configs: Sequence[ProjectConfig], out: Path, *, include_archived: bool = False,
                     title: str = "工程质量总览") -> int:
    if out.suffix.lower() != ".html" or out.is_symlink():
        raise ValueError("choose a regular .html output path")
    data = {"projects": [], "runs": [], "invalid": 0, "title": title,
            "generated": datetime.now(timezone.utc).isoformat(), "archived": include_archived}
    for config in configs:
        validate_report_path(config, out)
        snapshot = history(config, include_archived=include_archived)
        data["projects"].append(config.project_id)
        data["runs"].extend(snapshot["runs"])
        data["invalid"] += snapshot["invalid"]
    data["runs"].sort(key=lambda row: (row["generated_at"], row["run_id"]), reverse=True)
    encoded = json.dumps(data, ensure_ascii=True, separators=(",", ":")).replace("<", r"\u003c")
    template = Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")
    atomic_write_text(out, template.replace("__SNAPSHOT__", encoded))
    return len(data["runs"])
