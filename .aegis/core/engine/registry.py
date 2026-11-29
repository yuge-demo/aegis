"""Declarative checker registry (WP-H §1/§3/§4).

Single authority for "which governance checkers exist, how they are invoked,
when they apply, and whether they are required". The scheduler consumes these
descriptors; adding a domain checker is a registry entry + a script, not a
hard-coded branch in the orchestrator. This is what distinguishes a unified
engine from a shell script that lists commands.

Applicability is declarative (a technology gate), evaluated against the resolved
ProjectConfig — never against the executing agent's preference.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional


@dataclass(frozen=True)
class CheckerSpec:
    checker_id: str
    script: str                      # filename under .aegis/scripts
    args: tuple = ()
    required: bool = True
    # technology key whose `enabled` flag gates applicability (None = always).
    requires_technology: Optional[str] = None
    # scan-type checkers must not PASS on a zero-file scan (WP-H fail-closed).
    scan_checker: bool = False
    artifact_relpath: Optional[str] = None
    description: str = ""

    def applicable(self, technology: Dict[str, Any]) -> bool:
        if self.requires_technology is None:
            return True
        tech = technology.get(self.requires_technology) or {}
        if isinstance(tech, dict):
            return bool(tech.get("enabled", False))
        return bool(tech)


class CheckerRegistry:
    """Ordered, deduplicated collection of CheckerSpec (insertion order kept)."""

    def __init__(self, specs: Optional[List[CheckerSpec]] = None):
        self._specs: Dict[str, CheckerSpec] = {}
        for s in specs or []:
            self.register(s)

    def register(self, spec: CheckerSpec) -> None:
        if spec.checker_id in self._specs:
            raise ValueError(f"duplicate checker_id: {spec.checker_id}")
        self._specs[spec.checker_id] = spec

    def get(self, checker_id: str) -> Optional[CheckerSpec]:
        return self._specs.get(checker_id)

    def all(self) -> List[CheckerSpec]:
        return list(self._specs.values())

    def applicable(self, technology: Dict[str, Any]) -> List[CheckerSpec]:
        return [s for s in self._specs.values() if s.applicable(technology)]

    def __len__(self) -> int:
        return len(self._specs)


def default_registry() -> CheckerRegistry:
    """The built-in governance checkers shipped with AEGIS v1.1.

    Domain checkers (business/contract/quality/debt/security) register here as
    they land; each is a standalone script reading its own registry YAML, so
    domains stay isolated (no shared-schema coupling).
    """
    specs = [
        CheckerSpec("arch", "arch-check.py", required=True,
                    requires_technology="java", scan_checker=True,
                    artifact_relpath=".aegis/assessments/architecture/arch-scan.json",
                    description="Module dependency / data ownership (ARCH-001/002/003)"),
        CheckerSpec("mapper", "mapper-check.py", args=("scan",), required=True,
                    requires_technology="mybatis", scan_checker=True,
                    artifact_relpath=".aegis/assessments/architecture/p3c-scan.json",
                    description="MyBatis XML structural + table-ownership scan"),
        CheckerSpec("asset", "asset-check.py", args=("scan",), required=True,
                    scan_checker=True,
                    artifact_relpath=".aegis/assessments/assets/asset-scan.json",
                    description="Test/SQL asset integrity & reference resolution"),
        CheckerSpec("health", "health-check.py", args=("scan", "--json"), required=False,
                    scan_checker=True,
                    artifact_relpath=".aegis/assessments/health/health-scan.json",
                    description="Code complexity / health tiering"),
    ]
    return CheckerRegistry(specs)


# Opt-in domain checkers (WP-A/B/C/D/E/F/G). Each reads its OWN registry YAML
# under <project>/.aegis/governance/registries/ and is required=False: a project
# that has not adopted a domain gets SKIPPED (NOT_ADOPTED), never a false PASS.
# They share the unified invocation contract (positional `scan` + --config,
# appended by the scheduler) and the artifact execution_status semantics, so the
# scheduler/classifier need no domain-specific branches (EQ-05 single authority).
DOMAIN_SPECS = [
    CheckerSpec("arch_role", "arch-role-check.py", args=("scan",), required=False,
                artifact_relpath=".aegis/assessments/architecture/architecture-scan.json",
                description="Module role model / dependency direction / drift (ARCH-001/002)"),
    CheckerSpec("business", "business-check.py", args=("scan",), required=False,
                artifact_relpath=".aegis/assessments/business/business-scan.json",
                description="Business invariant registry / state machine / ownership (WP-B)"),
    CheckerSpec("contract", "contract-check.py", args=("scan",), required=False,
                artifact_relpath=".aegis/assessments/contract/contract-scan.json",
                description="Interface & contract breaking-change / consumer impact (WP-C)"),
    CheckerSpec("quality", "quality-check.py", args=("scan",), required=False,
                artifact_relpath=".aegis/assessments/quality/quality-scan.json",
                description="Change coupling / hotspots / quality trend (WP-D)"),
    CheckerSpec("debt", "debt-check.py", args=("scan",), required=False,
                artifact_relpath=".aegis/assessments/debt/debt-scan.json",
                description="Technical-debt lifecycle / reintroduction / exceptions (WP-E)"),
    CheckerSpec("security", "security-check.py", args=("scan",), required=False,
                artifact_relpath=".aegis/assessments/security/security-scan.json",
                description="Secrets / generic advisories / migration risk (WP-F)"),
    CheckerSpec("behavior", "exception-check.py", args=("scan",), required=False,
                artifact_relpath=".aegis/assessments/behavior/exception-scan.json",
                description="Exception lifecycle / AI self-approval guard (WP-G)"),
]


def full_registry() -> CheckerRegistry:
    """Core checkers + all opt-in domain checkers — the unified `aegis run` set.

    default_registry() stays the stable core-four contract; full_registry() is
    what the unified entry point schedules so every governance domain runs through
    one gate. Domains are opt-in (absent registry -> SKIPPED), so adopting AEGIS
    incrementally never produces false failures.
    """
    return CheckerRegistry(default_registry().all() + list(DOMAIN_SPECS))