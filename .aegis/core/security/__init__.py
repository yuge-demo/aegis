"""Data & Security Governance helpers (AEGIS v1.1 WP-F, ADR-0009).

Generic, project-aware security scanning building blocks consumed by
``scripts/security-check.py``:

- ``files``          — bounded, read-only project file discovery (no execution)
- ``secrets``        — built-in secret patterns + entropy, optional gitleaks
- ``advisories``     — generic YAML advisory DB matched to declared dependencies
- ``code_patterns``  — high-risk code patterns (eval/exec, disabled TLS, ...)
- ``migrations``     — SQL migration risk (destructive ops, type narrowing,
                       rollback presence) + data-deletion impact stub
- ``registry``       — opt-in ``security.yaml`` registry loading (fail-closed)

Design invariants (same family as core/loader.py):
- Stdlib only, except PyYAML which is the single pre-existing AEGIS dependency.
- No project-specific knowledge: no framework names baked into matching logic,
  no hardcoded table/package owners. Advisory intelligence is DATA (YAML).
- Nothing here executes project code. External tools (gitleaks) are invoked as
  argv vectors only, and their absence/failure degrades to the built-in
  scanner with a recorded reason — never to a silent PASS.
- Secret VALUES are never emitted: findings carry redacted evidence plus a
  sha256 fingerprint for de-duplication.
- Uncertain results are UNKNOWN, never PASS (fail-closed).
"""

__all__ = ["files", "secrets", "advisories", "code_patterns", "migrations", "registry"]