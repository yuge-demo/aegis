"""Local fan-out over validated repositories. No process-global environment switching."""
from __future__ import annotations

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ..errors import ConfigValidationError
from ..health_cache import private_directory
from ..loader import load_config_or_raise, load_yaml_file
from ..models import ProjectConfig
from .change_evidence import load_trusted_pr_context
from .planning import plan_checkers
from .registry import full_registry
from .result import CheckerOutcome, GateState, aggregate_gate
from .run import run_governance
from .source_pipeline import begin_source_scan

_LOG = logging.getLogger(__name__)


def load_workspace(path: Path) -> tuple[ProjectConfig, ...]:
    if os.environ.get("AEGIS_SOURCE_ROOT") or load_trusted_pr_context():
        raise ValueError("PR identity and source root are scoped to a single project")
    data = load_yaml_file(path)
    if (not isinstance(data, dict) or set(data) != {"schema_version", "projects"}
            or type(data["schema_version"]) is not int or data["schema_version"] != 1
            or not isinstance(data["projects"], list) or not data["projects"]):
        raise ValueError("expected schema_version 1 and a nonempty projects list")
    configs = []
    roots, ids = set(), set()
    for entry in data["projects"]:
        if not isinstance(entry, str) or not entry.strip():
            raise ValueError("project entries must be config file paths")
        config = load_config_or_raise((path.resolve().parent / entry).resolve())
        root = config.project_root.resolve()
        if config.project_id.casefold() in ids or any(
                root.is_relative_to(other) or other.is_relative_to(root) for other in roots):
            raise ValueError("duplicate project ID or overlapping project roots")
        ids.add(config.project_id.casefold())
        roots.add(root)
        configs.append(config)
    return tuple(configs)


def preview(config: ProjectConfig):
    return plan_checkers(full_registry(), Path(__file__).resolve().parents[2] / "scripts",
                         config.project_root, config.technology,
                         adopted_domains=config.governance.adopted_domains,
                         manifest=begin_source_scan(config))


def workspace_report(path: Path, action: str, *, project_jobs: int = 1, jobs: int = 1,
                     mode: str = "full", cache_dir: Path | None = None) -> dict:
    configs = load_workspace(path)
    if action == "status":
        return {"projects": [{"project_id": c.project_id, "checkers": [p.to_dict() for p in preview(c)]}
                             for c in configs], "exit_code": 0}
    if (action != "run" or mode not in ("full", "incremental") or not 1 <= project_jobs <= 8
            or not 1 <= jobs <= 16 or project_jobs * jobs > 16):
        raise ValueError("use 1-8 project workers and at most 16 checker workers in total")
    if cache_dir:
        if mode != "incremental":
            raise ValueError("cache requires incremental mode")
        for config in configs:
            cache_dir = private_directory(cache_dir, config.project_root)

    def scan(config: ProjectConfig) -> dict:
        try:
            r = run_governance(config.config_file, mode=mode, jobs=jobs, cache_dir=cache_dir,
                               expected_config=config)
        except (ConfigValidationError, OSError, ValueError, RuntimeError) as exc:
            _LOG.error("Project %s blocked (%s)", config.project_id, type(exc).__name__)
            return {"project_id": config.project_id, "overall": GateState.BLOCKED,
                    "exit_code": 3, "error": type(exc).__name__}
        return {"project_id": r.project_id, "run_id": r.run_id, "overall": r.overall,
                "exit_code": r.exit_code, "risk_tier": r.risk_tier,
                "coverage": r.evidence["coverage"], "cache": r.evidence.get("cache"),
                "development_trace": r.evidence.get("development_trace"),
                "checkers": [{"checker_id": o.checker_id, "state": o.state, "reason": o.reason}
                             for o in r.outcomes]}

    with ThreadPoolExecutor(max_workers=project_jobs, thread_name_prefix="project") as pool:
        projects = list(pool.map(scan, configs))
    overall = aggregate_gate([CheckerOutcome(p["project_id"], p["overall"],
                                              applicable=p["overall"] != GateState.SKIPPED) for p in projects])
    exit_code = max(p["exit_code"] for p in projects if p["overall"] == overall)
    return {"projects": projects, "overall": overall, "exit_code": exit_code}
