"""Unified Finding Normalizer (AEGIS P2-E.1, task §10/§11).

One entry point — ``normalize_artifact`` — dispatches to the four checker adapters,
assigns deterministic identity, resolves semantic collisions, and attaches honest
provenance. It does NOT orchestrate cross-checker same-round scanning (that is
P2-E.2 / P2-F, task §11) and it does NOT compute any lifecycle state
(NEW/RESOLVED/... is P2-E.2, task §12).

Provenance honesty (task §11): ``scan_id`` and ``source_commit`` are recorded only
when actually present in the artifact (or explicitly supplied by a caller that
knows them). They are NEVER fabricated. When missing, ``provenance_status`` is
INCOMPLETE. The four current checker artifacts carry neither field, so their
provenance is INCOMPLETE by construction — that is the truthful result.
"""

from __future__ import annotations

import hashlib
from dataclasses import replace
from typing import Any, Callable, Optional

from .adapters import ADAPTERS
from .identity import assign_identity, canonical_json, resolve_collisions, _sha256
from .model import (
    CHECKER_IDS,
    NORM_COLLISION, NORM_ERROR, NORM_OK, NORM_UNKNOWN,
    PROVENANCE_COMPLETE, PROVENANCE_INCOMPLETE,
    FindingProvenance, NormalizationError, NormalizationResult,
)

_ARTIFACT_DIGEST_PREFIX = "aart1:"


def _artifact_digest(artifact: dict) -> str:
    # Provenance fingerprint of the artifact CONTENT (not a finding identity, and
    # not a whole-source-file hash). Deterministic via canonical serialization.
    return _ARTIFACT_DIGEST_PREFIX + hashlib.sha256(
        canonical_json(artifact).encode("utf-8")).hexdigest()


def build_provenance(
    artifact: dict, *, project_id: str, checker_id: str,
    scan_id: Optional[str] = None, source_commit: Optional[str] = None,
) -> FindingProvenance:
    a_scan = artifact.get("scan_id")
    a_commit = artifact.get("source_commit")
    eff_scan = a_scan if a_scan else scan_id          # never invented
    eff_commit = a_commit if a_commit else source_commit  # never invented
    coverage = artifact.get("coverage")
    coverage_complete = artifact.get("coverage_complete")
    if coverage_complete is None and isinstance(coverage, dict):
        coverage_complete = coverage.get("coverage_complete")
    status = PROVENANCE_COMPLETE if (eff_scan and eff_commit) else PROVENANCE_INCOMPLETE
    return FindingProvenance(
        project_id=project_id,
        scan_id=eff_scan,
        source_commit=eff_commit,
        checker_version=artifact.get("version"),
        artifact_digest=_artifact_digest(artifact) if isinstance(artifact, dict) else None,
        artifact_timestamp=artifact.get("timestamp"),
        execution_status=artifact.get("execution_status"),
        coverage_complete=coverage_complete,
        provenance_status=status,
        normalization_status=NORM_OK,
    )


def _result_status(errors, collisions, unknowns) -> str:
    if errors:
        return NORM_ERROR
    if collisions:
        return NORM_COLLISION
    if unknowns:
        return NORM_UNKNOWN
    return NORM_OK


def _error_result(checker_id, project_id, code, detail) -> NormalizationResult:
    prov = FindingProvenance(
        project_id=project_id, scan_id=None, source_commit=None, checker_version=None,
        artifact_digest=None, artifact_timestamp=None, execution_status=None,
        coverage_complete=None, provenance_status=PROVENANCE_INCOMPLETE,
        normalization_status=NORM_ERROR,
    )
    return NormalizationResult(
        checker_id=checker_id, project_id=project_id, findings=(), collisions=(),
        unknowns=(), errors=(NormalizationError(checker_id=checker_id, code=code, detail=detail),),
        provenance=prov, normalization_status=NORM_ERROR,
    )


def normalize_artifact(
    checker_id: str, artifact: Any, *, project_id: str,
    project_root: Optional[str] = None, source_artifact: Optional[str] = None,
    scan_id: Optional[str] = None, source_commit: Optional[str] = None,
    digest: Callable[[str], str] = _sha256,
) -> NormalizationResult:
    """Normalize one checker artifact into canonical findings.

    A malformed (non-dict) artifact or an unknown checker yields a structured
    NORMALIZATION_ERROR result — never a crash, never a silent empty success (§19).
    ``digest`` is the injectable identity hash (default production SHA-256); it is
    forwarded to identity assignment and two-phase collision registration (F-56).
    """
    if checker_id not in ADAPTERS:
        return _error_result(checker_id, project_id, "UNKNOWN_CHECKER",
                             f"no adapter for checker_id={checker_id!r}; expected one of {CHECKER_IDS}")
    if not isinstance(artifact, dict):
        return _error_result(checker_id, project_id, "MALFORMED_ARTIFACT",
                             f"artifact must be a dict, got {type(artifact).__name__}")

    provenance = build_provenance(artifact, project_id=project_id, checker_id=checker_id,
                                  scan_id=scan_id, source_commit=source_commit)
    adapter = ADAPTERS[checker_id]
    drafts, unknowns, errors = adapter(
        artifact, project_id=project_id, project_root=project_root,
        source_artifact=source_artifact, provenance=provenance,
    )
    finalized = [assign_identity(d, digest) for d in drafts]
    resolved, collisions = resolve_collisions(finalized, digest)
    status = _result_status(errors, collisions, unknowns)
    prov = replace(provenance, normalization_status=status)
    resolved = tuple(replace(f, provenance=prov) for f in resolved)
    return NormalizationResult(
        checker_id=checker_id, project_id=project_id,
        findings=resolved, collisions=collisions, unknowns=tuple(unknowns),
        errors=tuple(errors), provenance=prov, normalization_status=status,
    )


def normalize_artifacts(items: list) -> list:
    """Normalize several artifacts independently, returning one result each.

    ``items`` is a list of kwargs dicts for ``normalize_artifact`` (must include
    ``checker_id``, ``artifact``, ``project_id``). This is a convenience batch, NOT
    a same-round scan orchestrator: no ordering, gating or cross-checker compare is
    performed here (task §11 leaves that to P2-E.2 / P2-F).
    """
    return [normalize_artifact(**item) for item in items]
