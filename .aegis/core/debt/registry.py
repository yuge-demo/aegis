"""Technical-debt registry parsing and structural validation (WP-E, EQ-16).

The registry is an OPT-IN project file (governance/registries/debt.yaml).
This module is the single owner of the registry's *structure* rules; lifecycle
semantics live in lifecycle.py, linkage in linkage.py, reintroduction scanning
in reintroduction.py (EQ-02 cohesion).

Fail-closed contract (EQ-08):
  * YAML is parsed ONLY with the frozen AEGIS SafeLoader subclass reused from
    core.loader (safe constructors + duplicate-key rejection F-26). No config
    content is ever executed.
  * Every structural problem is a categorized error; a registry with any error
    is MALFORMED and the caller must report BLOCKED — never a partial scan.
  * Nothing is silently dropped: unknown keys, bad enums, bad dates, duplicate
    ids and non-string link entries are all explicit errors.

Pure data in / plain data out: no I/O beyond reading the registry file itself,
no subprocess, no clock dependence (dates are normalized, not compared here).
"""

from __future__ import annotations

import datetime as _dt
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import yaml  # PyYAML — same single dependency as core.loader
except ImportError:  # pragma: no cover - environment guard, mirrors core.loader
    yaml = None

from core.loader import _AegisSafeLoader  # frozen safe loader (F-26 reuse)

REGISTRY_VERSION = 1

DEBT_STATUSES = ("open", "accepted", "resolved", "reintroduced")
PRIORITIES = ("low", "medium", "high", "critical")
EXCEPTION_STATUSES = ("active", "closed")
LINK_KINDS = ("findings", "commits", "files", "tests", "adrs")

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

DEBT_REQUIRED = ("id", "title", "priority", "owner", "created",
                 "fix_condition", "review_date", "status")
EXCEPTION_REQUIRED = ("id", "reason", "created", "expires", "review_condition")


def _err(errors: List[dict], code: str, detail: str, where: str) -> None:
    errors.append({"code": code, "detail": detail, "where": where})


def _norm_date(value: Any, where: str, field: str,
               errors: List[dict]) -> Optional[str]:
    """Accept an ISO date string or a YAML-native date; return ISO string."""
    if isinstance(value, _dt.datetime):
        value = value.date()
    if isinstance(value, _dt.date):
        return value.isoformat()
    if isinstance(value, str):
        try:
            return _dt.date.fromisoformat(value.strip()).isoformat()
        except ValueError:
            pass
    _err(errors, "REGISTRY_BAD_DATE",
         f"{field} must be an ISO date (YYYY-MM-DD), got {value!r}", where)
    return None


def _norm_str_list(value: Any, where: str, field: str,
                   errors: List[dict]) -> List[str]:
    """Normalize a string-or-list-of-strings field; reject anything else."""
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        _err(errors, "REGISTRY_BAD_TYPE",
             f"{field} must be a string or list of strings", where)
        return []
    out = []
    for i, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            _err(errors, "REGISTRY_BAD_TYPE",
                 f"{field}[{i}] must be a non-empty string", where)
            continue
        out.append(item.strip())
    return out


def _norm_links(raw: Any, where: str, errors: List[dict]) -> Dict[str, List[str]]:
    links: Dict[str, List[str]] = {k: [] for k in LINK_KINDS}
    if raw is None:
        return links
    if not isinstance(raw, dict):
        _err(errors, "REGISTRY_BAD_TYPE", "links must be a mapping", where)
        return links
    for key, value in raw.items():
        if key not in LINK_KINDS:
            _err(errors, "REGISTRY_UNKNOWN_KEY",
                 f"links.{key} is not a known link kind "
                 f"({', '.join(LINK_KINDS)})", where)
            continue
        links[key] = _norm_str_list(value, where, f"links.{key}", errors)
    return links


