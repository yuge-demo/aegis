# UPGRADE.md — AEGIS v1.0.0

## Version History

### v1.0.0 (2026-11-21) — Initial Standalone Release

Extracted from zichan-0324 monorepo at commit `ef4070a9`.

**Key features**:
- 37 rules (16 EQ + 16 UER + 3 ARCH + 2 Policy)
- 6 automated checkers (arch, baseline, asset, mapper, health, gate)
- Pre-commit hook integration
- CI pipeline template
- Java/Spring and Vue/TypeScript profiles
- Task Context + Development Trace workflows

**Breaking changes from v0.2**:
- R1: Health checker now uses JSON-based gate classification (no more self-referential REVIEW)
- Gate semantics: `PASS` → `COMPLETED_WITH_FINDINGS` → `BLOCKED` → `UNKNOWN`
- Finding severity: `INFO` → `REVIEW` → `BLOCK`
- Baseline status: `NEW` → `EXISTING_UNCHANGED` → `EXISTING_EXPANDED` → `RESOLVED`

## Upgrading from v0.2 (Embedded)

If you have AEGIS v0.2 embedded in your monorepo:

### Step 1: Backup

```bash
cp -r .aegis .aegis.v0.2.backup
cp scripts/hooks/pre-commit scripts/hooks/pre-commit.v0.2
```

### Step 2: Replace Core Files

```bash
# Clone standalone release
git clone https://gitee.com/adees_undefined/aegis.git /tmp/aegis-v1

# Replace governance, standards, policies, workflows
rsync -av --delete /tmp/aegis-v1/governance/ .aegis/governance/
rsync -av --delete /tmp/aegis-v1/standards/  .aegis/standards/
rsync -av --delete /tmp/aegis-v1/policies/   .aegis/policies/
rsync -av --delete /tmp/aegis-v1/workflows/  .aegis/workflows/

# Replace scripts (checkers)
rsync -av --delete /tmp/aegis-v1/scripts/    .aegis/scripts/

# Update hook and CI templates (review diff before replacing)
diff scripts/hooks/pre-commit /tmp/aegis-v1/templates/hooks/pre-commit
diff scripts/ci/run.sh       /tmp/aegis-v1/templates/ci/run.sh
```

### Step 3: Migrate Baseline

v0.2 baseline format is compatible with v1.0. No migration needed for baseline.yaml.

However, exceptions.md format has changed:
- Old: free-form markdown
- New: structured table with `ID | Rule | Source | Target | Status | Owner | Target Date`

### Step 4: Verify

```bash
python3 .aegis/scripts/gate-check.py ci
python3 .aegis/scripts/baseline-check.py compare
python3 .aegis/scripts/health-check.py scan --json
```

### Step 5: Clean Up

```bash
rm -rf .aegis.v0.2.backup
git add .aegis/ scripts/
git commit -m "chore(aegis): upgrade to v1.0.0"
```

## Known Compatibility Issues

### Checker Script Python Version

v1.0 checkers require Python 3.9+. v0.2 checkers were tested on Python 3.8+.

### mapper-check.py UNKNOWN Findings

189 MyBatis dynamic SQL patterns produce UNKNOWN results. This is unchanged from v0.2 and will be addressed in v1.1.

### Health Checker JSON Output

v1.0 health-check.py supports `--json` flag. v0.2 only produced text output. Update any CI scripts that parse health checker output to use `--json`.

### Gate Checker JSON Parsing

v1.0 gate-check.py parses structured JSON from each checker. If a checker doesn't support JSON output (custom checkers), gate-check.py will return `BLOCKED` since it can't determine the gate. Register custom checkers in `registry.yaml` with `output_format: text`.

## Future Upgrades

### Planned: v1.1

- mapper-check.py: Resolve UNKNOWN findings for dynamic SQL patterns
- health-check.py: Template-heavy Vue file exclusion
- New checker: config-check.py (environment config validation)

### Planned: v1.2

- Multi-repository governance (cross-repo dependency rules)
- Docker image for CI runner
- Web dashboard for gate history

## Downgrade Path

To revert from v1.0 to v0.2:

```bash
git checkout aegis-v0.2.0  # From standalone repo
# OR
git revert <v1.0-upgrade-commit>  # From monorepo
```

Note: v1.0 health checker `--json` output is backward-compatible — v0.2 scripts can still consume text output if you pass `--no-json`.

---

*For release-specific details, see `docs/release/` directory.*