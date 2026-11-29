"""High-risk code pattern detection for WP-F (generic, language-agnostic).

Conservative, fail-closed rules: dynamic code execution (eval/exec), disabled
TLS certificate verification, and hardcoded credentials (the latter are owned
by ``secrets.py`` — single authority, EQ-05). Every hit is a blocking
HIGH_RISK_CODE finding requiring review or a governed exception; the checker
cannot prove input trustworthiness statically, so uncertainty resolves against
the project, never to a silent PASS.

No framework targeting: patterns are plain cross-language syntax signals.
"""

from __future__ import annotations

import re
from typing import Dict, List

# (rule_id, description, compiled pattern)
HIGH_RISK_PATTERNS = [
    (
        "SEC-CODE-EVAL",
        "dynamic code/command execution (eval/exec) — verify no untrusted input reaches it",
        re.compile(r"\b(?:eval|exec)\s*\("),
    ),
    (
        "SEC-CODE-TLS-PY",
        "TLS certificate verification disabled (verify=False)",
        re.compile(r"\bverify\s*=\s*False\b"),
    ),
    (
        "SEC-CODE-TLS-NODE",
        "TLS certificate verification disabled (rejectUnauthorized: false)",
        re.compile(r"\brejectUnauthorized\s*:\s*false\b"),
    ),
    (
        "SEC-CODE-TLS-ENV",
        "NODE_TLS_REJECT_UNAUTHORIZED set to 0 (process-wide TLS verification disabled)",
        re.compile(r"NODE_TLS_REJECT_UNAUTHORIZED\s*[=:]\s*['\"]?0"),
    ),
    (
        "SEC-CODE-TLS-GO",
        "TLS certificate verification disabled (InsecureSkipVerify: true)",
        re.compile(r"\bInsecureSkipVerify\s*:\s*true\b"),
    ),
]

# Extensions where executable-code patterns apply (config/data files excluded).
CODE_EXTENSIONS = frozenset(
    {
        ".py", ".pyi", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs",
        ".java", ".kt", ".kts", ".scala", ".groovy", ".go", ".rs",
        ".rb", ".php", ".cs", ".c", ".h", ".cpp", ".cc", ".hpp",
        ".m", ".mm", ".swift", ".sh", ".bash", ".zsh", ".ps1",
        ".vue", ".svelte",
    }
)


def scan_code(source_files) -> List[Dict]:
    """Return blocking HIGH_RISK_CODE findings for the given source files."""
    findings = []
    for sf in source_files:
        if sf.path.suffix.lower() not in CODE_EXTENSIONS:
            continue
        for rule_id, description, pattern in HIGH_RISK_PATTERNS:
            for m in pattern.finditer(sf.text):
                line = sf.text.count("\n", 0, m.start()) + 1
                findings.append(
                    {
                        "rule_id": rule_id,
                        "category": "code-pattern",
                        "classification": "HIGH_RISK_CODE",
                        "severity": "high",
                        "blocking": True,
                        "file": sf.rel,
                        "line": line,
                        "evidence": description,
                    }
                )
    return sorted(findings, key=lambda f: (f["file"], f["line"], f["rule_id"]))