def _norm_patterns(raw: Any, where: str, errors: List[dict]) -> List[dict]:
    """Patterns are regex strings (project-wide) or {pattern, file?} mappings.

    Every regex is compile-checked here so a malformed pattern is a registry
    error (BLOCKED), never a silently skipped detection.
    """
    out: List[dict] = []
    if raw is None:
        return out
    if not isinstance(raw, list):
        _err(errors, "REGISTRY_BAD_TYPE", "patterns must be a list", where)
        return out
    for i, entry in enumerate(raw):
        file_scope = None
        if isinstance(entry, str):
            pattern = entry
        elif isinstance(entry, dict):
            pattern = entry.get("pattern")
            file_scope = entry.get("file")
            unknown = set(entry) - {"pattern", "file"}
            if unknown:
                _err(errors, "REGISTRY_UNKNOWN_KEY",
                     f"patterns[{i}] unknown key(s): {', '.join(sorted(unknown))}",
                     where)
            if file_scope is not None and (
                    not isinstance(file_scope, str) or not file_scope.strip()):
                _err(errors, "REGISTRY_BAD_TYPE",
                     f"patterns[{i}].file must be a non-empty string", where)
                file_scope = None
        else:
            _err(errors, "REGISTRY_BAD_TYPE",
                 f"patterns[{i}] must be a regex string or a "
                 f"{{pattern, file?}} mapping", where)
            continue
        if not isinstance(pattern, str) or not pattern.strip():
            _err(errors, "REGISTRY_BAD_TYPE",
                 f"patterns[{i}].pattern must be a non-empty regex string", where)
            continue
        try:
            re.compile(pattern)
        except re.error as exc:
            _err(errors, "REGISTRY_BAD_PATTERN",
                 f"patterns[{i}] is not a valid regex: {exc}", where)
            continue
        out.append({"pattern": pattern, "file": file_scope})
    return out


def _norm_history(raw: Any, where: str, errors: List[dict]) -> List[dict]:
    out: List[dict] = []
    if raw is None:
        return out
    if not isinstance(raw, list):
        _err(errors, "REGISTRY_BAD_TYPE", "history must be a list", where)
        return out
    for i, entry in enumerate(raw):
        ew = f"{where}.history[{i}]"
        if not isinstance(entry, dict):
            _err(errors, "REGISTRY_BAD_TYPE",
                 "history entries must be mappings", ew)
            continue
        status = entry.get("status")
        if status not in DEBT_STATUSES:
            _err(errors, "REGISTRY_BAD_ENUM",
                 f"history status must be one of {', '.join(DEBT_STATUSES)}, "
                 f"got {status!r}", ew)
            continue
        date = _norm_date(entry.get("date"), ew, "date", errors)
        if date is None:
            continue
        evidence = _norm_str_list(entry.get("evidence"), ew, "evidence", errors)
        out.append({"status": status, "date": date, "evidence": evidence})
    return out


