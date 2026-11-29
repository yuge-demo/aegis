# ADR-0009 — Data & Security Governance (WP-F)

- **Status:** accepted
- **Date:** 2026-11-29
- **Deciders:** AEGIS core (WP-F work package, agent: hermes)
- **Rules operationalized:** EQ-11 (security and trust boundaries), EQ-06
  (deletion governance / recovery paths), EQ-08 (error classification and
  fail-closed fallbacks), EQ-05 (single authority per business rule),
  EQ-14 (evidence-based completion)

## Context

EQ-11 requires security-sensitive changes to carry negative tests and secret
scanning evidence, and forbids weakening security controls to make a check
pass. EQ-06 requires every destructive data operation to have governed
approval and a recovery path. Before WP-F neither rule had a machine-checkable
carrier: secrets, vulnerable dependencies, dangerous code patterns and
destructive migrations were invisible to the gate pipeline.

Three constraints shaped the design:

1. **Universality.** AEGIS governs heterogeneous projects. Vulnerability
   intelligence and detection rules must be generic data/patterns, never
   hardcoded to one framework, language or vendor.
2. **Frozen core.** The unified config schema rejects unknown fields and the
   engine registry is frozen; a new checker must attach without modifying
   either.
3. **Fail-closed trust.** A security checker that reports PASS when it could
   not actually check is worse than no checker: missing tools, unreadable
   manifests and undeterminable versions must never resolve to PASS.

## Decision

### 1. Opt-in registry, standalone domain checker

`scripts/security-check.py` follows the domain-checker contract exactly
(`scan --config <aegis-project.yaml> [--registry PATH] [--json]`, frozen
`core.loader.load_config_or_raise` bootstrap). Configuration lives in an
**opt-in** registry at
`<project_root>/.aegis/governance/registries/security.yaml` — not in the
frozen project schema:

- registry absent → `SKIPPED`, exit 0 (explicitly *not* a PASS; reason recorded)
- registry / advisory DB / config malformed → `BLOCKED`, exit 4
- present → evaluate; artifact always written to
  `<project_root>/.aegis/assessments/security/security-scan.json`

Exit codes: 0 = COMPLETED / COMPLETED_WITH_FINDINGS (non-blocking) / SKIPPED;
2 = ≥1 blocking finding; 3 = UNKNOWN findings, nothing blocking; 4 = BLOCKED.
Precedence: BLOCKED > blocking > UNKNOWN > findings > clean. Every sub-scan
(secrets, advisories, code patterns, migrations, data deletion) is
independently toggleable; all disabled → SKIPPED. Unknown registry keys are
rejected (fail-closed).

### 2. Secret scanning: built-in always, gitleaks additive

The built-in scanner (generic patterns: AWS key ids, private-key headers,
credential assignments, high-entropy literals with placeholder exclusions)
**always runs**. When `gitleaks` is installed it is shelled out additively
(`detect --no-git --source … --report-format json --redact --exit-code 0`)
and findings are merged/deduplicated by (file, line) with per-scanner
attribution. Absent/failing gitleaks is a recorded Tier-2 fallback reason in
the artifact — never a silent PASS (EQ-08). Detected secrets are blocking.

**Redaction invariant:** secret values never appear in findings, stdout or
the artifact. Built-in evidence carries only a sha256 fingerprint prefix;
gitleaks runs with `--redact` and its Secret/Match fields are never copied.

### 3. Generic advisory matching (data, not code)

Advisory intelligence is YAML data (`governance/advisories/*.yaml`, shipped
sample uses fictional packages) with entries
`{advisory_id, package, ecosystem, affected_versions, severity, …}`.
Matching is purely `(ecosystem, package, version-range)` against *declared*
dependencies collected generically from `package.json` (npm),
`requirements*.txt` (pypi), `pom.xml` (maven), `go.mod` (go) and
`modules[].allowed_dependencies` (internal module ids). A project finding is
formed **only on an actual match**. Version ranges support
`< <= > >= = == !=`, comma-AND and list-OR; `*` matches all.

Fail-closed edges: declared version undeterminable (unpinned, `latest`,
`workspace:*`, `${property}`) → UNKNOWN, never a fabricated match or silent
PASS; unreadable manifest → UNKNOWN; manifest families discovered but not yet
parsed (Pipfile, pyproject.toml, Gradle, Cargo, Gemfile, composer, csproj,
packages.config, ivy) → one aggregated UNKNOWN coverage finding.
critical/high matches are blocking; medium/low are review findings.

