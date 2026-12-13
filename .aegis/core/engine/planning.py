"""Read-only scheduling decisions. No child processes or evidence writes here."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from .coverage import CHECKER_SCOPE_SUFFIXES, primary_applicable_paths
from .registry import CheckerRegistry, CheckerSpec, is_adopted
from .result import GateState


@dataclass(frozen=True)
class CheckerPlan:
    spec: CheckerSpec
    adopted: bool
    action: str = "RUN"
    reason: Optional[str] = None

    @property
    def effective_required(self) -> bool:
        return self.spec.required or self.adopted

    @property
    def applicable(self) -> bool:
        return self.reason not in ("NOT_APPLICABLE", "EMPTY_SOURCE_SCOPE", "NOT_ADOPTED")

    def to_dict(self) -> dict:
        return {
            "checker_id": self.spec.checker_id, "description": self.spec.description,
            "required": self.spec.required, "adopted": self.adopted,
            "effective_required": self.effective_required, "applicable": self.applicable,
            "action": self.action, "reason": self.reason,
        }


def scope_skip_reason(spec: CheckerSpec, technology: Mapping[str, Any],
                      manifest: Optional[dict]) -> Optional[str]:
    """Recomputable from trusted inputs, independent of the checker's claims."""
    if not spec.applicable(technology):
        return "NOT_APPLICABLE"
    if (spec.scan_checker and spec.checker_id in CHECKER_SCOPE_SUFFIXES
            and isinstance(manifest, dict) and isinstance(manifest.get("files"), list)
            and not primary_applicable_paths(spec.checker_id, manifest)):
        return "EMPTY_SOURCE_SCOPE"
    return None


def plan_checker(spec: CheckerSpec, scripts_dir: Path, project_root: Path,
                 technology: Mapping[str, Any], adopted_domains: Optional[Sequence[str]],
                 manifest: Optional[dict]) -> CheckerPlan:
    adopted = is_adopted(spec, project_root, adopted_domains)
    skip = scope_skip_reason(spec, technology, manifest)
    if skip:
        return CheckerPlan(spec, adopted, GateState.SKIPPED, skip)
    if spec.adopted_registry_relpath:
        if not adopted and not spec.required:
            return CheckerPlan(spec, False, GateState.SKIPPED, "NOT_ADOPTED")
        if not (project_root / spec.adopted_registry_relpath).is_file():
            return CheckerPlan(spec, adopted, GateState.BLOCKED, "ADOPTED_REGISTRY_MISSING")
    if not (scripts_dir / spec.script).is_file():
        action = GateState.BLOCKED if spec.required or adopted else GateState.SKIPPED
        return CheckerPlan(spec, adopted, action, "TOOL_MISSING")
    return CheckerPlan(spec, adopted)


def plan_checkers(registry: CheckerRegistry, scripts_dir: Path, project_root: Path,
                  technology: Mapping[str, Any], *, only: Optional[Sequence[str]] = None,
                  adopted_domains: Optional[Sequence[str]] = None,
                  manifest: Optional[dict] = None) -> tuple[CheckerPlan, ...]:
    """Preserve registry order. Unknown requests and adoptions always block."""
    plans = [
        plan_checker(spec, scripts_dir, project_root, technology, adopted_domains, manifest)
        for spec in registry.all() if only is None or spec.checker_id in only
    ]
    for cid in dict.fromkeys([*(only or ()), *(adopted_domains or ())]):
        if registry.get(cid) is None:
            plans.append(CheckerPlan(CheckerSpec(cid, ""), cid in (adopted_domains or ()),
                                     GateState.BLOCKED, "UNKNOWN_CHECKER"))
    return tuple(plans)
