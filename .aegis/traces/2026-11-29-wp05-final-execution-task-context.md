# Task Context — WP-05 FINAL TRUSTED EXECUTION CLOSURE

- task_id: wp05-final-trusted-execution-closure
- agent: Hermes (default profile)
- date: 2026-11-29
- repo: yuge-demo/aegis
- branch: feature/aegis-v1.1-workflow-readiness
- baseline_verified: local == github == gitee feature == b11f143d5566a441338c6e7234b74b36cc54f67b
- execution_mode: Batch Fix (full scope, independent commit per work package)

## Risk classification (risk-tiering.yaml)
- Tier: CRITICAL. Hard triggers: security trust boundary; public CI workflow with
  protected-environment secret; persisted Artifact/evidence schema; Gate authority.
- Frozen modules (must not regress): Artifact Contract, Baseline lifecycle, Runtime
  Path Registry, Gitignore Scaffold, Finding Lifecycle, Risk/Approval, SQLite Ledger,
  Change Snapshot, the other seven work packages. Historical baseline 1642 tests / skipped=6.

## Problem (grounded in code)
- scheduler.run_checker passes `--config <project_root>/.aegis/aegis-project.yaml`,
  cwd=project_root; checker scan root = config.project_root (loader resolves relative
  to config dir). In the trusted workflow project_root = trusted checkout, so checkers
  scan the Trusted Core, NOT pr-source-data/ (P0-A).
- Artifacts write/quarantine/verify under project_root → would land in untrusted dir if
  project_root were naively repointed (replay risk). Governance registries/exceptions/
  baseline also read from project_root → must stay trusted.
- pull_request workflow: workflow definition itself can come from PR merge code (P0-B).

## Design decision (dual-root, additive, test-preserving)
- project_root REMAINS the trusted governance/config root (registries, baseline,
  exceptions, trust, adopted_domains, checker_settings, module governance metadata).
- NEW optional source_root = untrusted PR scan target. Injected ONLY by trusted runner
  via env AEGIS_SOURCE_ROOT (never read from PR yaml). scan_root = source_root or project_root.
- NEW optional runtime_root = isolated artifacts/evidence/quarantine (env AEGIS_RUNTIME_ROOT).
- loader resolves module source/mapper/test roots against scan_root; governance.* paths
  stay against project_root. When source_root unset → identical behavior (1642 preserved).
- checkers: scanning references switch to cfg.scan_root; governance references stay
  cfg.project_root; artifact base = cfg.runtime_root or project_root.
- Source Adapter (core/engine/source_adapter.py): builds source manifest (file list +
  digest + source_commit_sha + scan_count), containment-validates source_root (no traversal),
  stamps artifacts; Gate verifies scanned files belong to source_root, scan_count>0,
  manifest digest matches, expected source SHA. Empty/zero/unreadable/unverifiable → BLOCKED/UNKNOWN.
- Config layering: Trusted Governance Config (trusted core) / Project Metadata (PR, data only,
  schema-validated) / Execution Policy (trusted only) / Project Commands (untrusted, NEVER executed).
- P0-B: independent workflow_run Trusted Gate on protected default branch; PR workflow only
  prepares untrusted scan data + public upload; trusted gate downloads PR source as DATA,
  validates run_id/repository_id/PR/source SHA, anti-traversal, never executes upstream code/artifact.

## Applied rules (registry.yaml selection)
- EQ-05 single authority (reuse classify_gate/_artifact_digest/safe_load_yaml; no parallel scheme).
- EQ-08 fail-closed error tiers (BLOCKED/UNKNOWN never PASS; Tier2 fallback logs WARN).
- EQ-10 persisted schema additive only (artifact stamp additive; frozen consumer contracts).
- EQ-11 security (trust boundary, secret isolation, no untrusted code execution).
- EQ-06 deletion governance (no deletion of historical Finding/Baseline/ADR/Trace/Artifact).
- ARCH-002/003 dependency direction (adapter depends on core, not reverse).

## Work packages (independent commits)
- WP-A: dual-root config model + loader + source adapter + scheduler/artifact runtime split.
- WP-A2: checker scan-root switch (all 9+2) + scan-root verification table.
- WP-B: workflow_run trusted gate + workflow threat model + guard hardening.
- WP-C: 28 malicious-PR attack fixtures + Java/MyBatis Fixture A/B/C (real CLI/checker/artifact).
- WP-D: docs (dual-root diagram, adapter design, checker table, threat model, attack report,
  fixture results, manifest/artifact report, canonical report, CLI/hook evidence, runner manual,
  ADR, trace, known-gaps/backlog, commit list) + final canonical run + push both mirrors.

## Verification plan (evidence-policy.yaml: PASS requires executed check)
- canonical: cd .aegis && python3 -m unittest discover -s tests -t . → expect >=1642 OK skipped=6.
- new tests added to canonical suite (attack fixtures + dual-root + workflow security).
- real CLI subprocess on Fixture A/B/C; real guard subprocess; real artifact verify.
- ad-hoc hermes-verify- script for behavior assertions (distinct from suite green).
- GitHub Actions: no admin permission assumed → deliver config + local verification, report
  admin-needed; NEVER claim remote CI verified from static YAML.

## Git safety
- only feature branch; no main change, no tag move, no merge, no release; no budget-server/zichan;
  do not touch other-session untracked .aegis/.aegis/; independent commit per WP; github+gitee consistent.

## Stop condition
- full scope done → stop, no second round, submit final SHA + test/scan/attack evidence → ChatGPT acceptance.

## Completion addendum (executed)
- FINAL SHA: 3d3ac18112824ce2a89d02ff3a96574f1cb6e418 (7 independent commits b11f143..HEAD).
- P0-A dual-root + 6 source-tree scanners switched + Source Adapter/Gate: DONE, proven end-to-end
  (test_wp05_dualroot_scan 5/5: normal/malicious/empty PR + artifact isolation).
- P0-B workflow_run trusted gate + provenance/artifact guards: DONE, real-subprocess proven
  (test_wp05_workflow_security 29/29). Remote GitHub Actions first run: ADMIN-NEEDED, not executed.
- WP-A2 child failed (HTTP 429 quota) → parent executed checker switch directly.
- canonical: 1680 OK (skipped=6); ad-hoc dual-root 16/16. 1642 historical baseline preserved.
- Devil's-advocate 30-threat model persisted: traces/2026-11-29-wp05-final-threat-model.json.
- Delivery report: docs/wp05-final-delivery-report.md. Residual P1 recorded in backlog (T3.2/T3.3/
  T3.4/T4.2/T4.4/T1.4/T8.2/T8.3). Git safety: main/tag untouched, .aegis/.aegis/ untouched.