# Post-Change Documentation Impact Review

## Trigger
After implementation and relevant verification, before final commit and task completion for non-trivial changes:
business capability, module/API/data boundary, schema/migration, dependency/configuration, security/operations,
structural refactor or material architecture decision.

Pure formatting, typo-only, isolated styling and trivial local fixes may skip unless broader impact appears.

## Evidence
Inspect task-scoped `git status --short`, `git diff`, `git diff --cached`, `git diff HEAD`, added/deleted/renamed files,
migrations, dependency manifests, configuration and affected tests. Exclude unrelated user changes.

## Impact-to-artifact mapping
| Verified change | Authoritative artifact |
|---|---|
| Product purpose/users/business scope/system boundary | `.aegis/PROJECT.md` |
| Module responsibility/public interface/data ownership | `.aegis/architecture/module-map.md` |
| Observed dependency edge/cycle | `.aegis/architecture/dependency-map.md` |
| Architecture structure/runtime/deployment/quality strategy | affected arc42 view |
| Material design decision | new/superseding ADR |
| Verified build/test/lint/security command | `.aegis/project-contract.yaml` |
| Project security exposure/remediation | `.aegis/security/assessments/` |
| Material debt/exception | relevant dated assessment/register |

## Update
Update only affected authoritative records. Preserve history. Record repository revision and evidence where available.
Do not create ADRs for routine implementation choices. Do not infer architecture change from filenames or Git revision drift.

If no material knowledge changed, make no document edits and report `Documentation impact: none`.

## Verify and report
Check updated docs against source/tests/config/confirmed decisions and identify contradictions.
Final report: review status, impact, updated docs, checked-but-unchanged docs, evidence/revision and unresolved issues.
Never claim a review or update that did not occur.