def _validate_debt(raw: Any, index: int, seen_ids: set,
                   errors: List[dict]) -> Optional[dict]:
    where = f"debts[{index}]"
    if not isinstance(raw, dict):
        _err(errors, "REGISTRY_BAD_TYPE", "debt item must be a mapping", where)
        return None
    for field in DEBT_REQUIRED:
        if field not in raw:
            _err(errors, "REGISTRY_MISSING_FIELD",
                 f"required field '{field}' is missing", where)
    item_id = raw.get("id")
    if isinstance(item_id, str) and _ID_RE.match(item_id):
        if item_id in seen_ids:
            _err(errors, "REGISTRY_DUPLICATE_ID",
                 f"duplicate debt id '{item_id}'", where)
        seen_ids.add(item_id)
        where = f"debts[{index}]({item_id})"
    else:
        _err(errors, "REGISTRY_BAD_ID",
             f"id must match {_ID_RE.pattern}, got {item_id!r}", where)
        item_id = None
    for field in ("title", "owner", "fix_condition"):
        value = raw.get(field)
        if field in raw and (not isinstance(value, str) or not value.strip()):
            _err(errors, "REGISTRY_BAD_TYPE",
                 f"{field} must be a non-empty string", where)
    priority = raw.get("priority")
    if "priority" in raw and priority not in PRIORITIES:
        _err(errors, "REGISTRY_BAD_ENUM",
             f"priority must be one of {', '.join(PRIORITIES)}, "
             f"got {priority!r}", where)
    status = raw.get("status")
    if "status" in raw and status not in DEBT_STATUSES:
        _err(errors, "REGISTRY_BAD_ENUM",
             f"status must be one of {', '.join(DEBT_STATUSES)}, "
             f"got {status!r}", where)
    created = _norm_date(raw.get("created"), where, "created", errors) \
        if "created" in raw else None
    review = _norm_date(raw.get("review_date"), where, "review_date", errors) \
        if "review_date" in raw else None
    if created and review and review < created:
        _err(errors, "REGISTRY_BAD_DATE",
             f"review_date {review} is before created {created}", where)
    unknown = set(raw) - set(DEBT_REQUIRED) - {
        "links", "patterns", "history", "resolution_evidence", "notes"}
    if unknown:
        _err(errors, "REGISTRY_UNKNOWN_KEY",
             f"unknown debt key(s): {', '.join(sorted(unknown))}", where)
    if item_id is None:
        return None
    return {
        "id": item_id,
        "title": (raw.get("title") or "").strip() if isinstance(raw.get("title"), str) else "",
        "priority": priority if priority in PRIORITIES else None,
        "owner": (raw.get("owner") or "").strip() if isinstance(raw.get("owner"), str) else "",
        "created": created,
        "fix_condition": (raw.get("fix_condition") or "").strip()
        if isinstance(raw.get("fix_condition"), str) else "",
        "review_date": review,
        "status": status if status in DEBT_STATUSES else None,
        "notes": raw.get("notes") if isinstance(raw.get("notes"), str) else None,
        "links": _norm_links(raw.get("links"), where, errors),
        "patterns": _norm_patterns(raw.get("patterns"), where, errors),
        "history": _norm_history(raw.get("history"), where, errors),
        "resolution_evidence": _norm_str_list(
            raw.get("resolution_evidence"), where, "resolution_evidence", errors),
    }


def _validate_exception(raw: Any, index: int, seen_ids: set,
                        errors: List[dict]) -> Optional[dict]:
    where = f"exceptions[{index}]"
    if not isinstance(raw, dict):
        _err(errors, "REGISTRY_BAD_TYPE", "exception item must be a mapping", where)
        return None
    for field in EXCEPTION_REQUIRED:
        if field not in raw:
            _err(errors, "REGISTRY_MISSING_FIELD",
                 f"required field '{field}' is missing", where)
    item_id = raw.get("id")
    if isinstance(item_id, str) and _ID_RE.match(item_id):
        if item_id in seen_ids:
            _err(errors, "REGISTRY_DUPLICATE_ID",
                 f"duplicate exception id '{item_id}'", where)
        seen_ids.add(item_id)
        where = f"exceptions[{index}]({item_id})"
    else:
        _err(errors, "REGISTRY_BAD_ID",
             f"id must match {_ID_RE.pattern}, got {item_id!r}", where)
        item_id = None
    for field in ("reason", "review_condition"):
        value = raw.get(field)
        if field in raw and (not isinstance(value, str) or not value.strip()):
            _err(errors, "REGISTRY_BAD_TYPE",
                 f"{field} must be a non-empty string", where)
    status = raw.get("status", "active")
    if status not in EXCEPTION_STATUSES:
        _err(errors, "REGISTRY_BAD_ENUM",
             f"status must be one of {', '.join(EXCEPTION_STATUSES)}, "
             f"got {status!r}", where)
        status = None
    created = _norm_date(raw.get("created"), where, "created", errors) \
        if "created" in raw else None
    expires = _norm_date(raw.get("expires"), where, "expires", errors) \
        if "expires" in raw else None
    if created and expires and expires < created:
        _err(errors, "REGISTRY_BAD_DATE",
             f"expires {expires} is before created {created}", where)
    for field in ("debt_id", "rule_id"):
        value = raw.get(field)
        if value is not None and (not isinstance(value, str) or not value.strip()):
            _err(errors, "REGISTRY_BAD_TYPE",
                 f"{field} must be a non-empty string", where)
    unknown = set(raw) - set(EXCEPTION_REQUIRED) - {"status", "debt_id", "rule_id", "notes"}
    if unknown:
        _err(errors, "REGISTRY_UNKNOWN_KEY",
             f"unknown exception key(s): {', '.join(sorted(unknown))}", where)
    if item_id is None:
        return None
    return {
        "id": item_id,
        "reason": (raw.get("reason") or "").strip() if isinstance(raw.get("reason"), str) else "",
        "created": created,
        "expires": expires,
        "review_condition": (raw.get("review_condition") or "").strip()
        if isinstance(raw.get("review_condition"), str) else "",
        "status": status,
        "debt_id": raw.get("debt_id") if isinstance(raw.get("debt_id"), str) else None,
        "rule_id": raw.get("rule_id") if isinstance(raw.get("rule_id"), str) else None,
        "notes": raw.get("notes") if isinstance(raw.get("notes"), str) else None,
    }


