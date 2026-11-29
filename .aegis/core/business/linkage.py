"""Executable-evidence linkage validation (WP-B task item 4, fail-closed).

Important invariants MUST link at least one executable test/verification
evidence path. Rules:

- ``test_paths`` entries that exist and are files with a documentation
  extension do NOT count as executable evidence (DOC_ONLY_EVIDENCE,
  advisory); a test directory that exists does count.
- No executable evidence at all -> MISSING_TEST_EVIDENCE at the
  invariant's severity (blocking by default). A pure-doc invariant can
  never silently PASS.
- A declared code/test path that does not exist is a certain broken link
  -> EVIDENCE_PATH_MISSING at the invariant's severity.
- A path that cannot be probed (OSError) is uncertain -> UNKNOWN_LINKAGE
  (severity unknown, fail-closed).
- Empty ``code_paths`` -> NO_CODE_LINKAGE (advisory): the invariant cannot
  participate in change-impact analysis.

Returns (findings, inspected_files) so the caller can count real I/O.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

from .findings import ADVISORY, UNKNOWN, make_finding
from .registry import Invariant

DOC_EXTENSIONS = frozenset({
    ".md", ".markdown", ".txt", ".rst", ".adoc", ".asciidoc",
    ".html", ".htm", ".pdf", ".doc", ".docx",
})


def check_linkage(
    inv: Invariant,
    project_root: Path,
    registry_relpath: str,
) -> Tuple[List[Dict[str, Any]], Set[Path]]:
    findings: List[Dict[str, Any]] = []
    inspected: Set[Path] = set()
    has_executable_evidence = False

    for label, paths in (("code_paths", inv.code_paths), ("test_paths", inv.test_paths)):
        for rel in paths:
            target = project_root / rel
            try:
                exists = target.exists()
                is_file = target.is_file() if exists else False
                is_dir = target.is_dir() if exists else False
            except OSError as exc:
                findings.append(make_finding(
                    fid=f"{inv.id}:UNKNOWN_LINKAGE:{rel}",
                    severity=UNKNOWN,
                    category="linkage",
                    message=(
                        f"invariant '{inv.id}': {label} entry '{rel}' could not "
                        f"be inspected ({exc}); linkage cannot be verified "
                        "(fail-closed)"
                    ),
                    file=registry_relpath,
                    invariant_id=inv.id,
                    module=inv.module,
                ))
                continue
            if not exists:
                findings.append(make_finding(
                    fid=f"{inv.id}:EVIDENCE_PATH_MISSING:{rel}",
                    severity=inv.severity,
                    category="linkage",
                    message=(
                        f"invariant '{inv.id}': linked {label} entry '{rel}' "
                        "does not exist in the project; the declared "
                        "code/evidence link is broken"
                    ),
                    file=registry_relpath,
                    invariant_id=inv.id,
                    module=inv.module,
                ))
                continue
            if is_file:
                inspected.add(target.resolve())
            if label == "test_paths":
                if is_dir:
                    has_executable_evidence = True
                elif is_file:
                    if target.suffix.lower() in DOC_EXTENSIONS:
                        findings.append(make_finding(
                            fid=f"{inv.id}:DOC_ONLY_EVIDENCE:{rel}",
                            severity=ADVISORY,
                            category="linkage",
                            message=(
                                f"invariant '{inv.id}': evidence path '{rel}' is "
                                "documentation, not executable verification; it "
                                "does not satisfy the executable-evidence "
                                "requirement"
                            ),
                            file=registry_relpath,
                            invariant_id=inv.id,
                            module=inv.module,
                        ))
                    else:
                        has_executable_evidence = True

    if not has_executable_evidence:
        findings.append(make_finding(
            fid=f"{inv.id}:MISSING_TEST_EVIDENCE",
            severity=inv.severity,
            category="linkage",
            message=(
                f"invariant '{inv.id}' links no executable test/verification "
                "evidence (test_paths empty or documentation-only); important "
                "invariants MUST reference executable evidence (fail-closed)"
            ),
            file=registry_relpath,
            invariant_id=inv.id,
            module=inv.module,
        ))
    if not inv.code_paths:
        findings.append(make_finding(
            fid=f"{inv.id}:NO_CODE_LINKAGE",
            severity=ADVISORY,
            category="linkage",
            message=(
                f"invariant '{inv.id}' declares no code_paths; change-impact "
                "analysis cannot anchor it to code"
            ),
            file=registry_relpath,
            invariant_id=inv.id,
            module=inv.module,
        ))
    return findings, inspected
