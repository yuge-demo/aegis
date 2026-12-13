# INSTALLATION.md — AEGIS v1.0.0

> This page records the original v1.0 installation. For the current checkout,
> use the [v1.1 installer and hook guide](docs/install.md). The v1.1 CLI needs
> the complete `.aegis/` core, including the Python modules and schema.

## Prerequisites

- Python 3.9+
- Git 2.30+
- Your project's build tools (Maven/Gradle for Java, npm/yarn for Vue)

## Step 1: Acquire AEGIS

```bash
# Option A: Clone standalone repo
git clone https://gitee.com/adees_undefined/aegis.git /tmp/aegis

# Option B: Extract from monorepo (if already a consumer)
# AEGIS files are in .aegis/ and scripts/
```

## Step 2: Copy Core Files

```bash
cd /path/to/your-project

# Create AEGIS directory
mkdir -p .aegis scripts/hooks scripts/ci

# Copy governance system
cp -r /tmp/aegis/governance      .aegis/governance
cp -r /tmp/aegis/standards       .aegis/standards
cp -r /tmp/aegis/policies        .aegis/policies
cp -r /tmp/aegis/workflows       .aegis/workflows
cp -r /tmp/aegis/scripts         .aegis/scripts

# Copy AGENTS.md entry point
cp /tmp/aegis/AGENTS.md          .

# Copy hook and CI templates
cp /tmp/aegis/templates/hooks/pre-commit   scripts/hooks/pre-commit
cp /tmp/aegis/templates/ci/run.sh          scripts/ci/run.sh
```

## Step 3: Project Configuration

### 3.1 Create PROJECT.md

```bash
cp /tmp/aegis/templates/project/PROJECT.md.template .aegis/PROJECT.md
```

Edit `.aegis/PROJECT.md` with your project name, description, and technology stack.

### 3.2 Select Technology Profile

If using Java + Spring:
```bash
cp /tmp/aegis/governance/profiles/java-spring/profile.yaml .aegis/project-context/technology-profile.yaml
```

If using Vue + TypeScript:
```bash
cp /tmp/aegis/governance/profiles/vue-typescript/profile.yaml .aegis/project-context/technology-profile.yaml
```

### 3.3 Initialize Baseline

```bash
mkdir -p .aegis/assessments/architecture .aegis/architecture

# Copy templates
cp /tmp/aegis/templates/project/baseline.yaml.template .aegis/assessments/architecture/baseline.yaml
cp /tmp/aegis/templates/project/exceptions.md.template .aegis/assessments/architecture/exceptions.md
cp /tmp/aegis/templates/project/module-map.md.template .aegis/architecture/module-map.md
cp /tmp/aegis/templates/project/dependency-map.md.template .aegis/architecture/dependency-map.md
```

Populate these files with your project's actual module structure, architecture rules, and baseline exceptions.

## Step 4: Hook Installation

```bash
chmod +x scripts/hooks/pre-commit
ln -sf ../../scripts/hooks/pre-commit .git/hooks/pre-commit
```

Check the effective hook location with `git config --show-origin --get core.hooksPath`.
If a hook dispatcher is configured there, wire it to call the installed AEGIS
pre-commit hook for the project and propagate its result. Verify this with an
actual commit attempt in a disposable clone. A failing check, untrustworthy
evidence, or missing required approval must leave `HEAD` unchanged.

The `aegis.py run --json` response includes `overall` and `exit_code`. Missing
approval produces `BLOCKED` and exit `4`. A `BLOCKED` or `UNKNOWN` result without
an approval blocker exits `3`. An incremental local hook and a full protected
CI gate evaluate different scopes. Use a required check at the remote merge
boundary to enforce the full result.

## Step 5: Verify

```bash
# Run all checkers
python3 .aegis/scripts/gate-check.py ci

# Run pre-commit check
python3 .aegis/scripts/gate-check.py pre-commit

# Check baseline
python3 .aegis/scripts/baseline-check.py compare
```

Expected: first run will show baseline as "NEW" or "UNKNOWN" — this is normal.
Populate baseline.yaml and re-run.

## Step 6: CI Integration

Add to your CI pipeline (`.gitlab-ci.yml`, `Jenkinsfile`, etc.):

```yaml
aegis-gate:
  stage: validate
  script:
    - python3 .aegis/scripts/gate-check.py ci
  artifacts:
    paths:
      - .aegis/state/ci/
```

## Troubleshooting

### "baseline.yaml not found"
Run Step 3.3 — the baseline file must be initialized for baseline-check.py to work.

### "module-map not found"
Module map is required for cross-module dependency checks (ARCH-002/003). Create it per Step 3.3.

### Checker reports REVIEW
REVIEW is a warning gate, not a block. Check the specific checker output for details.
Historical REVIEW findings (registered in exceptions.md) will not block commits.

### mapper-check.py: UNKNOWN findings
189 MyBatis dynamic SQL patterns are marked UNKNOWN due to conditional `<if>`/`<choose>` blocks.
This is a known limitation — see [UPGRADE.md](UPGRADE.md) for planned improvements.
