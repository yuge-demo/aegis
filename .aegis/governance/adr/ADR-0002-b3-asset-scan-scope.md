# ADR-0002 — Asset Scan Scope Governance (B3)

- Status: Accepted (implemented on feature/aegis-v1.1-workflow-readiness)
- Date: 2026-11-29
- Deciders: Hermes Senior Engineer (B3 card)
- Supersedes: none. Extends the P1 frozen config schema additively (same
  mechanism as ADR-0001).

## Context

The Asset Checker (`scripts/asset-check.py`) walked the entire project root and
pruned only a fixed build/VCS directory set (`EXCLUDE_DIRS`). Generated, backup
and release trees (`output/`, `backups/`, `backup/`, `dump/`, `release/`, `docs/`,
`.playwright-mcp/`, `.playwright-cli/`) were therefore scanned. On a real project
(budget-server) `output/backup-140-*.sql` entered the scan, costing ~25s of SQL
statement parsing and producing large amounts of `unknown` table-owner noise.
There was no project-level way to exclude a path or to limit the scan to explicit
asset roots.

## Decision

### D1 — Two additive optional asset checker settings

`governance.checker_settings.asset` gains two optional list-of-path fields:

- `exclude_paths: list[path]` (default `[]`) — project-root-relative paths whose
  subtree is excluded from asset discovery.
- `asset_roots: list[path]` (default `[]`) — project-root-relative roots that
  LIMIT asset discovery. When non-empty, discovery walks ONLY these roots
  (explicit scope wins over default whole-tree discovery).

Both are resolved against the project root and containment-checked; an escaping
entry is reported explainably and never silently applied. They flow through the
existing generic `checker_settings` materialization (loader) and generic schema
walk (validator); `Governance.checker_settings` already carries them, so no model
field, loader code or validator code change is required.

### D2 — Default generated/backup/release exclusion, path-boundary safe

A new `DEFAULT_SCAN_EXCLUDE_DIRS` set (`output`, `backups`, `backup`, `dump`,
`release`, `docs`, `.playwright-mcp`, `.playwright-cli`) is pruned during the
walk by EXACT directory-name match at a path boundary — never a basename glob
(`*backup*` would wrongly prune a real `my_backup_service` business directory).
The pre-existing build/VCS `EXCLUDE_DIRS` pruning is unchanged.

### D3 — Explicit declaration overrides default exclusion

Default exclusion is suppressed for any subtree an project explicitly declares:

- under a configured `asset_roots` entry (explicit inclusion wins — fixture D), or
- under a declared module `source_roots` / `test_roots` / `mapper_roots`.

So a directory named `backup` that a module declares as a formal migration root
keeps its SQL/DDL scanned (card §2 special note). Real business SQL, DDL,
migrations and test fixtures are never excluded by a name heuristic alone.
`exclude_paths` is an explicit user exclusion and always applies (it is the
user's stated intent, matched by path boundary, not by name).

### D4 — Explainability

Every exclusion is recorded with its path, rule and reason; scan statistics
(`discovered_files`, `scanned_files`, `excluded_files`, `skipped_files`,
`bytes_scanned`, `elapsed_ms`, `unknown_references`, `resolved_references`) are
emitted so a large backup tree is provably NOT read (bytes_scanned stays small).

### D5 — Schema freeze compatibility strategy

Strictly additive: two new optional fields under `checker_settings.asset`, both
default `[]`. No existing field changes type, requirement, enum or semantics;
`schema_version` stays `1` (enum `[1]`). Every existing v1 config loads
byte-for-byte identically (absent fields default to `[]`, reproducing the old
whole-tree behavior minus the new default generated/backup pruning). A breaking
change still requires a version bump. Recorded by this ADR per the change
process, following ADR-0001.

## Compatibility

- Configs without the new fields: discovery unchanged except the new default
  generated/backup/release pruning (D2); declared module roots stay protected (D3).
- Frozen consumer contracts untouched: gate-check stdout markers, baseline-check
  legacy artifact keys, Finding Lifecycle, afid1 identity, gate-check.py,
  Mapper / Architecture / Health checkers are NOT modified.
- Coverage evidence (B3-C) adds a top-level `coverage_complete` mirror consistent
  with `summary.coverage_complete`; the Baseline Lifecycle safety guard
  (`freshness._checker_completeness`, requires `coverage_complete is True`) is
  NOT relaxed — it is fed the corrected signal.

## Consequences

- Positive: generated/backup/release trees no longer scanned or parsed; explicit
  scope control; explainable exclusions; provable performance via real large-file
  fixtures.
- Cost: two new optional schema fields; a default-exclude directory set; scan
  statistics and per-module coverage metadata in the asset artifact (additive).
- No business names (RuoYi/budget/contract) enter Core; all fixtures neutral.