"""Four checker adapters behind a unified normalizer (AEGIS P2-E.1, task §2/§10).

Each adapter consumes the REAL persisted artifact structure of its checker (the
full report written by ``write_artifact`` — not the compact ``gate_stdout``) and
produces ``CanonicalFinding`` drafts. The adapters were written against empirically
captured artifacts, not field summaries:

  arch    .aegis/assessments/architecture/phase2.1-scan.json
          findings[]: rule/source_module/target_module/file/line/target_type/
                      target_class_fqn/dependency_type/operation/classification/
                      reason/status/detail  (NO ``evidence`` key)
          structure_findings[]: code/severity/detail
  mapper  .aegis/assessments/architecture/p3c-scan.json
          findings[]: rule_id/rule/source_module/target_module/table/operation/
                      classification/file/line/sql_id/evidence/exception_status
          structure_findings[]: rule/classification(STRUCTURE)/detail/file
  health  .aegis/assessments/architecture/phase4-health-gate.json
          findings[]: file/module_id/language/type/loc/method_count/score/tier/
                      severity/baseline_status/signals{...}/findings[](obs)
          (NO rule_id — never invent an EQ/UER number; NO scan_id/source_commit)
  asset   .aegis/assessments/architecture/phase3-asset-gate.json
          missing_fixtures[] / deletion_impacts[] / seed_uniqueness_issues[] /
          ddl_idempotency_issues[] / wildcard_consumers[] / ambiguous_references[]
          (seed_issues / ddl_issues are aliases of the *_issues collections —
           asset-check.py:1169 — and are NOT re-normalized to avoid double count)

Hard rules (task §10): the four checkers and their artifacts are never modified;
no RuoYi / business-module / fixed-directory dependency; unknown extension fields
are preserved (``raw`` + ``extensions``); an unrecognized finding yields a
NORMALIZATION_UNKNOWN record (never a silent drop); a missing required field is a
structured error, not a silent skip.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any, Mapping, Optional

from ..models import thaw
from . import evidence as ev
from .identity import build_logical_key, canonical_json, normalize_rel_path
from .model import (
    CHECKER_ARCH, CHECKER_MAPPER, CHECKER_HEALTH, CHECKER_ASSET,
    EVIDENCE_UNKNOWN,
    QUALITY_AMBIGUOUS, QUALITY_DERIVED, QUALITY_EXACT, QUALITY_UNKNOWN,
    NORM_OK, NORM_UNKNOWN,
    CanonicalFinding, FindingClassification, FindingEvidence, FindingIdentity,
    FindingLocation, FindingProvenance, NormalizationError, UnknownRecord,
    freeze_mapping,
)


def _drop_none(d: dict) -> dict:
    return {k: v for k, v in d.items() if v is not None}


def _extensions(raw: dict, mapped: tuple) -> dict:
    return {k: v for k, v in raw.items() if k not in mapped}


def _draft(
    *, checker_id: str, project_id: str, provenance: FindingProvenance,
    rule_id: Optional[str], finding_kind: str, classification: Optional[str],
    severity: Optional[str], module_id: Optional[str], target_module: Optional[str],
    operation: Optional[str], tier: Optional[str], source_code: Optional[str],
    file: Optional[str], language: Optional[str], symbol: Optional[str],
    method: Optional[str], sql_id: Optional[str], line: Optional[int],
    column: Optional[int], resource_path: Optional[str], semantic_anchor: dict,
    target_entity: Optional[str], quality: str, derivation_basis: Optional[str],
    evidence: Any, source_finding_id: Optional[str], source_artifact: Optional[str],
    raw: dict, mapped: tuple,
) -> CanonicalFinding:
    logical_key = build_logical_key(
        project_id=project_id, checker_id=checker_id, rule_id=rule_id,
        finding_kind=finding_kind, module_id=module_id, resource_path=resource_path,
        semantic_anchor=semantic_anchor, target_entity=target_entity, operation=operation,
    )
    norm_evidence = ev.normalize_evidence(evidence)
    ev_status = ev.evidence_status_for(norm_evidence)
    identity = FindingIdentity(
        finding_id=None,                       # finalized by identity.assign_identity
        identity_version=logical_key["identity_version"],
        identity_quality=quality,
        logical_key=logical_key,
        checker_id=checker_id,
        project_id=project_id,
        derivation_basis=derivation_basis,
    )
    return CanonicalFinding(
        identity=identity,
        classification=FindingClassification(
            rule_id=rule_id, finding_kind=finding_kind, classification=classification,
            severity=severity, module_id=module_id, target_module=target_module,
            operation=operation, tier=tier, source_code=source_code,
        ),
        location=FindingLocation(
            file=file, language=language, symbol=symbol, method=method,
            sql_id=sql_id, line=line, column=column,
        ),
        evidence=FindingEvidence(
            evidence_digest=ev.evidence_digest(norm_evidence),
            evidence_status=ev_status,
            evidence=freeze_mapping(norm_evidence) if isinstance(norm_evidence, dict) else norm_evidence,
            source_finding_id=source_finding_id,
            source_artifact=source_artifact,
        ),
        provenance=provenance,
        relocation_fingerprint=None,           # finalized by identity.assign_identity
        raw=freeze_mapping(raw),
        extensions=freeze_mapping(_extensions(raw, mapped)),
    )


def _unknown(checker_id, project_id, reason, raw, source_code=None) -> UnknownRecord:
    return UnknownRecord(checker_id=checker_id, project_id=project_id, reason=reason,
                         source_code=source_code, raw=freeze_mapping(raw if isinstance(raw, dict) else {"value": raw}))


# ---------------------------------------------------------------------------
# Architecture
# ---------------------------------------------------------------------------
_ARCH_DEP_MAPPED = (
    "rule", "source_module", "target_module", "file", "line", "target_type",
    "target_class_fqn", "dependency_type", "operation", "classification",
    "reason", "status", "detail", "table", "namespace", "namespace_module",
)
_ARCH_STRUCT_MAPPED = ("code", "severity", "detail", "file")


# Frozen checker prose formats that expose a stable module subject (arch-check.py).
_STRUCT_MODULE_RE = {
    "MODULE_EMPTY": re.compile(r"^java module (\S+) has no"),
    "UNDECLARED_MAVEN_MODULE": re.compile(r"^Maven leaf (\S+) \("),
}


def _structure_module_id(code: Optional[str], detail: Any) -> Optional[str]:
    """Extract a structured module subject from a structure finding's detail.

    Only the frozen checker formats above are parsed; for every other structure
    code the ``detail`` prose itself remains the semantic discriminator (it is
    still part of the anchor), so unknown codes never silently collide.
    """
    if not isinstance(code, str) or not isinstance(detail, str):
        return None
    rx = _STRUCT_MODULE_RE.get(code)
    if rx is None:
        return None
    m = rx.search(detail)
    return m.group(1) if m else None


def _aggregate_xml_dependencies(xml_drafts):
    """Collapse over-emitted XML SQL dependency observations (B1/F2).

    arch-check.scan_mapper_xmls emits one finding per SQL table reference, so a
    single cross-module dependency realized by N SQL statements arrives as N
    drafts sharing one logical_key. They are ONE semantic finding observed N
    times (not N distinct violations), so they collapse to a single finding whose
    afid1 is unchanged. Every occurrence's display evidence (line/detail/operation/
    classification and full raw payload) is preserved under ``sql_occurrences`` so
    nothing is lost. Deterministic and order-independent: the representative is the
    member with the smallest canonical raw signature; occurrences are sorted.
    Single-occurrence groups pass through byte-identical (no aggregation).
    """
    if not xml_drafts:
        return []
    by_key = {}
    for d in xml_drafts:
        by_key.setdefault(canonical_json(d.identity.logical_key), []).append(d)
    out = []
    for key in sorted(by_key):
        members = sorted(by_key[key], key=lambda d: canonical_json(d.raw))
        rep = members[0]
        if len(members) > 1:
            occurrences = sorted(
                (_drop_none({
                    "line": m.location.line,
                    "detail": thaw(m.evidence.evidence).get("detail")
                    if isinstance(m.evidence.evidence, Mapping) else None,
                    "operation": m.classification.operation,
                    "classification": m.classification.classification,
                    "raw": thaw(m.raw),
                }) for m in members),
                key=canonical_json)
            base_ev = thaw(rep.evidence.evidence) if isinstance(rep.evidence.evidence, Mapping) else {}
            merged = dict(base_ev)
            merged["sql_occurrences"] = occurrences
            norm = ev.normalize_evidence(merged)
            rep = replace(rep, evidence=replace(
                rep.evidence,
                evidence=freeze_mapping(norm) if isinstance(norm, dict) else norm,
                evidence_digest=ev.evidence_digest(norm),
                evidence_status=ev.evidence_status_for(norm)))
        out.append(rep)
    return out


def adapt_arch(artifact, *, project_id, project_root, source_artifact, provenance):
    drafts, unknowns, errors = [], [], []
    xml_drafts = []
    for f in artifact.get("findings", []) or []:
        if not isinstance(f, dict):
            unknowns.append(_unknown(CHECKER_ARCH, project_id, "non-dict architecture finding", f))
            continue
        rule = f.get("rule")
        src = f.get("source_module")
        tgt = f.get("target_module")
        file = normalize_rel_path(f.get("file"), project_root)
        dep_type = f.get("dependency_type")
        target_symbol = f.get("target_class_fqn") or f.get("table") or f.get("namespace")
        operation = f.get("operation")
        language = "xml" if dep_type == "XML_SQL_DEPENDENCY" else "java"
        anchor = _drop_none({
            "source_module": src, "target_module": tgt,
            "target_type": f.get("target_type"), "target_symbol": target_symbol,
            "dependency_type": dep_type, "namespace": f.get("namespace"),
        })
        if target_symbol and file:
            quality, basis = QUALITY_EXACT, None
        elif tgt and file:
            quality, basis = QUALITY_DERIVED, "target module present; concrete target symbol absent"
        elif file:
            quality, basis = QUALITY_DERIVED, "anchored by source file + rule; target unresolved"
        else:
            quality, basis = QUALITY_UNKNOWN, "no file and no target symbol"
        if f.get("file") and file is None:
            quality, basis = QUALITY_UNKNOWN, "file path not confirmable as project-relative (F-53)"
        evidence = _drop_none({
            "target_symbol": target_symbol, "dependency_type": dep_type,
            "operation": operation, "reason": f.get("reason"), "detail": f.get("detail"),
            "table": f.get("table"), "namespace": f.get("namespace"),
        })
        draft = _draft(
            checker_id=CHECKER_ARCH, project_id=project_id, provenance=provenance,
            rule_id=rule, finding_kind="ARCH_DEPENDENCY", classification=f.get("classification"),
            severity=None, module_id=src, target_module=tgt, operation=operation,
            tier=None, source_code=None, file=file, language=language,
            symbol=f.get("target_class_fqn"), method=None, sql_id=None,
            line=f.get("line"), column=None, resource_path=file, semantic_anchor=anchor,
            target_entity=target_symbol, quality=quality, derivation_basis=basis,
            evidence=evidence, source_finding_id=None, source_artifact=source_artifact,
            raw=f, mapped=_ARCH_DEP_MAPPED,
        )
        # B1/F2: XML SQL dependencies are over-emitted (one finding per table
        # reference); collapse same-semantic observations after the loop. Java
        # dependencies keep their per-edge identity (distinct edges may collide).
        if dep_type == "XML_SQL_DEPENDENCY":
            xml_drafts.append(draft)
        else:
            drafts.append(draft)
    drafts.extend(_aggregate_xml_dependencies(xml_drafts))
    for s in artifact.get("structure_findings", []) or []:
        if not isinstance(s, dict):
            unknowns.append(_unknown(CHECKER_ARCH, project_id, "non-dict architecture structure finding", s))
            continue
        code = s.get("code")
        detail = s.get("detail")
        file = normalize_rel_path(s.get("file"), project_root)
        if not code:
            unknowns.append(_unknown(CHECKER_ARCH, project_id, "structure finding without code", s))
            continue
        # B1/F3/F4: structure findings carry their discriminating subject only in
        # ``detail`` (MODULE_EMPTY / UNDECLARED_MAVEN_MODULE have no structured
        # module_id/file). Anchor on code + stable subject so two different modules
        # never collide. Extract a structured module_id where the frozen checker
        # format exposes one; ``detail`` stays the semantic discriminator for every
        # structure code (checker-generated prose, stable across unrelated edits).
        module_id = _structure_module_id(code, detail)
        anchor = _drop_none({"code": code, "module_id": module_id, "detail": detail})
        quality = QUALITY_DERIVED
        basis = "structural warning anchored by code + subject" + (" + file" if file else " (project-level)")
        if s.get("file") and file is None:
            quality, basis = QUALITY_UNKNOWN, "file path not confirmable as project-relative (F-53)"
        drafts.append(_draft(
            checker_id=CHECKER_ARCH, project_id=project_id, provenance=provenance,
            rule_id=None, finding_kind="ARCH_STRUCTURE", classification="STRUCTURE",
            severity=s.get("severity"), module_id=module_id, target_module=None, operation=None,
            tier=None, source_code=code, file=file, language=None, symbol=None, method=None,
            sql_id=None, line=None, column=None, resource_path=file, semantic_anchor=anchor,
            target_entity=None, quality=quality, derivation_basis=basis,
            evidence=_drop_none({"code": code, "detail": detail, "severity": s.get("severity")}),
            source_finding_id=None, source_artifact=source_artifact, raw=s, mapped=_ARCH_STRUCT_MAPPED,
        ))
    return drafts, unknowns, errors


# ---------------------------------------------------------------------------
# Mapper
# ---------------------------------------------------------------------------
_MAPPER_FIND_MAPPED = (
    "rule_id", "rule", "source_module", "target_module", "table", "operation",
    "classification", "file", "line", "sql_id", "evidence", "exception_status",
)
_MAPPER_STRUCT_MAPPED = ("rule", "classification", "detail", "file")


def _is_dynamic_table(table: Optional[str]) -> bool:
    return table is None or "${" in str(table)


def adapt_mapper(artifact, *, project_id, project_root, source_artifact, provenance):
    drafts, unknowns, errors = [], [], []
    for f in artifact.get("findings", []) or []:
        if not isinstance(f, dict):
            unknowns.append(_unknown(CHECKER_MAPPER, project_id, "non-dict mapper finding", f))
            continue
        rule_id = f.get("rule_id") or f.get("rule")
        file = normalize_rel_path(f.get("file"), project_root)
        sql_id = f.get("sql_id")
        table = f.get("table")
        operation = f.get("operation")
        anchor = _drop_none({"sql_id": sql_id, "table": table})
        if sql_id and file and not _is_dynamic_table(table):
            quality, basis = QUALITY_EXACT, None
        elif sql_id and file:
            quality, basis = QUALITY_DERIVED, "statement anchored by sql_id; target table dynamic/undeterminable"
        elif file:
            quality, basis = QUALITY_UNKNOWN, "mapper statement without sql_id anchor"
        else:
            quality, basis = QUALITY_UNKNOWN, "no file and no sql_id"
        if f.get("file") and file is None:
            quality, basis = QUALITY_UNKNOWN, "file path not confirmable as project-relative (F-53)"
        drafts.append(_draft(
            checker_id=CHECKER_MAPPER, project_id=project_id, provenance=provenance,
            rule_id=rule_id, finding_kind="MAPPER_TABLE_REF", classification=f.get("classification"),
            severity=None, module_id=f.get("source_module"), target_module=f.get("target_module"),
            operation=operation, tier=None, source_code=None, file=file, language="xml",
            symbol=None, method=None, sql_id=sql_id, line=f.get("line"), column=None,
            resource_path=file, semantic_anchor=anchor, target_entity=table,
            quality=quality, derivation_basis=basis,
            evidence=_drop_none({"evidence": f.get("evidence"), "table": table,
                                  "operation": operation}),
            source_finding_id=None, source_artifact=source_artifact, raw=f, mapped=_MAPPER_FIND_MAPPED,
        ))
    for s in artifact.get("structure_findings", []) or []:
        if not isinstance(s, dict):
            unknowns.append(_unknown(CHECKER_MAPPER, project_id, "non-dict mapper structure finding", s))
            continue
        code = s.get("rule") or s.get("code")
        file = normalize_rel_path(s.get("file"), project_root)
        if not code:
            unknowns.append(_unknown(CHECKER_MAPPER, project_id, "mapper structure finding without code", s))
            continue
        quality = QUALITY_DERIVED
        basis = "mapper structural warning anchored by code"
        if s.get("file") and file is None:
            quality, basis = QUALITY_UNKNOWN, "file path not confirmable as project-relative (F-53)"
        drafts.append(_draft(
            checker_id=CHECKER_MAPPER, project_id=project_id, provenance=provenance,
            rule_id=None, finding_kind="MAPPER_STRUCTURE", classification=s.get("classification") or "STRUCTURE",
            severity=None, module_id=None, target_module=None, operation=None, tier=None,
            source_code=code, file=file, language=None, symbol=None, method=None, sql_id=None,
            line=None, column=None, resource_path=file, semantic_anchor={"code": code},
            target_entity=None, quality=quality,
            derivation_basis=basis,
            evidence=_drop_none({"code": code, "detail": s.get("detail")}),
            source_finding_id=None, source_artifact=source_artifact, raw=s, mapped=_MAPPER_STRUCT_MAPPED,
        ))
    return drafts, unknowns, errors


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------
_HEALTH_FIND_MAPPED = (
    "file", "module_id", "language", "type", "loc", "method_count", "score",
    "tier", "severity", "baseline_status", "signals", "findings",
)


def adapt_health(artifact, *, project_id, project_root, source_artifact, provenance):
    drafts, unknowns, errors = [], [], []
    for f in artifact.get("findings", []) or []:
        if not isinstance(f, dict):
            unknowns.append(_unknown(CHECKER_HEALTH, project_id, "non-dict health finding", f))
            continue
        file = normalize_rel_path(f.get("file"), project_root)
        module_id = f.get("module_id")
        language = f.get("language") or f.get("type")
        signals = f.get("signals") or {}
        class_name = signals.get("class_name") if isinstance(signals, dict) else None
        if not file:
            unknowns.append(_unknown(CHECKER_HEALTH, project_id, "health finding without file", f))
            continue
        anchor = _drop_none({"class_name": class_name, "language": language})
        if class_name:
            quality, basis = QUALITY_EXACT, None
        else:
            quality, basis = QUALITY_DERIVED, "health finding anchored by module + file; class symbol absent"
        # rule_id stays None: health is non-rule; finding_kind distinguishes it.
        evidence = _drop_none({"signals": signals, "tier": f.get("tier"),
                                "observations": f.get("findings")})
        drafts.append(_draft(
            checker_id=CHECKER_HEALTH, project_id=project_id, provenance=provenance,
            rule_id=None, finding_kind="HEALTH_SIGNAL", classification=None,
            severity=f.get("severity"), module_id=module_id, target_module=None,
            operation=None, tier=f.get("tier"), source_code=None, file=file,
            language=language, symbol=class_name, method=None, sql_id=None,
            line=None, column=None, resource_path=file, semantic_anchor=anchor,
            target_entity=class_name, quality=quality, derivation_basis=basis,
            evidence=evidence, source_finding_id=None, source_artifact=source_artifact,
            raw=f, mapped=_HEALTH_FIND_MAPPED,
        ))
    return drafts, unknowns, errors


# ---------------------------------------------------------------------------
# Asset
# ---------------------------------------------------------------------------
_ASSET_MF_MAPPED = ("reference", "test", "module_id", "status", "ref_type",
                    "candidates", "reference_line", "consumers", "source", "reason")
_ASSET_DI_MAPPED = ("deleted_path", "source", "consumers", "consumer_count", "tables",
                    "tables_status", "provenance", "is_asset", "table_owners", "recovery_reason")
_ASSET_SEED_MAPPED = ("file", "line", "issue", "dialect_check", "statement", "table", "reason")
_ASSET_WC_MAPPED = ("test", "pattern", "matches")
_ASSET_AMB_MAPPED = ("reference", "ref_type", "test", "module_id", "language",
                     "original_reference", "test_file", "source_language", "reference_line",
                     "status", "resolved", "candidates", "candidate_paths",
                     "candidate_resolution_basis", "resolution_status")
_ASSET_OOB_MAPPED = ("reference", "test", "module_id", "targets")
_ASSET_OOS_MAPPED = ("path", "kind", "reason", "target")
_ASSET_MTR_MAPPED = ("module_id", "test_root", "reason")
_ASSET_UD_MAPPED = ("file", "module_id", "extension", "reason")
_ASSET_DA_MAPPED = ("reference", "test", "module_id", "reference_line", "status",
                    "candidates", "historical_evidence", "consumer_evidence")


def adapt_asset(artifact, *, project_id, project_root, source_artifact, provenance):
    drafts, unknowns, errors = [], [], []

    def add(raw, **kw):
        drafts.append(_draft(checker_id=CHECKER_ASSET, project_id=project_id,
                             provenance=provenance, source_artifact=source_artifact,
                             raw=raw, **kw))

    # missing fixtures (MISSING / DELETED / UNREADABLE)
    for mf in artifact.get("missing_fixtures", []) or []:
        if not isinstance(mf, dict):
            unknowns.append(_unknown(CHECKER_ASSET, project_id, "non-dict missing_fixture", mf)); continue
        reference = mf.get("reference")
        test = normalize_rel_path(mf.get("test"), project_root)
        if not reference:
            unknowns.append(_unknown(CHECKER_ASSET, project_id, "missing_fixture without reference", mf)); continue
        rp = normalize_rel_path(reference, project_root)
        # F-52: identity = WHAT (consumer test + target reference), NOT state.
        # status (MISSING/DELETED/UNREADABLE) and ref_type are runtime state ->
        # kept in Classification/Evidence, removed from the semantic anchor so the
        # SAME resource keeps the SAME id across MISSING -> DELETED transitions.
        anchor = _drop_none({"test": test})
        quality = QUALITY_EXACT if (reference and test) else QUALITY_DERIVED
        basis = None if quality == QUALITY_EXACT else "missing fixture anchored by reference path"
        if (reference and rp is None) or (mf.get("test") and test is None):
            quality, basis = QUALITY_UNKNOWN, "path not confirmable as project-relative (F-53)"
        add(mf, rule_id=None, finding_kind="ASSET_MISSING_FIXTURE", classification=mf.get("status"),
            severity=None, module_id=mf.get("module_id"), target_module=None, operation=None,
            tier=None, source_code=None, file=test, language=None, symbol=None, method=None,
            sql_id=None, line=mf.get("reference_line"), column=None, resource_path=rp,
            semantic_anchor=anchor, target_entity=rp, quality=quality, derivation_basis=basis,
            evidence=_drop_none({"reference": reference, "status": mf.get("status"),
                                  "ref_type": mf.get("ref_type"), "candidates": mf.get("candidates"),
                                  "consumers": mf.get("consumers"), "source": mf.get("source")}),
            source_finding_id=None, mapped=_ASSET_MF_MAPPED)

    # deletion impacts (with git provenance)
    for di in artifact.get("deletion_impacts", []) or []:
        if not isinstance(di, dict):
            unknowns.append(_unknown(CHECKER_ASSET, project_id, "non-dict deletion_impact", di)); continue
        deleted = di.get("deleted_path")
        if not deleted:
            unknowns.append(_unknown(CHECKER_ASSET, project_id, "deletion_impact without deleted_path", di)); continue
        rp = normalize_rel_path(deleted, project_root)
        # F-52: identity = WHAT (deleted asset + affected tables/consumers), NOT state.
        # deletion source (STAGED/COMMITTED/...) and git provenance are runtime state
        # -> kept in Evidence/Provenance, removed from the anchor so STAGED -> COMMITTED
        # keeps the SAME id. Sorted tables/consumers make the anchor order-independent.
        tables = di.get("tables") or []
        consumers = di.get("consumers") or []
        anchor = {}
        if tables:
            anchor["tables"] = tuple(sorted(str(t) for t in tables))
        if consumers:
            anchor["consumers"] = tuple(sorted(str(c) for c in consumers))
        quality, basis = QUALITY_EXACT, None
        if deleted and rp is None:
            quality, basis = QUALITY_UNKNOWN, "path not confirmable as project-relative (F-53)"
        add(di, rule_id=None, finding_kind="ASSET_DELETION_IMPACT", classification="DELETED",
            severity=None, module_id=None, target_module=None, operation=None, tier=None,
            source_code=None, file=rp, language=None, symbol=None, method=None, sql_id=None,
            line=None, column=None, resource_path=rp,
            semantic_anchor=anchor, target_entity=rp,
            quality=quality, derivation_basis=basis,
            evidence=_drop_none({"deleted_path": deleted, "tables": di.get("tables"),
                                  "tables_status": di.get("tables_status"),
                                  "provenance": di.get("provenance"), "consumers": di.get("consumers"),
                                  "table_owners": di.get("table_owners"), "is_asset": di.get("is_asset"),
                                  "source": di.get("source")}),
            source_finding_id=None, mapped=_ASSET_DI_MAPPED)

    # seed uniqueness + ddl idempotency (canonical collections; seed_issues/ddl_issues are aliases)
    for coll, kind in (("seed_uniqueness_issues", "ASSET_SEED_UNIQUENESS"),
                       ("ddl_idempotency_issues", "ASSET_DDL_IDEMPOTENCY")):
        for si in artifact.get(coll, []) or []:
            if not isinstance(si, dict):
                unknowns.append(_unknown(CHECKER_ASSET, project_id, f"non-dict {coll} entry", si)); continue
            file = normalize_rel_path(si.get("file"), project_root)
            issue = si.get("issue")
            statement = si.get("statement")
            table = si.get("table")
            if not file or not issue:
                unknowns.append(_unknown(CHECKER_ASSET, project_id, f"{coll} entry without file/issue", si)); continue
            # B1/F1: a DDL idempotency issue is emitted per CREATE TABLE and carries a
            # stable ``table`` (asset-check.check_ddl_idempotency); a seed issue carries
            # ``statement``. Anchor on whichever semantic object exists: table for DDL
            # (distinguishes multiple tables in one file, stable across unrelated edits),
            # statement for seed (unchanged -> historical seed afid1 preserved).
            anchor = _drop_none({"issue": issue, "statement": statement, "table": table})
            if statement or table:
                anchor_by = "statement" if statement else "table"
                quality, basis = QUALITY_DERIVED, f"asset issue anchored by file + issue + {anchor_by}"
            else:
                quality, basis = QUALITY_AMBIGUOUS, "asset issue without statement/table; multiple objects possible"
            add(si, rule_id=None, finding_kind=kind, classification=issue, severity=None,
                module_id=None, target_module=None, operation=None, tier=None, source_code=issue,
                file=file, language="sql", symbol=None, method=None, sql_id=None,
                line=si.get("line"), column=None, resource_path=file, semantic_anchor=anchor,
                target_entity=table, quality=quality, derivation_basis=basis,
                evidence=_drop_none({"statement": statement, "table": table, "issue": issue,
                                      "dialect_check": si.get("dialect_check"), "reason": si.get("reason")}),
                source_finding_id=None, mapped=_ASSET_SEED_MAPPED)

    # wildcard consumers
    for wc in artifact.get("wildcard_consumers", []) or []:
        if not isinstance(wc, dict):
            unknowns.append(_unknown(CHECKER_ASSET, project_id, "non-dict wildcard_consumer", wc)); continue
        pattern = wc.get("pattern")
        test = normalize_rel_path(wc.get("test"), project_root)
        if not pattern:
            unknowns.append(_unknown(CHECKER_ASSET, project_id, "wildcard_consumer without pattern", wc)); continue
        add(wc, rule_id=None, finding_kind="ASSET_WILDCARD_CONSUMER", classification="WILDCARD",
            severity=None, module_id=None, target_module=None, operation=None, tier=None,
            source_code=None, file=test, language=None, symbol=None, method=None, sql_id=None,
            line=None, column=None, resource_path=normalize_rel_path(pattern, project_root),
            semantic_anchor=_drop_none({"test": test, "pattern": pattern}), target_entity=pattern,
            quality=QUALITY_EXACT if test else QUALITY_DERIVED,
            derivation_basis=None if test else "wildcard anchored by pattern",
            evidence=_drop_none({"pattern": pattern, "matches": wc.get("matches"), "test": test}),
            source_finding_id=None, mapped=_ASSET_WC_MAPPED)

    # ambiguous references (multiple resolution candidates -> identity AMBIGUOUS)
    for ar in artifact.get("ambiguous_references", []) or []:
        if not isinstance(ar, dict):
            unknowns.append(_unknown(CHECKER_ASSET, project_id, "non-dict ambiguous_reference", ar)); continue
        reference = ar.get("reference")
        test = normalize_rel_path(ar.get("test"), project_root)
        if not reference:
            unknowns.append(_unknown(CHECKER_ASSET, project_id, "ambiguous_reference without reference", ar)); continue
        add(ar, rule_id=None, finding_kind="ASSET_AMBIGUOUS_REFERENCE", classification="AMBIGUOUS",
            severity=None, module_id=ar.get("module_id"), target_module=None, operation=None,
            tier=None, source_code=None, file=test, language=ar.get("language"), symbol=None,
            method=None, sql_id=None, line=ar.get("reference_line"), column=None,
            resource_path=normalize_rel_path(reference, project_root),
            semantic_anchor=_drop_none({"test": test, "ref_type": ar.get("ref_type")}),
            target_entity=reference, quality=QUALITY_AMBIGUOUS,
            derivation_basis="reference resolves to multiple candidate assets",
            evidence=_drop_none({"reference": reference, "candidates": ar.get("candidates"),
                                  "ref_type": ar.get("ref_type"), "test": test}),
            source_finding_id=None, mapped=_ASSET_AMB_MAPPED)

    # out_of_bounds references (cross-module boundary breach) — F-54
    for ob in artifact.get("out_of_bounds", []) or []:
        if not isinstance(ob, dict):
            unknowns.append(_unknown(CHECKER_ASSET, project_id, "non-dict out_of_bounds entry", ob)); continue
        reference = ob.get("reference")
        test = normalize_rel_path(ob.get("test"), project_root)
        if not reference:
            unknowns.append(_unknown(CHECKER_ASSET, project_id, "out_of_bounds without reference", ob)); continue
        rp = normalize_rel_path(reference, project_root)
        anchor = _drop_none({"test": test})
        quality = QUALITY_EXACT if (reference and test) else QUALITY_DERIVED
        basis = None if quality == QUALITY_EXACT else "out-of-bounds reference anchored by reference path"
        if (reference and rp is None) or (ob.get("test") and test is None):
            quality, basis = QUALITY_UNKNOWN, "path not confirmable as project-relative (F-53)"
        add(ob, rule_id=None, finding_kind="ASSET_OUT_OF_BOUNDS", classification="OUT_OF_BOUNDS",
            severity=None, module_id=ob.get("module_id"), target_module=None, operation=None,
            tier=None, source_code=None, file=test, language=None, symbol=None, method=None,
            sql_id=None, line=None, column=None, resource_path=rp, semantic_anchor=anchor,
            target_entity=rp, quality=quality, derivation_basis=basis,
            evidence=_drop_none({"reference": reference, "targets": ob.get("targets"), "test": test}),
            source_finding_id=None, mapped=_ASSET_OOB_MAPPED)

    # out_of_scope assets (symlink loop / dangling / external) — F-54.
    # 'target' is a machine absolute path: kept in Evidence/raw ONLY, never in the
    # anchor or logical_key (F-53: no machine absolute path enters identity).
    for oos in artifact.get("out_of_scope", []) or []:
        if not isinstance(oos, dict):
            unknowns.append(_unknown(CHECKER_ASSET, project_id, "non-dict out_of_scope entry", oos)); continue
        path = oos.get("path")
        if not path:
            unknowns.append(_unknown(CHECKER_ASSET, project_id, "out_of_scope without path", oos)); continue
        rp = normalize_rel_path(path, project_root)
        reason = oos.get("reason")
        anchor = _drop_none({"kind": oos.get("kind"), "reason": reason})
        quality, basis = QUALITY_DERIVED, "out-of-scope asset anchored by path + reason"
        if path and rp is None:
            quality, basis = QUALITY_UNKNOWN, "path not confirmable as project-relative (F-53)"
        add(oos, rule_id=None, finding_kind="ASSET_OUT_OF_SCOPE", classification=reason,
            severity=None, module_id=None, target_module=None, operation=None, tier=None,
            source_code=None, file=rp, language=None, symbol=None, method=None, sql_id=None,
            line=None, column=None, resource_path=rp, semantic_anchor=anchor, target_entity=rp,
            quality=quality, derivation_basis=basis,
            evidence=_drop_none({"path": path, "kind": oos.get("kind"), "reason": reason,
                                  "target": oos.get("target")}),
            source_finding_id=None, mapped=_ASSET_OOS_MAPPED)

    # missing_test_roots (configuration-level governance finding) — F-54
    for mr in artifact.get("missing_test_roots", []) or []:
        if not isinstance(mr, dict):
            unknowns.append(_unknown(CHECKER_ASSET, project_id, "non-dict missing_test_roots entry", mr)); continue
        tr = mr.get("test_root")
        rp = normalize_rel_path(tr, project_root)
        reason = mr.get("reason")
        anchor = _drop_none({"test_root": rp, "reason": reason})
        quality, basis = QUALITY_DERIVED, "missing test_root anchored by module + reason"
        if tr and rp is None:
            quality, basis = QUALITY_UNKNOWN, "path not confirmable as project-relative (F-53)"
        add(mr, rule_id=None, finding_kind="ASSET_MISSING_TEST_ROOT", classification=reason,
            severity=None, module_id=mr.get("module_id"), target_module=None, operation=None,
            tier=None, source_code=None, file=rp, language=None, symbol=None, method=None,
            sql_id=None, line=None, column=None, resource_path=rp, semantic_anchor=anchor,
            target_entity=rp, quality=quality, derivation_basis=basis,
            evidence=_drop_none({"test_root": tr, "reason": reason}),
            source_finding_id=None, mapped=_ASSET_MTR_MAPPED)

    # unsupported_details (unsupported test language) — F-54
    for ud in artifact.get("unsupported_details", []) or []:
        if not isinstance(ud, dict):
            unknowns.append(_unknown(CHECKER_ASSET, project_id, "non-dict unsupported_details entry", ud)); continue
        file = normalize_rel_path(ud.get("file"), project_root)
        anchor = _drop_none({"extension": ud.get("extension"), "reason": ud.get("reason")})
        quality = QUALITY_DERIVED if file else QUALITY_UNKNOWN
        basis = "unsupported test language anchored by file + extension" if file else "no file"
        if ud.get("file") and file is None:
            quality, basis = QUALITY_UNKNOWN, "path not confirmable as project-relative (F-53)"
        add(ud, rule_id=None, finding_kind="ASSET_UNSUPPORTED_LANGUAGE", classification=ud.get("reason"),
            severity=None, module_id=ud.get("module_id"), target_module=None, operation=None,
            tier=None, source_code=None, file=file, language=ud.get("extension"), symbol=None,
            method=None, sql_id=None, line=None, column=None, resource_path=file,
            semantic_anchor=anchor, target_entity=None, quality=quality, derivation_basis=basis,
            evidence=_drop_none({"extension": ud.get("extension"), "reason": ud.get("reason")}),
            source_finding_id=None, mapped=_ASSET_UD_MAPPED)

    # deletion_disambiguation.ambiguous / .unknown — F-54
    disambig = artifact.get("deletion_disambiguation") or {}
    if not isinstance(disambig, dict):
        disambig = {}
    for da in disambig.get("ambiguous", []) or []:
        if not isinstance(da, dict):
            unknowns.append(_unknown(CHECKER_ASSET, project_id, "non-dict deletion_disambiguation.ambiguous entry", da)); continue
        reference = da.get("reference")
        test = normalize_rel_path(da.get("test"), project_root)
        if not reference:
            unknowns.append(_unknown(CHECKER_ASSET, project_id, "deletion_disambiguation.ambiguous without reference", da)); continue
        rp = normalize_rel_path(reference, project_root)
        anchor = _drop_none({"test": test})
        quality, basis = QUALITY_AMBIGUOUS, "deletion reference matches multiple qualified historical candidates"
        if (reference and rp is None) or (da.get("test") and test is None):
            quality, basis = QUALITY_UNKNOWN, "path not confirmable as project-relative (F-53)"
        add(da, rule_id=None, finding_kind="ASSET_DELETION_AMBIGUOUS", classification="AMBIGUOUS",
            severity=None, module_id=da.get("module_id"), target_module=None, operation=None,
            tier=None, source_code=None, file=test, language=None, symbol=None, method=None,
            sql_id=None, line=da.get("reference_line"), column=None, resource_path=rp,
            semantic_anchor=anchor, target_entity=rp, quality=quality, derivation_basis=basis,
            evidence=_drop_none({"reference": reference, "candidates": da.get("candidates"),
                                  "historical_evidence": da.get("historical_evidence"),
                                  "consumer_evidence": da.get("consumer_evidence"), "test": test}),
            source_finding_id=None, mapped=_ASSET_DA_MAPPED)
    for du in disambig.get("unknown", []) or []:
        # history unreadable -> identity unconfirmable: explicit UNKNOWN, never dropped (F-54)
        unknowns.append(_unknown(
            CHECKER_ASSET, project_id,
            "deletion_disambiguation.unknown: historical existence unreadable; identity unconfirmable",
            du if isinstance(du, dict) else {"value": du}, source_code="DELETION_HISTORY_UNKNOWN"))

    return drafts, unknowns, errors


ADAPTERS = {
    CHECKER_ARCH: adapt_arch,
    CHECKER_MAPPER: adapt_mapper,
    CHECKER_HEALTH: adapt_health,
    CHECKER_ASSET: adapt_asset,
}
