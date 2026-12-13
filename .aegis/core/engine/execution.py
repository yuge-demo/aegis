"""Run the checker set between independently verified source snapshots."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ..errors import Category, Code, ConfigIssue, ConfigValidationError
from ..finding.model import CHECKER_IDS
from ..loader import load_config_or_raise
from ..models import ProjectConfig
from .artifact import new_run_id
from .change_evidence import build_trusted_change_evidence, git_provenance
from .registry import CheckerRegistry
from .result import CheckerOutcome
from .scheduler import schedule_checkers
from .source_pipeline import SourceGateOutcome, begin_source_scan, finalize_source_scan


@dataclass(frozen=True)
class ScanExecution:
    run_id: str
    outcomes: tuple[CheckerOutcome, ...]
    source_gate: SourceGateOutcome
    manifest: Optional[dict]
    trusted_pr: dict
    source_before: Optional[tuple[str, str]]


def execute_checks(config: ProjectConfig, registry: CheckerRegistry, scripts_dir: Path, *,
                   only: Optional[list[str]], timeout: int, run_id: Optional[str] = None,
                   jobs: int = 1, cache_dir: Optional[Path] = None) -> ScanExecution:
    """Use one PR identity for scheduler binding, source verification and risk assessment."""
    run_id = run_id or new_run_id()
    trusted_pr = build_trusted_change_evidence(config.project_root)
    manifest = begin_source_scan(config)
    source = None
    before = None
    if manifest is not None:
        source = {
            "manifest": manifest, "source_root": config.source_root,
            "source_commit_sha": trusted_pr.get("head_sha") or "",
            **{k: trusted_pr.get(k) or "" for k in
               ("trusted_core_sha", "pr_number", "repository_id", "base_sha")},
        }
        before = (source["source_commit_sha"], manifest.get("manifest_digest") or "")
    elif any(s.checker_id in CHECKER_IDS and (only is None or s.checker_id in only)
             for s in registry.all()):
        before = git_provenance(config.project_root, config.artifact_root)
    outcomes = schedule_checkers(
        registry, scripts_dir, config.project_root, config.technology, mode="ci",
        timeout=timeout, only=only, run_id=run_id, project_id=config.project_id,
        adopted_domains=config.governance.adopted_domains, source_context=source,
        config_path=config.config_file, project_config=config, jobs=jobs, cache_dir=cache_dir)
    # Child processes reopen the config. Refuse a run if the resolved settings
    # changed, before any comparison, proposal or approval consumption can occur.
    if load_config_or_raise(config.config_file) != config:
        raise ConfigValidationError((ConfigIssue(
            Category.ENVIRONMENT, Code.CONFIG_CHANGED_DURING_SCAN, "$",
            "project settings changed during checker execution, rerun with stable input"),))
    source_gate = finalize_source_scan(config, run_id, outcomes, manifest, trusted_pr=trusted_pr)
    if source_gate.active and not source_gate.pre_post_consistent:
        before = ("", "")
    return ScanExecution(run_id, tuple(outcomes), source_gate, manifest, trusted_pr, before)
