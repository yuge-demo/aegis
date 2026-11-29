# B4 Task Context — Mapper Shared Infrastructure & SQL Semantic Classification

- **task_id**: `aegis-v11-b4-mapper-semantic`
- **agent**: hermes
- **risk_tier**: medium
- **blast_radius**: module (mapper-check.py + additive schema; frozen gate/arch helpers untouched)
- **hard_triggers**: [] (no auth/funds/state-machine/persisted-schema break; git-reversible)
- **base_commit**: `cf3cc1c` (B3 report; github feature HEAD verified, ahead/behind 0/0)
- **branch**: `feature/aegis-v1.1-workflow-readiness`

## Objective
Generic Mapper governance: eliminate UNKNOWN noise, shared base-table false positives,
and SQL field-name-as-table misjudgment in real RuoYi-shaped projects. NO RuoYi/business
hardcoding.

## Applicable rules (MUST)
- **EQ-02** cohesion: shared-read / system-table / SQL-affix logic as separate helpers.
- **EQ-05** single owner: reuse arch-check ownership helpers; do not reimplement; frozen
  gate/baseline contracts unchanged.
- **EQ-08** error classification: parse failure / undeterminable target → UNKNOWN with
  reason (Tier-2 safe fallback logged), never silent PASS.
- **EQ-09** evidence: pre-fix reproduction + new fixtures + canonical green + ad-hoc.
- **EQ-10** additive schema: optional fields, schema_version stays 1, reject policy intact.
- **EQ-11** security: no whitelist masking real cross-module WRITE.
- **EQ-14** Gate 3 diff review: only mapper-check.py + schema + tests touched.

## N/A
- EQ-06: no file deletion/renames (additive).

## Design decisions
See ADR-0003 (D1 additive mapper settings; D2 shared-read READ-only exemption;
D3 system-table fail-closed; D4 _flatten MyBatis affixes + UPDATE assignment boundary +
explicit schema isolation; D5 compliant-like SHARED_READ/SYSTEM_READ, UNKNOWN reasons).

## Verification plan
1. Pre-fix repro (scratch/b4-repro.py + b4-field-hunt.py): shared/system UNKNOWN noise +
   637 field-name READ refs confirmed.
2. New fixtures: shared read OK / shared write blocked / non-shared cross-module /
   system read / field-name / CTE / JOIN / UNION / INSERT-SELECT / UPDATE-DELETE /
   dynamic UNKNOWN / multi-schema / multi-checker gate consumption.
3. Canonical `python3 -m unittest discover -s tests -t .` (preserve all existing mapper
   tests). Count reconciliation (verified by `grep -c 'def test_'`): pre-B4 = 103 mapper
   tests; B4 added 19 (`TestB4MapperSemantic`) → 122; B4 historical closure added 7
   (`TestB4DynamicAffixClosure`: `<foreach>` open/close + complex `<trim>`
   prefixOverrides/suffixOverrides) → 129. The earlier "138" figure in this Gate-1
   estimate was a miscount and is superseded by the verified 103 + 19 = 122 (B4 delivery)
   and 129 (post-closure). Canonical suite: 808 (post-B3) + 19 = 827 (post-B4) + 7 = 834.
4. Ad-hoc OS-temp hermes-verify- real mapper-check.py subprocess + cleanup.
5. Real read-only A/B budget-server/zichan (DERIVED-B4): UNKNOWN count/reasons,
   CROSS_MODULE_READ/WRITE, parse success, gate classification, artifact compatibility.

## Changed files (planned)
- `.aegis/scripts/mapper-check.py`
- `.aegis/schema/aegis-project.schema.yaml`
- `.aegis/tests/test_mapper_check.py`
- `.aegis/governance/adr/ADR-0003-b4-mapper-semantic.md` (NEW)
- `docs/aegis-v1.1-b4-task-context.md` (NEW)
- `docs/aegis-v1.1-b4-mapper-semantic-report.md` (NEW, report commit)

## Git
feat(aegis): support shared mapper infrastructure (code) + independent report commit;
push feature branch; no amend/main/merge/tag. Stop after delivery; no auto-B5.
