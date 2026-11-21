# PROJECT-ADOPTION.md — AEGIS v1.0.0

## Overview

This guide helps you adopt AEGIS in a new or existing project. The adoption process is incremental — you don't need to satisfy all rules on day one.

## Adoption Phases

### Phase 1: Observe (Week 1)

**Goal**: Install AEGIS, let checkers run, observe findings. No blocks on commits.

1. Complete [INSTALLATION.md](INSTALLATION.md) Steps 1-4
2. Set baseline mode to `observe`:
   - Edit `.aegis/assessments/architecture/baseline.yaml`: `mode: observe`
3. Run `gate-check.py ci` — all findings are informational
4. Register known issues in `exceptions.md` with status `acknowledged`
5. Commit: `chore(aegis): initialize governance baseline`

### Phase 2: Soft Enforcement (Week 2-3)

**Goal**: Fix high-priority findings. REVIEW gate blocks commits.

1. Switch baseline mode to `review`:
   - `.aegis/assessments/architecture/baseline.yaml`: `mode: review`
2. Address all BLOCK-tier findings
3. Triage REVIEW findings — accept or plan remediation
4. Populate `module-map.md` with accurate module structure
5. Register intentional cross-module dependencies as exceptions
6. Run fault injection tests (Section 4)

### Phase 3: Hard Enforcement (Week 4+)

**Goal**: Full governance. BLOCK gate blocks commits.

1. Switch baseline mode to `enforce`:
   - `.aegis/assessments/architecture/baseline.yaml`: `mode: enforce`
2. All registered exceptions have an owner and target date
3. CI pipeline blocks MRs with FAILED gate
4. Development Traces are mandatory for MEDIUM+ risk tasks

## Project-Specific Configuration

### 1. Technology Profile

Choose your stack in `project-context/technology-profile.yaml`:

```yaml
# Java + Spring Boot
profile: java-spring
source: governance/profiles/java-spring/profile.yaml

# OR Vue + TypeScript
profile: vue-typescript
source: governance/profiles/vue-typescript/profile.yaml
```

### 2. Module Map

Create `.aegis/architecture/module-map.md`:

```markdown
| Module | Responsibility | Key Packages |
|--------|---------------|-------------|
| contract | Contract lifecycle | com.ruoyi.system.service.contract |
| purchase | Purchase orders | com.ruoyi.system.service.purchase |
| stock   | Inventory management | com.ruoyi.system.service.stock |
```

### 3. Baseline Registration

Run baseline initialization:
```bash
python3 .aegis/scripts/baseline-check.py init
```

This scans your project and creates the baseline snapshot. All current state is registered — nothing is flagged as a violation.

### 4. Exception Registration

For each known architecture issue, register in `exceptions.md`:

```markdown
| ID | Rule | Source | Target | Status | Owner | Target Date |
|----|------|--------|--------|--------|-------|-------------|
| EXC-001 | ARCH-002 | contract | asset | acknowledged | @devlead | 2026-Q2 |
```

## Adopting with an Existing Monorepo

If AEGIS is already embedded in your monorepo (like zichan-0324), you have two options:

### Option A: Continue Embedded

Keep AEGIS in `.aegis/` and `scripts/` within the monorepo. Pull updates from the standalone AEGIS repo as needed.

### Option B: Reference External

1. Add AEGIS standalone repo as a Git submodule:
   ```bash
   git submodule add https://gitee.com/adees_undefined/aegis.git .aegis
   ```
2. Symlink `scripts/hooks/pre-commit` to the submodule's template
3. Keep project-specific files (baseline.yaml, exceptions.md, module-map.md) in a separate location and reference them in your CI script

## Verification Checklist

Before declaring adoption complete:

- [ ] `gate-check.py ci` runs without BLOCKED
- [ ] `gate-check.py pre-commit` runs in <30 seconds
- [ ] Pre-commit hook installed and tested (try a commit with a deliberate issue)
- [ ] CI pipeline includes AEGIS gate stage
- [ ] Development Trace template tested
- [ ] Fault injection scenarios pass (see Section 4)
- [ ] All registered exceptions have owners and target dates

## Fault Injection Test

Verify that AEGIS correctly detects common issues:

```bash
# 1. Delete a referenced file
rm some-service.java && gate-check.py pre-commit  # Should: REVIEW or BLOCKED

# 2. Add unregistered cross-module import
# Add import to a class in a different module
gate-check.py pre-commit  # Should: REVIEW

# 3. Set AEGIS_SKIP_GATE
AEGIS_SKIP_GATE=1 gate-check.py pre-commit  # Should: SKIPPED

# 4. Corrupt a checker script
echo "syntax error" >> scripts/arch-check.py && gate-check.py ci  # Should: BLOCKED
```

## Getting Help

- Check [UPGRADE.md](UPGRADE.md) for migration from older AEGIS versions
- Review [PROVENANCE.md](PROVENANCE.md) for release history and known limitations
- See the release reports in `docs/release/` for detailed audit evidence