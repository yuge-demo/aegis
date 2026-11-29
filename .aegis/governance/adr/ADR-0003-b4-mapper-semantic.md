# ADR-0003 — B4 Mapper Shared Infrastructure & SQL Semantic Classification

- **Status**: Accepted
- **Date**: 2026-11-29
- **Batch**: AEGIS v1.1 B4 (task_id `aegis-v11-b4-mapper-semantic`)
- **Supersedes**: none (extends ADR-0001/0002 additive-schema precedent)

## Context

`mapper-check.py` (ARCH-003, v1.1.2-p2b2) flags every cross-module READ as
`CROSS_MODULE_READ` and every table without a declared owner as `UNKNOWN`. In real
RuoYi-shaped projects this produces three defect classes (reproduced pre-fix):

1. **Shared base-table false positives** — `sys_user`/`sys_dept`/`sys_dict_data` are
   read-shared infrastructure; a business module reading them is flagged
   `CROSS_MODULE_READ` (repro: `biz -> system.sys_user` READ).
2. **System-table noise** — `information_schema.tables` and `dual` have no business
   owner → `UNKNOWN` (repro: 2 UNKNOWN findings).
3. **Field-name-as-table misjudgment** — `_flatten` unfolds MyBatis `<set>`/`<where>`/
   `<trim>` by concatenating text but **drops the tag prefix/suffix**, so
   `UPDATE t <set>col=#{v},...</set>` flattens to `UPDATE t col=? , ...` (no `SET`).
   `_collect_table_scope` stops only at `SET`, so column names (`java_type`,
   `query_type`, …) are read as tables → **637 distinct column-like READ refs** across
   real budget/zichan mappers → UNKNOWN noise.

Frozen contracts that MUST NOT change: `gate-check.py` classify_gate("mapper") keys on
`ARCH_003_VIOLATION`/`CROSS_MODULE` stdout markers; exit 0/2/3/4; artifact `p3c-scan.json`;
ownership helpers reused from `arch-check.py` (EQ-05 single owner).

## Decision

### D1 — Additive optional mapper settings (schema_version stays 1)
Under `governance.checker_settings.mapper` (already a generic `type: map`):
- `shared_read_tables: list<string>` (default `[]`) — registered read-shared tables.
- `shared_read_modules: list<string>` (default `[]`) — module_ids authorized to read
  shared tables; every entry must reference a declared module.
- `system_tables: list<string>` (default `[]`) — extra system pseudo-tables beyond the
  built-in `information_schema` schema and `dual`.
Generic `_materialize_checker_settings` / `apply_defaults` / `Governance.checker_settings`
flow them with **zero Loader/Validator/Model code change** (B3 precedent).
`unknown_fields_policy: reject` unchanged.

### D2 — Shared-read semantics (READ-only exemption, never a write whitelist)
- A **READ** on a `shared_read_tables` entry by an authorized module → new classification
  `SHARED_READ` (compliant; increments compliant_count; emits NO gate marker).
- Authorization: `shared_read_modules` non-empty → only those modules; empty → all
  declared modules. An unknown module_id in `shared_read_modules` →
  `SHARED_READ_MODULE_UNKNOWN` structure finding (never silent).
- A **WRITE** on a shared table ALWAYS goes through normal ownership (`owner_map`):
  own → COMPLIANT; cross-module → ARCH_003_VIOLATION; no owner → UNKNOWN. Shared-read
  never masks a real cross-module write.
- Unregistered tables never become shared automatically. Table keys normalized via the
  existing `_norm_table` (bare, lowercase); schema isolation per D4.

### D3 — System-table recognition (fail-closed on write/unknown)
- Built-in: any `information_schema.<x>` (detected by the **raw schema prefix**, since
  `_norm_table` strips schema) and the `dual` pseudo-table; plus configured `system_tables`.
- A **READ** on a recognized system table → `SYSTEM_READ` (compliant; no gate marker).
- A **WRITE** on a system table, or an unrecognized system-schema access → `UNKNOWN`
  with an explicit reason (never silent PASS). Unsupported dialect is not guessed.

### D4 — SQL semantic classification accuracy
- **Root-cause fix**: `_flatten` honors MyBatis dynamic-tag SQL affixes — `<set>`→`SET`
  (strip trailing comma), `<where>`→`WHERE` (strip leading AND/OR), `<trim>`→
  prefix/suffix/prefixOverrides/suffixOverrides, `<foreach>`→open/close. Restoring the
  keywords lets the existing parser distinguish fields from tables (eliminates the
  field-name-as-table class). Include resolution / unresolved tracking unchanged.
- **Defense-in-depth**: UPDATE table-scope collection stops at an assignment boundary
  (a top-level `word =`), so even a genuinely `SET`-less UPDATE never consumes columns as
  tables; an undeterminable write target stays `UNKNOWN` (never downgraded to READ/PASS).
- **Schema isolation explicit**: ownership is keyed by the bare table name
  (schema-agnostic, config `owned_tables` are bare). `schema.table` resolves to its bare
  owner; the checker never guesses per-schema ownership. Documented + tested
  (multi-schema same-name fixture), not silently collapsed.
- CTE/JOIN/subquery/UNION/INSERT-SELECT/multi-table UPDATE/DELETE/REPLACE/MERGE/alias/
  dynamic `${table}`/include already supported (verified by battery); retained.

### D5 — Classification & evidence integrity
- `SHARED_READ`/`SYSTEM_READ` are compliant-like (no gate token). `UNKNOWN` findings carry
  an explicit reason; parse failure is never downgraded to PASS (frozen fail-closed exits).
- New artifact keys are additive; `p3c-scan.json` baseline compatibility preserved.

## Consequences
- Real-project UNKNOWN noise and shared/system false positives drop without weakening
  write-ownership enforcement or the frozen gate.
- No RuoYi/business hardcoding: shared/system tables are config-driven; built-ins are
  generic SQL system objects (`information_schema`, `dual`).
- `_flatten` affix handling is a behavior change scoped to mapper-check; all 138 existing
  mapper tests must remain green (verified).
