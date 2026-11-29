# ADR-0006 — WP-C Interface and Contract Governance

- **Status**: Accepted
- **Date**: 2026-11-29
- **Batch**: AEGIS v1.1 Batch Build (task_id `aegis-v11-wpc-contract-governance`)
- **Supersedes**: none (additive; enforces UER-08 via the shared domain-checker
  contract and the WP-H engine registry)

## Context

UER-08 (API and Compatibility, MUST/high) requires public APIs, events and
messages to be treated as contracts, with consumers assessed before breaking
changes. Before WP-C this rule had only agent-semantic enforcement: nothing
mechanically compared a previous contract against its current form, nothing
listed which consumers a breaking change affects, and nothing verified that a
breaking change came with the version bump / migration metadata UER-08's
exception policy demands.

The master execution prompt (§WP-C) asks for a *contract governance checker*,
not an API management platform: parse mature standards (OpenAPI, JSON-Schema),
detect breaking changes, report consumer impact, validate compatibility
metadata, and link contracts to tests/findings/ADRs.

## Decision

Add a registry-driven, generic, fail-closed domain checker:

1. **Contract registry (opt-in project data).**
   `<project_root>/.aegis/governance/registries/contract.yaml` (override:
   `--registry`). Each contract declares a unique `id`, `kind`
   (`rest_api | rpc | dto | message_event | db_schema | file_format |
   third_party`), `version`, `producer` module, `consumers` list, and a spec
   reference (project-root-relative file path or inline document). Optional
   `previous_spec` enables breaking-change detection; `previous_version` +
   `compatibility.strategy: semver` enables version-bump enforcement;
   `links` carries traceability to contract tests, finding ids and ADR ids.
   Absent registry → SKIPPED exit 0 (opt-in, never a false gate); malformed
   registry → BLOCKED exit 4 (fail-closed, nothing evaluated). Structural
   validation reuses the frozen loader's construction-stage safety pre-passes
   (F-26 duplicate keys, P1.1.1 recursive aliases) — EQ-05, no parallel YAML
   hardening.

2. **Breaking-change detection by parsing mature standards.**
   `core/contract/diff.py` implements three deterministic engines:
   - OpenAPI 3.x: removed paths/operations/parameters/media types/response
     status codes; request-side required additions and property removals;
     response-side narrowing (property/required removal). Internal `$ref`
     resolution is chained and cycle-checked; dereferencing happens BEFORE
     any equality short-circuit so identical ref strings cannot hide a changed
     target schema.
   - JSON-Schema structural subset (dto / message_event / file_format / rpc
     payloads): removed properties, added required, type changes, enum
     narrowing, `additionalProperties` tightening, bound narrowing — recursive
     with pointer locations. Request/neutral vs response sides are
     distinguished (adding required breaks requests but only adds guarantees
     to responses).
   - db_schema (generic, dialect-agnostic tables document): dropped
     tables/columns, type-family narrowing (integer ranks, string capacities,
     decimal precision), nullable tightening, NOT NULL additions without
     default.
   Every change is classified BREAKING / ADDITIVE / RELAXATION / UNKNOWN.
   Swagger 2.0, composition keywords (allOf/anyOf/oneOf/not), external refs,
   unparseable types and any indeterminate implication produce UNKNOWN —
   never guessed, never dropped, never PASS.

3. **Consumer impact.** Each breaking-change finding names the declared
   consumers it affects; the artifact's `consumer_impact` section lists, per
   contract, the consumers (split into internal modules vs external systems)
   and the finding ids of every breaking/additive/unknown change.

4. **Version/compatibility metadata validation.** With `strategy: semver`,
   breaking changes require a major bump (minor bump in the 0.x series);
   violation is a blocking compatibility finding. Unparseable versions,
   missing `previous_version` and deprecation without a migration note are
   advisory findings. Traceability links are validated: missing test files,
   malformed/missing ADR ids produce advisory findings.

5. **Shared checker contract + engine registration.**
   `scripts/contract-check.py scan --config … [--registry …] [--json]`
   bootstraps through the frozen `core.loader.load_config_or_raise`, writes
   `.aegis/assessments/contract/contract-scan.json`
   (`execution_status`, `summary{scanned_files,findings_count,unknown_count}`,
   `findings[{id,severity,category,message,location}]`) and exits
   0 (COMPLETED / COMPLETED_WITH_FINDINGS / SKIPPED), 2 (blocking),
   3 (UNKNOWN), 4 (BLOCKED). Blocking dominates UNKNOWN. Finding identity is
   delegated to `core.finding.identity` (afid1, EQ-05). A standalone
   `compare --previous … --current … [--kind …] [--consumers …]` mode diffs
   two spec files directly for ad-hoc review. Engine registration:
   `checker_id='contract'`, `required=False`, `requires_technology=None`,
   `scan_checker=False` (registry presence, not file count, gates the scan).

## Consequences

- UER-08 gains a mechanical enforcement arm; breaking changes surface with
  consumer impact before merge instead of at runtime.
- No frozen file changes: Core models/loader/validator, schema, engine,
  gate-check and existing checkers/tests are untouched. The checker is a
  registry entry + script + own registry YAML, per ADR-0004's extension model.
- Scope limits (deliberate, not an API management platform): no external-file
  `$ref` resolution, no composition-keyword semantics, no Swagger 2.0, no
  runtime traffic/consumer discovery — consumers are declared, not inferred.
  Each limit fails closed to UNKNOWN/BLOCKED rather than guessing.
- The example registry (`governance/registries/contract.yaml`) is
  self-contained and evaluates clean; it is covered by the test suite.

## Verification

`tests/test_contract_check.py` — 83 tests, real subprocess execution against
tempfile fixture projects, real exit codes and on-disk artifacts (stdout
artifact asserted equal to disk artifact): API breaking changes (removed
operation/path/required request field, response narrowing, parameters),
DTO/event/file-format schema changes, db_schema migration risk, consumer
impact, registry absent=SKIPPED / malformed=BLOCKED, clean=COMPLETED,
additive=exit 0, semver bump enforcement, traceability links, fail-closed
UNKNOWN paths (missing/unparseable specs, Swagger 2.0, external/cyclic refs,
composition, kind/format mismatch), compare mode, and the shipped example
registry. Canonical suite: `python3 -m unittest discover -s tests -t .`.
