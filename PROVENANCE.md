# PROVENANCE.md — AEGIS v1.0.0

## Extraction History

AEGIS was extracted from the **zichan-0324** monorepo on 2026-11-21.

### Source Repository

- **Repository**: [zichan-0324](https://gitee.com/adees_undefined/zichan-0324)
- **Source Tag**: `aegis-v1.0.0`
- **Source Commit**: `ef4070a94d5db6643140100980c63ae7930f0351`
- **Branch at extraction**: `feat/contract-stage-config-20261111`
- **Extraction Date**: 2026-11-21

### Extraction Method

1. All AEGIS core files (governance, standards, policies, workflows, scripts) were copied from `.aegis/`
2. Project-specific data was **excluded** (zichan baseline, exceptions, module maps, assessments, traces)
3. Templates for project-specific files were created with placeholder data
4. Documentation (README, INSTALLATION, PROJECT-ADOPTION, UPGRADE) was authored fresh
5. No Git history was imported — this is a clean repository start

### Files Excluded

The following were intentionally NOT extracted:

| Source Path | Reason |
|-------------|--------|
| `.aegis/architecture/*` | Project-specific architecture docs, dependency maps |
| `.aegis/assessments/architecture/baseline.yaml` | Zichan-specific scan results (2458 lines) |
| `.aegis/assessments/architecture/p3a-scan.json` | Zichan Phase 3-A scan |
| `.aegis/assessments/architecture/p3c-scan.json` | Zichan Phase 3-C scan |
| `.aegis/assessments/architecture/exceptions.md` | Zichan-specific exceptions |
| `.aegis/assessments/architecture/2026-*.md` | Zichan assessment reports |
| `.aegis/assessments/technical-debt.md` | Zichan technical debt register |
| `.aegis/project-contract.yaml` | Zichan project contract |
| `.aegis/project-context/technology-profile.yaml` | Zichan tech profile |
| `.aegis/aegis-phase*-report.md` | Zichan phase implementation reports |
| `.aegis/security/` | Zichan security documentation |
| `docs/stock-module-authoritative-ddl.sql` | Zichan Stock module DDL |
| `docs/aegis-v0.2-final-governance-audit-20261121.md` | Included as release provenance |

### Files Included (from original)

| Path | Role |
|------|------|
| `AGENTS.md` | Governance entry point (adapted) |
| `governance/registry.yaml` | 37-rule registry |
| `governance/lifecycle-model.md` | Development lifecycle |
| `governance/maturity-model.md` | Capability maturity model |
| `governance/profiles/java-spring/profile.yaml` | Java/Spring stack profile |
| `governance/profiles/vue-typescript/profile.yaml` | Vue/TypeScript stack profile |
| `standards/*.md` (13 files) | EQ-01~16, UER-01~16 |
| `policies/*.yaml` + `*.md` (8 files) | Architecture, evidence, risk, quality |
| `workflows/*.md` (11 files) | Task context, change execution, trace |
| `scripts/*.py` (7 files) | 6 checkers + trace generator |
| `templates/hooks/pre-commit` | Git hook template |
| `templates/ci/run.sh` | CI pipeline template |
| `docs/release/*.md` (4 files) | Release audit evidence |

## Release Audit Evidence

### R1: Health Checker Fix

- **Commit**: `2207975c`
- **Issue**: Phase 4 health-check.py caused self-referential REVIEW false positive
- **Fix**: Structured JSON output with execution_status-based gate classification
- **Verification**: 8 fault injection scenarios, pre-commit + CI gate confirmed

### G2: Stock DDL Recovery

- **Commit**: `0e978d2a`
- **Scope**: 10 Stock tables, ~180 columns
- **Verification**: DDL executed on MySQL 8.0.41, all 10 tables created
- **Limitation**: 35 fields INFERRED (no production schema available), st_stock_ledger LOW confidence

### G2.1: Provenance Verification

- **Result**: 0 of 35 INFERRED fields upgraded to VERIFIED
- **Risk**: MODERATE — production schema extraction needed before deployment
- **Not blocking**: AEGIS 1.0 release

### Final Audit

- **Report**: `docs/release/aegis-v1.0.0-release-report.md`
- **Stress tests**: 20/20 (8 code-change, 10 investigation, 2 NOT_VERIFIED)
- **Fault injection**: 8/8 scenarios correctly detected
- **CI Gate**: REVIEW (mapper only, historical)

## Known Limitations

1. **mapper-check.py**: 189 dynamic SQL patterns UNKNOWN (fix planned for v1.1)
2. **Stock DDL**: 35 INFERRED fields require production schema verification
3. **st_stock_ledger**: LOW confidence — no Mapper resultMap, Entity-only inference
4. **TASK-STRESS-018**: Stock MySQL integration tests NOT_VERIFIED
5. **TASK-STRESS-019**: E2E approval chain test NOT_VERIFIED
6. **health-check.py**: Template-heavy Vue files may trigger false REVIEW

## Integrity Verification

To verify this repository matches the source:

```bash
# Compare key files (expect identical)
diff <(curl -s https://gitee.com/adees_undefined/zichan-0324/raw/ef4070a9/.aegis/governance/registry.yaml) \
     governance/registry.yaml

# Or clone the source and diff locally
git clone https://gitee.com/adees_undefined/zichan-0324.git /tmp/zichan-check
cd /tmp/zichan-check && git checkout ef4070a9
diff -r .aegis/governance/ /tmp/aegis-extract/governance/
diff -r .aegis/standards/  /tmp/aegis-extract/standards/
diff -r .aegis/scripts/   /tmp/aegis-extract/scripts/
```

Expected: governance, standards, and scripts should be identical. Policies and workflows may have minor path adaptations documented in the extraction changelog below.

## Extraction Changelog

| File | Change | Reason |
|------|--------|--------|
| `AGENTS.md` | Paths updated (`.aegis/` prefix removed from references) | Standalone repo has flat structure |
| `templates/project/baseline.yaml.template` | **FULL REWRITE** — strippped zichan data | Original was 2458 lines of zichan scan results |
| `templates/project/exceptions.md.template` | Stripped zichan exceptions | Project-specific |
| All new `.md` files | Authored fresh | Documentation for standalone consumption |

---

*For questions about the extraction process, open an issue in this repository.*