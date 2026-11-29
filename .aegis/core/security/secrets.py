"""Secret detection for WP-F: built-in patterns + optional gitleaks integration.

Contract:
- The built-in scanner ALWAYS runs. gitleaks (if installed) is invoked as an
  additive scanner via an argv vector; its findings are merged/deduplicated.
- gitleaks absent / disabled / failing => recorded reason + built-in coverage.
  A missing tool is NEVER a silent PASS (fail-closed, EQ-08 Tier-2 fallback
  logs a WARN-equivalent reason into the artifact).
- Secret VALUES never leave this module inside findings: evidence is redacted
  and carries only a sha256 fingerprint prefix for de-duplication. gitleaks is
  invoked with ``--redact`` and its Secret/Match fields are never copied.

Patterns are generic (AWS key ids, private-key headers, credential assignments,
high-entropy literals). No project- or framework-specific knowledge.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import subprocess
import tempfile
from collections import Counter
from pathlib import Path
from typing import Dict, List, Optional, Tuple

# --- built-in patterns -------------------------------------------------------

AWS_KEY_RE = re.compile(r"\b(?:A3T[A-Z0-9]|AKIA|ASIA|ABIA|ACCA)[A-Z0-9]{16}\b")
PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY(?: BLOCK)?-----"
)
# Generic credential assignments: keyword = "value" / keyword: 'value'.
ASSIGN_RE = re.compile(
    r"""(?i)\b(api[_-]?key|apikey|secret[_-]?key|access[_-]?key(?:[_-]?id)?|"""
    r"""auth[_-]?token|access[_-]?token|refresh[_-]?token|client[_-]?secret|"""
    r"""password|passwd|pwd|secret|token)\b\s*[:=]\s*["']([^"'\n]{6,})["']"""
)
# High-entropy quoted literals (base64-ish charset, length >= 20).
ENTROPY_RE = re.compile(r"""["']([A-Za-z0-9+/=_\-]{20,})["']""")
ENTROPY_THRESHOLD = 4.5

# Obvious placeholders are not secrets (documented; conservative list).
_PLACEHOLDER_RE = re.compile(
    r"(?i)(example|changeme|change_me|your[_-]|placeholder|dummy|redacted|"
    r"xxxxx|\$\{|\{\{|^<.*>$|^none$|^null$|^todo$|^test$|^password$|^secret$|"
    r"^123456$|^https?://|^/|^\.?\.?/)"
)

_SEVERITY_RANK = {"critical": 3, "high": 2, "medium": 1, "low": 0}


def shannon_entropy(s: str) -> float:
    n = len(s)
    if n == 0:
        return 0.0
    return -sum((c / n) * math.log2(c / n) for c in Counter(s).values())


def _fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def scan_text(text: str) -> List[Dict]:
    """Return raw hits ``{rule_id, name, line, fingerprint}`` (no values)."""
    hits: List[Dict] = []
    seen = set()

    def add(rule_id: str, name: str, offset: int, value: str) -> None:
        line = _line_of(text, offset)
        fp = _fingerprint(value)
        key = (rule_id, line, fp)
        if key in seen:
            return
        seen.add(key)
        hits.append({"rule_id": rule_id, "name": name, "line": line, "fingerprint": fp})

    for m in AWS_KEY_RE.finditer(text):
        add("SEC-SECRET-AWS", "AWS access key id", m.start(), m.group(0))
    for m in PRIVATE_KEY_RE.finditer(text):
        add("SEC-SECRET-PRIVKEY", "private key header", m.start(), m.group(0))
    for m in ASSIGN_RE.finditer(text):
        value = m.group(2)
        if _PLACEHOLDER_RE.search(value):
            continue
        if len(set(value)) <= 2:
            continue
        add("SEC-SECRET-ASSIGN", f"hardcoded credential ({m.group(1)})", m.start(), value)
    for m in ENTROPY_RE.finditer(text):
        value = m.group(1)
        if _PLACEHOLDER_RE.search(value):
            continue
        if not (re.search(r"[A-Za-z]", value) and re.search(r"\d", value)):
            continue
        if shannon_entropy(value) >= ENTROPY_THRESHOLD:
            add("SEC-SECRET-ENTROPY", "high-entropy string literal", m.start(), value)
    return hits


def builtin_findings(source_files) -> List[Dict]:
    """Build blocking SECRET findings from the built-in scanner (redacted)."""
    findings = []
    for sf in source_files:
        for hit in scan_text(sf.text):
            critical = hit["rule_id"] in ("SEC-SECRET-AWS", "SEC-SECRET-PRIVKEY")
            findings.append(
                {
                    "rule_id": hit["rule_id"],
                    "category": "secret",
                    "classification": "SECRET_DETECTED",
                    "severity": "critical" if critical else "high",
                    "blocking": True,
                    "file": sf.rel,
                    "line": hit["line"],
                    "evidence": (
                        f"{hit['name']} detected; value REDACTED "
                        f"(sha256:{hit['fingerprint'][:16]})"
                    ),
                    "fingerprint": hit["fingerprint"],
                    "scanners": ["builtin"],
                }
            )
    return findings


# --- gitleaks integration ----------------------------------------------------


def run_gitleaks(
    project_root: Path, timeout_seconds: int = 120
) -> Tuple[Optional[List[Dict]], str]:
    """Shell out to gitleaks if present.

    Returns ``(findings_or_None, status_note)``. ``None`` means the tool was
    absent or failed; the caller MUST fall back to the built-in scanner and
    record the note (never a silent PASS). Findings are redacted: gitleaks runs
    with ``--redact`` and Secret/Match fields are never copied.
    """
    exe = shutil.which("gitleaks")
    if not exe:
        return None, "gitleaks not installed; built-in pattern scanner used (fallback)"
    with tempfile.TemporaryDirectory(prefix="aegis-security-gitleaks-") as td:
        report = Path(td) / "gitleaks-report.json"
        argv = [
            exe, "detect", "--no-git", "--source", str(project_root),
            "--report-format", "json", "--report-path", str(report),
            "--redact", "--exit-code", "0", "--no-banner",
            "--timeout", str(timeout_seconds),
        ]
        try:
            proc = subprocess.run(
                argv, capture_output=True, text=True, timeout=timeout_seconds + 60
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return None, f"gitleaks execution failed ({exc}); built-in scanner used (fallback)"
        if proc.returncode != 0:
            return None, (
                f"gitleaks exited {proc.returncode}; built-in scanner used (fallback)"
            )
        try:
            data = json.loads(report.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            return None, f"gitleaks report unreadable ({exc}); built-in scanner used (fallback)"
    if not isinstance(data, list):
        return None, "gitleaks report malformed; built-in scanner used (fallback)"
    findings = []
    root_resolved = project_root.resolve()
    for item in data:
        if not isinstance(item, dict):
            continue
        rule = str(item.get("RuleID") or "unknown")
        file_raw = str(item.get("File") or "")
        fp = Path(file_raw)
        if fp.is_absolute():
            try:
                file_raw = fp.resolve().relative_to(root_resolved).as_posix()
            except ValueError:
                pass  # outside the project root: keep as reported
        findings.append(
            {
                "rule_id": f"SEC-GITLEAKS-{rule}",
                "category": "secret",
                "classification": "SECRET_DETECTED",
                "severity": "critical" if rule == "private-key" else "high",
                "blocking": True,
                "file": file_raw,
                "line": int(item.get("StartLine") or 1),
                "evidence": (
                    f"gitleaks rule '{rule}': {item.get('Description') or 'secret detected'} "
                    "(secret REDACTED)"
                ),
                "fingerprint": str(item.get("Fingerprint") or ""),
                "scanners": ["gitleaks"],
            }
        )
    return findings, f"gitleaks used ({len(findings)} raw finding(s)); merged with built-in"


def merge_secret_findings(builtin: List[Dict], gitleaks: Optional[List[Dict]]) -> List[Dict]:
    """Deduplicate by (file, line); record every scanner that saw the secret."""
    by_key: Dict[Tuple[str, int], Dict] = {}
    for f in list(builtin) + list(gitleaks or []):
        key = (f["file"], f["line"])
        if key in by_key:
            cur = by_key[key]
            cur["scanners"] = sorted(set(cur["scanners"]) | set(f["scanners"]))
            if _SEVERITY_RANK[f["severity"]] > _SEVERITY_RANK[cur["severity"]]:
                cur["severity"] = f["severity"]
        else:
            by_key[key] = dict(f)
    return sorted(by_key.values(), key=lambda f: (f["file"], f["line"], f["rule_id"]))