### 4. High-risk code patterns

Cross-language syntax signals: `eval(`/`exec(`, disabled TLS verification
(`verify=False`, `rejectUnauthorized: false`, `NODE_TLS_REJECT_UNAUTHORIZED=0`,
`InsecureSkipVerify: true`). Every hit is a blocking HIGH_RISK_CODE finding:
the checker cannot prove input trustworthiness statically, so uncertainty
resolves against the project. Hardcoded credentials are owned exclusively by
the secret scanner (EQ-05 single authority).

### 5. Migration / DDL risk and data-deletion stub

SQL files are parsed read-only (comments stripped, statements split outside
quotes; nothing is executed against any database):

- `DROP TABLE/DATABASE/SCHEMA`, `ALTER … DROP COLUMN`, `TRUNCATE` →
  MIGRATION_DESTRUCTIVE (blocking, EQ-06)
- column type changes → MIGRATION_TYPE_NARROWING (blocking) when provably
  smaller against scanned CREATE TABLE DDL (size lattice + generic integer
  widening rank); UNKNOWN when the prior type or compatibility is
  undeterminable
- destructive file without a detectable rollback (`*.down.sql` / `U*__`
  undo / `rollback/` sibling / inline `-- rollback` marker) →
  MIGRATION_NO_ROLLBACK review finding
- `DELETE FROM` without WHERE → DATA_DELETION_UNBOUNDED (blocking)
- `DELETE FROM` with WHERE → DATA_DELETION_IMPACT **stub**: impact analysis
  is not implemented; the finding demands manual review of row scope, FK
  cascades and backup. It never claims an assessment it cannot make.

Migration order is approximated by sorted relative path (V1/V2, 001/002 …);
cross-file type history beyond scanned CREATE TABLE DDL is not reconstructed.
`migration_roots` may restrict discovery; a configured root that does not
exist is BLOCKED (fail-closed).

### 6. Bounded, read-only discovery

File traversal is deterministic (sorted), skips VCS/build/dependency
directories and the project's own `.aegis` dir, refuses symlinks, caps file
size (2 MB) and skips binaries. No network, no execution of project code.

## Consequences

- Projects opt in by copying `governance/registries/security.yaml`; absence
  is a visible SKIPPED, so gates can distinguish "not configured" from
  "clean".
- Registration into the frozen engine registry is deferred to the parent
  batch: `checker_id=security`, `script=security-check.py`,
  `args=["scan","--config","{config}"]`, `required=false`,
  `requires_technology=null`, `scan_checker=false`,
  `artifact_relpath=.aegis/assessments/security/security-scan.json`.
- Advisory coverage is honest about its limits: unparsed manifest families
  surface as UNKNOWN instead of silent non-coverage. Extending coverage is a
  data/parser addition, not a rule change.
- The data-deletion impact stub is deliberate scope control (EQ-16): real
  impact analysis needs schema/FK/row-count intelligence that does not exist
  yet; the stub forces human review instead of faking a verdict.
- Pattern-based detection can false-positive on test fixtures and
  placeholders; conservative placeholder exclusions are documented in
  `core/security/secrets.py`, and governed exceptions (EQ-15) remain the
  escape hatch — never weakening the rules themselves.

## Verification (executed)

- Own suite: `python3 -m unittest tests.test_security_check -v` →
  **42 tests, OK** (real subprocess runs against tempfile projects; covers
  blocking secrets + redaction, gitleaks present/absent/failing, advisory
  match / no-match / UNKNOWN, shipped-sample maven + module matches,
  malformed advisory DB, destructive DDL, rollback detection, type
  narrowing, UNKNOWN type change, unbounded/bounded DELETE, high-risk code,
  registry absent/malformed/all-disabled, clean PASS, `--json` artifact
  equality, migration_roots, fail-closed manifest coverage).
- Canonical: `cd .aegis && python3 -m unittest discover -s tests -t .` →
  **1260 tests, OK (skipped=6)**, exit 0.
- Frozen files untouched (git status shows additions only).
- Smoke evidence: synthetic AWS-key/password/eval fixture → exit 2 with
  blocking findings; raw secret values verified absent from stdout and
  artifact.