def load_debt_registry(path: Any) -> dict:
    """Parse + structurally validate a debt registry file.

    Returns {"ok": bool, "errors": [...], "debts": [...], "exceptions": [...],
             "path": str}. ok is True ONLY when the file parsed and EVERY
    structural check passed — a partially valid registry is never scanned
    (fail-closed, EQ-08).
    """
    errors: List[dict] = []
    p = Path(path)
    result = {"ok": False, "errors": errors, "debts": [], "exceptions": [],
              "path": str(p)}
    if yaml is None:
        _err(errors, "REGISTRY_YAML_MISSING",
             "PyYAML is required to parse the debt registry", "$")
        return result
    try:
        text = p.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        _err(errors, "REGISTRY_ENCODING_ERROR",
             "registry is not valid UTF-8; re-save as UTF-8", "$")
        return result
    except OSError as exc:
        _err(errors, "REGISTRY_READ_ERROR", f"cannot read registry: {exc}", "$")
        return result
    try:
        loader = _AegisSafeLoader(text)
        try:
            raw = loader.get_single_data()
        finally:
            loader.dispose()
    except yaml.YAMLError as exc:
        _err(errors, "REGISTRY_PARSE_ERROR",
             f"YAML parse failed (safe loader only): {exc}", "$")
        return result
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        _err(errors, "REGISTRY_BAD_TYPE",
             "registry root must be a mapping", "$")
        return result
    unknown = set(raw) - {"version", "debts", "exceptions"}
    if unknown:
        _err(errors, "REGISTRY_UNKNOWN_KEY",
             f"unknown registry key(s): {', '.join(sorted(unknown))}", "$")
    version = raw.get("version", REGISTRY_VERSION)
    if version != REGISTRY_VERSION:
        _err(errors, "REGISTRY_BAD_VERSION",
             f"unsupported registry version {version!r} "
             f"(expected {REGISTRY_VERSION})", "$")
    debts_raw = raw.get("debts", [])
    exc_raw = raw.get("exceptions", [])
    if not isinstance(debts_raw, list):
        _err(errors, "REGISTRY_BAD_TYPE", "debts must be a list", "$")
        debts_raw = []
    if not isinstance(exc_raw, list):
        _err(errors, "REGISTRY_BAD_TYPE", "exceptions must be a list", "$")
        exc_raw = []
    # Ids are globally unique across debts AND exceptions: they share one
    # namespace in linkage refs (debt_id) and identity anchors, so a collision
    # across kinds is ambiguous and rejected (fail-closed).
    seen_ids: set = set()
    debts = []
    for i, entry in enumerate(debts_raw):
        item = _validate_debt(entry, i, seen_ids, errors)
        if item is not None:
            debts.append(item)
    exceptions = []
    for i, entry in enumerate(exc_raw):
        item = _validate_exception(entry, i, seen_ids, errors)
        if item is not None:
            exceptions.append(item)
    result["debts"] = debts
    result["exceptions"] = exceptions
    result["ok"] = not errors
    return result