# ADR-0001 — Logical Module Topology & Multi-Prefix Classification (B2)

- Status: Accepted (implemented on feature/aegis-v1.1-workflow-readiness)
- Date: 2026-11-29
- Deciders: Hermes Senior Engineer (B2 card)
- Supersedes: none. Extends the P1 frozen config schema additively.

## Context

The Architecture Checker conflated a **physical Maven module** (`module_path`)
with a **logical business module** (`module_id`). `collect_java_files` gathered
files from each module's `source_roots` but assigned ownership by the longest
containing `module_path`, first match wins. When several logical modules share
one physical `module_path` (a single Maven jar split into business sub-domains),
the first configured module absorbed every file and the rest reported
`MODULE_EMPTY`. Ownership also depended on configuration iteration order.

Separately, `Module.package_prefix` was singular: a logical module spanning
several package roots (service / service.impl / mapper / domain) could not be
expressed without inventing sibling modules.

## Decision

### D1 — Ownership by source_roots, not module_path

`collect_java_files` assigns each `.java` file to the module whose **declared
source_root most specifically contains it** (longest containing source_root,
path-segment boundary aware). Consequences:

- One physical `module_path` may declare many logical modules, each with its
  own `source_roots`; files route by source_root specificity, never by config
  order or by `module_path`.
- Overlapping source_roots of **different** specificity resolve deterministically
  to the longest (most specific) root.
- A file contained by source_roots of **equal** specificity belonging to
  **different** modules is `SOURCE_ROOT_AMBIGUOUS` → the scan is BLOCKED
  (fail-closed). No silent selection.
- Files under no declared source_root are never collected and never attributed
  to the nearest Maven module.
- Maven discovery (`discover_maven`) remains structural evidence only; physical
  structure and logical module identity are both preserved.

### D2 — package_prefixes (additive schema extension)

`Module` gains `package_prefixes: list[str]`. `package_prefix` (singular) is
retained unchanged. Effective prefixes = **explicit union** of the singular
value and the plural list (deduplicated, deterministically ordered). When both
are present they merge by union — never silent override; the rule is documented
here and in the schema comment.

Classification matches the **longest segment-boundary** prefix
(`pkg == prefix` or `pkg.startswith(prefix + ".")`), so `com.example.service`
never matches `com.example.services`. Many prefixes may map to one logical
module. An identical effective prefix claimed by **two different** modules is
`PACKAGE_PREFIX_CONFLICT` (semantic validation) → config rejected.

### D3 — Schema freeze compatibility strategy

The P1 schema is frozen at `schema_version: 1`, `unknown_fields_policy: reject`.
This change is **strictly additive**: one new optional field
`modules[].package_prefixes` (default `[]`). No existing field changes type,
requirement, enum or semantics; `schema_version` stays `1` and its enum stays
`[1]`, so every existing v1 configuration (singular `package_prefix`, or no
prefix) loads byte-for-byte identically. Bumping to `schema_version: 2` was
rejected because it would invalidate all deployed v1 configs and contradict the
backward-compatibility requirement. The additive extension is recorded by this
ADR per the change process; a future breaking change still requires a version
bump.

## Compatibility

- Singular `package_prefix` configs: unchanged behavior (effective set = {prefix}).
- Plural-only configs: now valid (previously `UNKNOWN_FIELD`).
- Both present: union merge (D2).
- Single-physical-module projects: ownership unchanged when source_roots are
  disjoint or uniquely containing (the common case); the longest-source_root
  rule reproduces the old longest-module_path result for non-shared paths.
- Frozen consumer contracts (gate-check stdout markers, baseline-check
  phase2.1-scan.json summary/findings shape) are untouched.

## Consequences

- Positive: logical sub-domains in one Maven jar scan correctly; multi-root
  modules expressible; ambiguous ownership fails closed instead of silently
  mis-attributing.
- Cost: one new optional schema field + two new diagnostic codes
  (`PACKAGE_PREFIX_CONFLICT` config-level, `SOURCE_ROOT_AMBIGUOUS` scan-level).
- No business names (RuoYi/budget/contract) enter Core; all fixtures neutral.