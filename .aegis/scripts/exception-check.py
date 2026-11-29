#!/usr/bin/env python3
"""exception-check.py — WP-G behavior exception lifecycle validator.

AEGIS v1.1 WP-G (AI and Human Development-Behavior Governance). Validates the
OPT-IN behavior exceptions registry of a project. Generic: no technology gate,
no hardcoded project paths; the project root comes from the Core config loader.

CLI:
    python3 scripts/exception-check.py scan --config PATH_TO_aegis-project.yaml \
        [--registry PATH] [--json]

Registry (opt-in):
    <project_root>/.aegis/governance/registries/exceptions.yaml  (or --registry)
    absent      -> SKIPPED, exit 0 (opt-in not adopted; never PASS)
    malformed   -> BLOCKED, exit 4 (structure cannot be trusted; no evaluation)
    present     -> evaluate every exception entry

Evaluation (reuses the unified engine; never reimplements risk/approval):
  * every exception MUST carry all 8 lifecycle fields: applicant, owner, scope,
    reason, risk, compensation, approval_record, review_condition;
  * risk grading delegates to core.engine.risk.assess_risk — the declared risk is
    a FLOOR: optional hard_triggers force the effective tier up (the executing
    agent may not downgrade), optional uncertain=true bumps to at least HIGH;
  * HIGH/CRITICAL approval delegates to core.engine.approval.validate_approval —
    an AI principal can never approve a high-risk exception and AI self-approval
    is forbidden; a bare approval_record without a human approver is insufficient;
  * expired exceptions (expires_at / review_date before today) are flagged.

Findings carry severity BLOCKING or WARNING:
  * WARNING  (missing field, expired date) -> COMPLETED_WITH_FINDINGS, exit 0;
  * BLOCKING (AI approval of HIGH/CRITICAL, unverifiable risk/approval claims)
    -> FAILED, exit 2.

Exit codes: 0 = COMPLETED / COMPLETED_WITH_FINDINGS / SKIPPED; 2 = blocking
findings (FAILED); 3 = UNKNOWN; 4 = BLOCKED. BLOCKED/UNKNOWN never write a
PASS-shaped artifact and are never reported as success.

Artifact: <project_root>/.aegis/assessments/behavior/exception-scan.json
--json prints the artifact JSON to stdout.

Frozen-contract note: this checker is additive. It does not modify gate-check.py,
the engine, the schema, or any existing checker. Registration descriptor:
checker_id=behavior, required=false, requires_technology=null, scan_checker=false.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

AEGIS_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(AEGIS_DIR))

import yaml  # noqa: E402

from core import loader as loader_mod  # noqa: E402
from core.errors import ConfigValidationError  # noqa: E402
from core.loader import load_config_or_raise  # noqa: E402
from core.engine.risk import RiskTier, assess_risk, load_risk_policy  # noqa: E402
from core.engine.approval import (  # noqa: E402
    AI_PRINCIPAL,
    HUMAN_PRINCIPAL,
    ApprovalRecord,
    ApprovalRequirement,
    approval_required,
    validate_approval,
)

VERSION = "1.1.0-wpg"
CHECKER_ID = "behavior"
DEFAULT_REGISTRY_RELPATH = ".aegis/governance/registries/exceptions.yaml"
ARTIFACT_RELPATH = ".aegis/assessments/behavior/exception-scan.json"

# The 8 mandatory lifecycle fields (WP-G exception contract).
REQUIRED_FIELDS = (
    "applicant", "owner", "scope", "reason", "risk",
    "compensation", "approval_record", "review_condition",
)
# Fields shared with core.engine.approval.REQUIRED_FIELDS (minus risk/approver,
# which are handled separately). For HIGH/CRITICAL the engine's approval gate
# owns their completeness; for lower tiers the registry field contract does.
_SHARED_APPROVAL_FIELDS = (
    "applicant", "owner", "scope", "reason", "compensation", "review_condition",
)
_OPTIONAL_ENTRY_FIELDS = ("id", "expires_at", "review_date", "hard_triggers", "uncertain")
_ALLOWED_ENTRY_KEYS = frozenset(REQUIRED_FIELDS) | frozenset(_OPTIONAL_ENTRY_FIELDS)
_ALLOWED_TOP_KEYS = frozenset(("version", "registry_id", "description", "exceptions"))

STATUS_COMPLETED = "COMPLETED"
STATUS_FINDINGS = "COMPLETED_WITH_FINDINGS"
STATUS_FAILED = "FAILED"
STATUS_SKIPPED = "SKIPPED"
STATUS_UNKNOWN = "UNKNOWN"
STATUS_BLOCKED = "BLOCKED"

SEV_BLOCKING = "BLOCKING"
SEV_WARNING = "WARNING"

EXIT_OK = 0
EXIT_BLOCKING = 2
EXIT_UNKNOWN = 3
EXIT_BLOCKED = 4


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _blank(value: Any) -> bool:
    """A required field is missing when absent, None, blank text or empty container."""
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, dict, tuple)):
        return len(value) == 0
    return False


def _finding(exception_id: str, code: str, severity: str, detail: str,
             *, field: Optional[str] = None,
             risk_tier: Optional[str] = None) -> Dict[str, Any]:
    f: Dict[str, Any] = {
        "exception_id": exception_id,
        "code": code,
        "severity": severity,
        "detail": detail,
    }
    if field is not None:
        f["field"] = field
    if risk_tier is not None:
        f["risk_tier"] = risk_tier
    return f


# ---------------------------------------------------------------------------
# Registry reading — reuses the Core loader's safe-YAML pre-passes (EQ-05),
# the same pattern as core/baseline/io.py. No second parsing authority.
# ---------------------------------------------------------------------------

def read_registry(path: Path) -> Tuple[Optional[Any], Optional[str]]:
    """Return (data, error). error is a human-readable BLOCKED reason."""
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        return None, f"registry is not valid UTF-8: {exc}"
    except OSError as exc:
        return None, f"cannot read registry: {exc}"
    try:
        loader_mod._check_recursive_aliases(text)
    except loader_mod._RecursiveAliasError as exc:
        return None, f"RECURSIVE_YAML_ALIAS: {exc}"
    except yaml.YAMLError as exc:
        return None, f"YAML_PARSE_ERROR: {exc}"
    try:
        loader_mod._check_duplicate_keys(text)
    except loader_mod._DuplicateKeyError as exc:
        return None, f"DUPLICATE_YAML_KEY: {exc}"
    except yaml.YAMLError as exc:
        return None, f"YAML_PARSE_ERROR: {exc}"
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        return None, f"YAML_PARSE_ERROR: {exc}"
    return data, None


def validate_structure(data: Any) -> Tuple[List[Dict[str, Any]], List[str]]:
    """Structural gate: returns (entries, errors). Any error -> BLOCKED.

    Structure is validated before content so a corrupt registry can never be
    partially evaluated and reported as success.
    """
    errors: List[str] = []
    if not isinstance(data, dict):
        return [], ["registry top level must be a mapping with an 'exceptions' list"]
    unknown_top = sorted(set(data) - _ALLOWED_TOP_KEYS)
    if unknown_top:
        errors.append(f"unknown top-level key(s): {', '.join(map(str, unknown_top))} "
                      f"(allowed: {', '.join(sorted(_ALLOWED_TOP_KEYS))})")
    if "version" in data and data["version"] != 1:
        errors.append(f"unsupported registry version: {data['version']!r} (expected 1)")
    if "exceptions" not in data:
        errors.append("registry is missing the 'exceptions' list")
        return [], errors
    raw_entries = data["exceptions"]
    if not isinstance(raw_entries, list):
        errors.append("'exceptions' must be a list")
        return [], errors
    entries: List[Dict[str, Any]] = []
    seen_ids: set = set()
    for i, entry in enumerate(raw_entries):
        if not isinstance(entry, dict):
            errors.append(f"exceptions[{i}] must be a mapping")
            continue
        unknown = sorted(set(entry) - _ALLOWED_ENTRY_KEYS)
        if unknown:
            errors.append(f"exceptions[{i}] has unknown key(s): {', '.join(map(str, unknown))} "
                          f"(typo protection; allowed: {', '.join(sorted(_ALLOWED_ENTRY_KEYS))})")
        eid = entry.get("id")
        if not isinstance(eid, str) or not eid.strip():
            errors.append(f"exceptions[{i}] must carry a non-empty string 'id'")
            continue
        if eid in seen_ids:
            errors.append(f"duplicate exception id: {eid}")
            continue
        seen_ids.add(eid)
        entries.append(entry)
    return entries, errors


# ---------------------------------------------------------------------------
# Content evaluation
# ---------------------------------------------------------------------------

def parse_date(value: Any) -> Tuple[Optional[date], Optional[str]]:
    """Accept YAML-native dates, datetimes and ISO YYYY-MM-DD strings."""
    if isinstance(value, datetime):
        return value.date(), None
    if isinstance(value, date):
        return value, None
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip()), None
        except ValueError:
            return None, f"invalid ISO date (expected YYYY-MM-DD): {value!r}"
    return None, f"date must be an ISO YYYY-MM-DD value, got {type(value).__name__}"


def _known_trigger_keys(policy: Dict[str, Any]) -> set:
    keys: set = set()
    for tier_keys in (policy.get("hard_triggers") or {}).values():
        if isinstance(tier_keys, list):
            keys.update(k for k in tier_keys if isinstance(k, str))
    return keys


def evaluate_entry(entry: Dict[str, Any], policy: Dict[str, Any],
                   today: date) -> List[Dict[str, Any]]:
    """Validate one exception entry. Returns findings (possibly empty)."""
    eid = str(entry.get("id", "?"))
    findings: List[Dict[str, Any]] = []

    def add(code: str, severity: str, detail: str, *, field: Optional[str] = None,
            risk_tier: Optional[str] = None) -> None:
        findings.append(_finding(eid, code, severity, detail, field=field, risk_tier=risk_tier))

    # --- risk grading (delegate to the engine; declared risk is a floor) -----
    raw_risk = entry.get("risk")
    risk_valid = False
    declared = ""
    if _blank(raw_risk):
        add("FIELD_MISSING", SEV_WARNING, "required field 'risk' is missing or empty",
            field="risk")
    elif not isinstance(raw_risk, str) or raw_risk.strip().upper() not in RiskTier.ORDER:
        add("RISK_TIER_INVALID", SEV_BLOCKING,
            f"risk must be one of {', '.join(RiskTier.ORDER)}; got {raw_risk!r}",
            field="risk")
    else:
        declared = raw_risk.strip().upper()
        risk_valid = True

    triggers_raw = entry.get("hard_triggers", [])
    triggers: List[str] = []
    if triggers_raw is None:
        triggers_raw = []
    if not isinstance(triggers_raw, list) or any(not isinstance(t, str) for t in triggers_raw):
        add("HARD_TRIGGERS_INVALID", SEV_BLOCKING,
            "hard_triggers must be a list of policy trigger keys", field="hard_triggers")
    else:
        known = _known_trigger_keys(policy)
        unknown = sorted({t for t in triggers_raw if t not in known})
        if unknown:
            add("HARD_TRIGGER_UNKNOWN", SEV_BLOCKING,
                f"hard_triggers not present in policies/risk-tiering.yaml: {', '.join(unknown)}; "
                "an unverifiable trigger cannot establish the risk floor",
                field="hard_triggers")
        triggers = [t for t in triggers_raw if t in known]

    uncertain_raw = entry.get("uncertain", False)
    uncertain = False
    if uncertain_raw is None:
        uncertain_raw = False
    if not isinstance(uncertain_raw, bool):
        add("UNCERTAIN_INVALID", SEV_BLOCKING,
            f"uncertain must be a boolean; got {uncertain_raw!r}", field="uncertain")
    else:
        uncertain = uncertain_raw

    if risk_valid:
        assessment = assess_risk(declared, triggers, policy, uncertain=uncertain)
        effective = assessment["effective_tier"]
    elif _blank(raw_risk):
        # Fail-closed: an exception that does not declare its risk cannot claim
        # a low tier; approval gating defaults to the safer HIGH tier.
        assessment = assess_risk(RiskTier.HIGH, triggers, policy, uncertain=uncertain)
        effective = assessment["effective_tier"]
    else:
        effective = None  # invalid tier already BLOCKING; approval not evaluable

    # --- lifecycle field completeness ----------------------------------------
    approval_gated = effective is not None and approval_required(effective)
    for f in _SHARED_APPROVAL_FIELDS:
        if _blank(entry.get(f)):
            if approval_gated:
                # The engine's approval gate owns completeness for HIGH/CRITICAL
                # and reports APPROVAL_FIELD_MISSING:<f> as blocking below.
                continue
            add("FIELD_MISSING", SEV_WARNING,
                f"required field '{f}' is missing or empty", field=f)

    # --- approval record (delegate semantics to the engine) ------------------
    ar = entry.get("approval_record")
    if _blank(ar):
        add("FIELD_MISSING", SEV_WARNING,
            "required field 'approval_record' is missing or empty", field="approval_record")
        if approval_gated:
            res = validate_approval(
                None,
                ApprovalRequirement(tier=effective, action=f"exception:{eid}",
                                    scope=str(entry.get("scope") or "")),
                acting_principal=AI_PRINCIPAL,
            )
            for issue in res["issues"]:
                add(issue, SEV_BLOCKING,
                    f"engine approval gate unsatisfied for {effective} exception",
                    field="approval_record", risk_tier=effective)
    elif not isinstance(ar, dict):
        add("APPROVAL_RECORD_INVALID",
            SEV_BLOCKING if approval_gated else SEV_WARNING,
            "approval_record must be a mapping", field="approval_record",
            risk_tier=effective)
    elif approval_gated:
        principal = ar.get("approver_principal")
        if not isinstance(principal, str) or principal.strip().upper() not in (AI_PRINCIPAL, HUMAN_PRINCIPAL):
            add("APPROVAL_PRINCIPAL_INVALID", SEV_BLOCKING,
                "HIGH/CRITICAL approval_record must declare approver_principal "
                f"as {HUMAN_PRINCIPAL} or {AI_PRINCIPAL}; got {principal!r}",
                field="approval_record.approver_principal", risk_tier=effective)
        else:
            record = ApprovalRecord(
                applicant=str(entry.get("applicant") or ""),
                owner=str(entry.get("owner") or ""),
                scope=str(entry.get("scope") or ""),
                reason=str(entry.get("reason") or ""),
                risk=effective,
                compensation=str(entry.get("compensation") or ""),
                approver=str(ar.get("approver") or ""),
                review_condition=str(entry.get("review_condition") or ""),
                approver_principal=principal.strip().upper(),
                approved_at=ar.get("approved_at"),
            )
            res = validate_approval(
                record,
                ApprovalRequirement(tier=effective, action=f"exception:{eid}",
                                    scope=record.scope),
                acting_principal=AI_PRINCIPAL,
            )
            for issue in res["issues"]:
                add(issue, SEV_BLOCKING,
                    f"engine approval gate unsatisfied for {effective} exception",
                    field="approval_record", risk_tier=effective)

    # --- expiry / review dates ------------------------------------------------
    expired_on: List[str] = []
    for field_name in ("expires_at", "review_date"):
        if field_name not in entry or entry[field_name] is None:
            continue
        parsed, err = parse_date(entry[field_name])
        if err is not None:
            add("EXPIRY_DATE_INVALID", SEV_BLOCKING,
                f"{field_name}: {err}; an unverifiable expiry cannot prove the "
                "exception is still valid", field=field_name, risk_tier=effective)
        elif parsed is not None and parsed < today:
            expired_on.append(f"{field_name}={parsed.isoformat()}")
    if expired_on:
        add("EXPIRED", SEV_WARNING,
            f"exception is past its review/expiry date ({', '.join(expired_on)}); "
            "it must be re-reviewed or renewed before being relied upon",
            risk_tier=effective)
    return findings


# ---------------------------------------------------------------------------
# Report / artifact
# ---------------------------------------------------------------------------

def build_report(status: str, *, project_id: str = "", registry_path: str = "",
                 entries_total: int = 0, findings: Optional[List[Dict[str, Any]]] = None,
                 reasons: Optional[List[str]] = None,
                 errors: Optional[List[str]] = None) -> Dict[str, Any]:
    findings = findings or []
    blocking = sum(1 for f in findings if f["severity"] == SEV_BLOCKING)
    warning = len(findings) - blocking
    flagged_ids = {f["exception_id"] for f in findings}
    by_code: Dict[str, int] = {}
    for f in findings:
        by_code[f["code"]] = by_code.get(f["code"], 0) + 1
    return {
        "checker": CHECKER_ID,
        "checker_version": VERSION,
        "execution_status": status,
        "project_id": project_id,
        "registry_path": registry_path,
        "generated_at": _now_iso(),
        "summary": {
            "exceptions_total": entries_total,
            "exceptions_valid": max(0, entries_total - len(flagged_ids)),
            "findings_total": len(findings),
            "blocking_findings": blocking,
            "warning_findings": warning,
            "expired_exceptions": by_code.get("EXPIRED", 0),
            "by_code": by_code,
        },
        "findings": findings,
        "reasons": reasons or [],
        "errors": errors or [],
    }


def write_artifact(project_root: Path, report: Dict[str, Any]) -> Path:
    from core.engine.artifact import finalize_artifact
    return finalize_artifact(project_root, ARTIFACT_RELPATH, report,
                             checker_id="exception")


def emit(report: Dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return
    s = report["summary"]
    print(f"[{CHECKER_ID}] {report['execution_status']} "
          f"(exceptions={s['exceptions_total']} findings={s['findings_total']} "
          f"blocking={s['blocking_findings']} warning={s['warning_findings']})")
    for reason in report["reasons"]:
        print(f"  reason: {reason}")
    for f in report["findings"]:
        loc = f" [{f['field']}]" if f.get("field") else ""
        tier = f" (risk={f['risk_tier']})" if f.get("risk_tier") else ""
        print(f"  {f['severity']} {f['code']} {f['exception_id']}{loc}{tier}: {f['detail']}")
    for err in report["errors"]:
        print(f"  error: {err}")


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        description="AEGIS WP-G behavior exception lifecycle validator (opt-in registry).")
    ap.add_argument("mode", nargs="?", default="scan", choices=["scan"])
    ap.add_argument("--config", required=True, help="path to aegis-project.yaml")
    ap.add_argument("--registry", default=None,
                    help="override registry path (default: <root>/.aegis/governance/registries/exceptions.yaml)")
    ap.add_argument("--json", action="store_true", help="print the artifact JSON to stdout")
    args = ap.parse_args(argv)

    # --- config: the only source of the project root -------------------------
    try:
        cfg = load_config_or_raise(Path(args.config))
    except ConfigValidationError as exc:
        report = build_report(
            STATUS_BLOCKED,
            reasons=["project config invalid; exception registry cannot be located or trusted"],
            errors=[f"{i.code}: {i.message}" for i in exc.issues],
        )
        emit(report, args.json)
        return EXIT_BLOCKED
    project_root = Path(cfg.project_root)

    registry_path = (Path(os.path.abspath(args.registry)) if args.registry
                     else project_root / DEFAULT_REGISTRY_RELPATH)

    # --- opt-in absence: SKIPPED, never PASS ----------------------------------
    if not registry_path.exists():
        report = build_report(
            STATUS_SKIPPED, project_id=cfg.project_id, registry_path=str(registry_path),
            reasons=[f"behavior exceptions registry not found at {registry_path}; "
                     "opt-in governance not adopted (SKIPPED is not PASS)"],
        )
        write_artifact(project_root, report)
        emit(report, args.json)
        return EXIT_OK
    if not registry_path.is_file():
        report = build_report(
            STATUS_BLOCKED, project_id=cfg.project_id, registry_path=str(registry_path),
            reasons=[f"registry path is not a regular file: {registry_path}"],
        )
        write_artifact(project_root, report)
        emit(report, args.json)
        return EXIT_BLOCKED

    # --- malformed registry: BLOCKED, evaluation not performed ----------------
    data, err = read_registry(registry_path)
    if err is not None:
        report = build_report(
            STATUS_BLOCKED, project_id=cfg.project_id, registry_path=str(registry_path),
            reasons=[f"registry malformed: {err}"],
        )
        write_artifact(project_root, report)
        emit(report, args.json)
        return EXIT_BLOCKED
    entries, struct_errors = validate_structure(data)
    if struct_errors:
        report = build_report(
            STATUS_BLOCKED, project_id=cfg.project_id, registry_path=str(registry_path),
            reasons=[f"registry structure invalid: {e}" for e in struct_errors],
        )
        write_artifact(project_root, report)
        emit(report, args.json)
        return EXIT_BLOCKED

    # --- risk authority must be available (fail-closed UNKNOWN otherwise) -----
    try:
        policy = load_risk_policy()
    except Exception as exc:  # policy unreadable/corrupt -> cannot grade risk
        policy = {}
        policy_error = f"risk policy load failed: {exc}"
    else:
        policy_error = None
    if not policy or policy_error:
        report = build_report(
            STATUS_UNKNOWN, project_id=cfg.project_id, registry_path=str(registry_path),
            entries_total=len(entries),
            reasons=["policies/risk-tiering.yaml unavailable; risk grading authority "
                     "missing, exceptions cannot be evaluated (UNKNOWN is not PASS)"],
            errors=[policy_error] if policy_error else [],
        )
        write_artifact(project_root, report)
        emit(report, args.json)
        return EXIT_UNKNOWN

    # --- evaluate --------------------------------------------------------------
    findings: List[Dict[str, Any]] = []
    try:
        today = date.today()
        for entry in entries:
            findings.extend(evaluate_entry(entry, policy, today))
    except Exception as exc:  # unexpected internal failure -> UNKNOWN, never PASS
        report = build_report(
            STATUS_UNKNOWN, project_id=cfg.project_id, registry_path=str(registry_path),
            entries_total=len(entries), findings=findings,
            reasons=["evaluation failed unexpectedly; fail-closed UNKNOWN"],
            errors=[f"{type(exc).__name__}: {exc}"],
        )
        write_artifact(project_root, report)
        emit(report, args.json)
        return EXIT_UNKNOWN

    blocking = any(f["severity"] == SEV_BLOCKING for f in findings)
    if blocking:
        status, code = STATUS_FAILED, EXIT_BLOCKING
        reasons = ["blocking behavior findings present; exceptions cannot be honored"]
    elif findings:
        status, code = STATUS_FINDINGS, EXIT_OK
        reasons = ["non-blocking findings require review (expired or incomplete records)"]
    else:
        status, code = STATUS_COMPLETED, EXIT_OK
        reasons = []
    report = build_report(
        status, project_id=cfg.project_id, registry_path=str(registry_path),
        entries_total=len(entries), findings=findings, reasons=reasons,
    )
    write_artifact(project_root, report)
    emit(report, args.json)
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except OSError as exc:  # R2: artifact write failure -> BLOCKED, never PASS
        print(f"exception-check: BLOCKED (artifact write failed: {exc})", file=sys.stderr)
        sys.exit(4)
