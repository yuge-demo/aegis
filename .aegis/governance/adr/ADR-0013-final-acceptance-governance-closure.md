# ADR-0013 — Final Acceptance Governance Closure (R1–R5)

- Status: Accepted
- Date: 2026-11-29
- Deciders: Hermes Senior Engineer (implementation); ChatGPT (independent acceptance, pending)
- Supersedes/extends: ADR-0004 (WP-H unified engine), ADR-0010 (behavior exceptions)

## Context

ChatGPT independent review of the v1.1.0 first Batch Build found five core
governance gaps. The executing agent could self-downgrade risk to bypass
approval; the engine could reuse a stale artifact to fake a PASS; an adopted
domain with a missing checker was silently SKIPPED; registry parsing was
inconsistent (some paths bare `yaml.safe_load`); and local Hook/CI templates
were conflated with GitHub server-side enforcement.

## Decision

Close the five gaps with minimal, frozen-contract-preserving fixes (R1–R5),
each an independent commit, without expanding product scope or redesign.

### R1 — Risk identification + human approval closed loop
- `identify_change_risk()` derives hard triggers from real change evidence
  (git files, diff content, module boundaries, DDL/DML, contracts, security
  config, production/irreversible markers). The result is a FLOOR; the agent
  may propose but never lower the effective tier.
- Risk policy is fail-closed (`load_risk_policy`): missing/corrupt/duplicate-key/
  recursive-alias/unknown-tier/empty-hard_triggers → `RiskPolicyError` → BLOCKED.
  An empty policy can never yield a trustworthy LOW.
- Uncertain scope (no files AND no diff) upgrades to a safer HIGH floor.
- `ApprovalRecord` binds project/task/tier/scope; HIGH/CRITICAL require a valid
  HUMAN approval; AI self-approval rejected; expiry/scope mismatch rejected.
  CLI `--approval/--task-id/--scope/--changed-files/--diff-file/--no-auto-risk`.

### R2 — Unified-engine evidence trustworthiness
- Each run gets a unique `run_id`; the previous artifact is quarantined
  (preserved, never deleted) before the checker runs.
- `finalize_artifact` stamps run/project/checker identity + timing + content
  digest (reusing `core/finding/normalizer._artifact_digest`, EQ-05) additively
  and writes atomically; stamping is in-place so `--json` stdout == artifact.
- Scheduler verifies freshness/identity/integrity/execution_status/scan-count.
  Untrustworthy evidence never PASS: required→BLOCKED, optional→UNKNOWN.
- All 11 checkers routed through the unified contract; write failure is BLOCKED
  (removed the security-check WARNING-then-success path). Evidence bundle and
  trace carry `run_id` + `trace_id`.

### R3 — Adoption vs missing-component distinction
- Adoption is a PROJECT governance decision (`governance.adopted_domains` or
  registry-file presence), separate from intrinsic `required`.
- Adopted + missing checker/registry/crash/corrupt → BLOCKED; unadopted →
  SKIPPED (never false PASS); unknown checker → BLOCKED.
- `default_registry` core-four frozen; domains stay `required=False`;
  `full_registry` unified scheduling preserved.

### R4 — Unified safe registry parsing
- All governance registries (architecture roles+policy, business, contract
  registry+specs, quality, debt, security, exceptions, risk-tiering, advisory)
  parse through the single core-loader `safe_load_yaml`/`load_yaml_file`
  authority (EQ-05, no duplicate pre-pass implementations).
- Duplicate-key, recursive-alias, syntax, BOM/encoding, structure/version/
  unknown/type, file-read errors all fail closed (BLOCKED), never empty-config
  PASS. Frozen error codes preserved.

### R5 — Hook / CI / GitHub gates
- Hook feeds the staged change as risk evidence, propagates the engine exit
  code verbatim (PASS allowed; FAIL/BLOCKED/UNKNOWN/approval block), no silent
  bypass; installer never overwrites a user hook.
- CI template runs the unified full-domain entry fail-closed with change
  evidence + `always()` evidence upload + stable required-status-check job name.
- GitHub server-side protection is READ-ONLY reported (rulesets confirmed empty
  via anonymous API; classic branch protection unverified — 401, no gh auth).
  No server settings modified (requires admin authorization).

## Consequences

- Frozen interfaces preserved: Finding identity (afid1), gate classification
  (`gate-check.classify_gate`), `default_registry`, existing Hook/CI contracts.
- Full canonical regression: 1366 OK (skipped=6), exit 0; +99 tests vs the 1267
  baseline, none removed. 17/17 real CLI/hook execution assertions PASS.
- Remaining external dependency: GitHub server-side enforcement awaits admin
  authorization (documented plan in github-protection-report.md).

## FINAL SECURITY CLOSURE (R1 / R2, baseline 464de1c)

Closes the residual R1/R2 core security defects found by independent acceptance.

### R1-A — Auto-risk identification cannot be bypassed
- `--no-auto-risk` removed from the CLI; `run_governance` has no `auto_risk`
  override. Standard Gate/Hook/CI always auto-identify risk.
- `resolve_change_evidence` unions caller-supplied changed-files/diff with the
  real Git worktree/staged state (floor: evidence can only widen scope). An empty
  forged file cannot hide a HIGH/CRITICAL change. No trusted Git baseline →
  uncertain → HIGH floor (never a safe LOW).

### R1-B — Cryptographically trusted HUMAN approval
- Stdlib Ed25519 (`approval_crypto`, RFC 8032 verified). The engine holds only
  public keys (`governance/approval-trust.yaml`); the executing AI has no private
  key and cannot forge approval. Signature binds project/task/action/scope/risk/
  approver/time-window. `approved_at` must be valid; `expires_at` mandatory and
  expiry rejected. Unverifiable signature/identity/scope/validity → refuse.
  Legacy `bind=False` contract preserved.

### R2-A — Mandatory artifact identity
- run_id/project_id/checker_id/execution_status/artifact_digest all mandatory.
  Missing → ARTIFACT_FIELD_MISSING (no `val is not None` skip); deleting the
  digest → ARTIFACT_FIELD_MISSING (no integrity bypass); execution_status must be
  legal (ARTIFACT_STATUS_INVALID).

### R2-B — Fail-closed quarantine isolation
- `quarantine_artifact` raises QuarantineError on failure; scheduler fail-closes
  → BLOCKED(required)/UNKNOWN(optional), never PASS. Old artifacts preserved
  (os.replace), never deleted. Strict run_id binding; scan_checker must prove an
  applicable scan count (ZERO_SCAN / SCAN_COUNT_UNVERIFIED). Untrustworthy
  evidence is BLOCKED/UNKNOWN, never PASS.

### Consequences (closure)
- Full canonical regression: **1410 OK (skipped=6)**, exit 0; +44 negative tests
  vs the 1366 baseline, none removed. 7/7 real CLI/hook negative assertions PASS.
- R3/R4 not redesigned (regression kept green); R5 Hook/CI preserved; GitHub
  server-side protection still awaits admin authorization (no settings modified).

## FINAL R1-B TRUST ROOT CLOSURE (baseline 56841e5)

Closes the LAST core security defect from independent acceptance: a trusted
human-approval mechanism independent of the AI agent, the project workspace and
ordinary project config. R1-B only; no other governance module rebuilt.

### R1-B-01 — Independent trust root
- New `core/engine/approval_trust.py`: approver public keys are injected from an
  EXTERNAL trusted source (`AEGIS_APPROVAL_TRUST_ROOT` inline CI secret, or
  `AEGIS_APPROVAL_TRUST_ROOT_FILE` protected file OUTSIDE the project). One
  generic interface + one reliable implementation; no multi-source over-abstraction.
- The in-project `approval-trust.yaml` is demoted to a declaration; it can never
  grant trust. An agent editing/replacing the project key cannot self-authorize.
  Missing/corrupt/unverifiable root → APPROVAL_TRUST_ROOT_UNAVAILABLE → HIGH/CRITICAL BLOCKED.

### R1-B-02 — Binding integrity
- ApprovalRecord + signing payload extended to 16 fields (adds change_digest /
  approval_id / nonce). change_digest is computed by `risk.change_evidence_digest`
  from REAL `resolve_change_evidence` output (chg1: + sha256(canonical_json)),
  never an agent-declared string. Engine runtime output (.aegis/assessments|evidence)
  is excluded so the digest is stable between issuer and verifier; real governance
  CONFIG changes are not excluded. Any post-approval change → APPROVAL_CHANGE_MISMATCH.
  HIGH/CRITICAL require non-empty task_id/scope/change_digest, explicit action, no wildcards.

### R1-B-03 — Strict time window
- Timezone-aware UTC parsing; naive rejected (no default-time fallback);
  approved_at not in the future (explicit bounded clock skew); expires_at >
  approved_at; bounded max validity; expiry rejected. All failures refuse HIGH/CRITICAL.

### R1-B-04 — Anti-replay / revocation
- Protected consumption/revocation ledger OUTSIDE the project (AEGIS_APPROVAL_LEDGER):
  unique approval_id, single-use nonce, revocation list, preserved consumption audit.
  Replay/double-consumption/revoked/cross-project-task-action rejected; ledger
  unavailable or write-failed → fail-closed. A plain in-project JSON file cannot
  satisfy anti-replay.

### R1-B-05 — Issuer / verifier separation
- `issue_signed_approval` is an Approval Issuer capability (human identity auth,
  show real change, collect human approval, sign with private key, record owner),
  NOT a governance-execution tool; the executing agent holds no private seed.
  Ed25519 proves key possession, not natural-person identity (external issuer duty).

### Consequences (R1-B closure)
- Full canonical regression: **1441 OK (skipped=6)**, exit 0; +31 negative tests
  vs the 1410 baseline, none removed. 15/15 real CLI/Hook + Core attack-simulation
  assertions PASS. Legacy bind=False preserved; R2 artifact contract / R3 / R4 /
  unified engine NOT redesigned; no new third-party dependency.
- External integration honestly distinguished: cryptographic verification IMPLEMENTED;
  human identity authentication, external approval service, and KMS/OS-keychain trust
  root NOT integrated (OB-18/19/20). Until integrated, affected HIGH/CRITICAL operations
  stay BLOCKED (fail-closed); a local signature test is NOT claimed as a production
  approval system. GitHub server-side enforcement / remote CI evidence still pending
  (OB-15/16); no server settings modified.

## FINAL TRUST BOUNDARY HARDENING (F1 / F2 / F3, baseline 6e96a67)

### F1 — Attested trusted-runner Trust Provider
- The authoritative trust source is a runner-injected `TrustContext` carrying an
  HMAC-SHA256 attestation over the bundle (keys + source identity + trusted run id
  + ledger reference), keyed by a PROTECTED runner secret. `load_trust_context`
  verifies the attestation (constant-time) AND source constraints: path outside the
  project, no group/world-write, trusted owner uid, non-empty source/run identity.
  The ledger reference is read FROM the attested bundle, so the agent cannot point
  it at a store it controls. Forged inline root / swapped ledger / in-project path /
  permission or owner violation / missing or unverifiable attestation all fail
  closed (ok=False) -> HIGH/CRITICAL BLOCKED. No approval private seed in AEGIS.
- Boundary assumption: the runner secret must be platform-protected (CI protected
  variable / root-owned protected file) so the agent step cannot read or override
  it. A plain local CLI with no trusted injection fails closed (absent). An agent
  that fully owns the runner env (incl. the secret) is out of the threat model
  (the runner is trusted by definition); production deployment must enforce secret
  protection (OB-21).

### F2 — Atomic cross-process consumption (SQLite)
- `ApprovalLedger` is SQLite-backed: `BEGIN IMMEDIATE` + UNIQUE approval_id/nonce,
  check-and-consume in ONE transaction, revocation checked before consumption,
  audit rows preserved, rollback on any write failure. Corrupt / read-only /
  unwritable / in-project store -> available=False (fail-closed). Proven with REAL
  independent processes (subprocess): N racing one credential -> exactly one winner;
  crashed transaction rolls back; persistence across restarts.

### F3 — Content-bound change_digest + consistent snapshot
- `resolve_change_evidence` builds a per-file content manifest (path + status + mode
  + sha256 of real bytes) for staged/unstaged/untracked/new/deleted/renamed/binary/
  mode-changed files, sorted into `change_evidence_digest`. Untracked directories
  expanded (-uall) / aggregated. Unreadable files marked (not skipped); git status
  re-sampled after collection + per-file stat before/after read -> TOCTOU mutation
  or unreadable => uncertain; git failure => no-trusted-baseline (never trustworthy
  LOW). Engine run output excluded.

### Consequences (F1/F2/F3 closure)
- Full canonical regression: **1486 OK (skipped=6)**, 144.382s, exit 0; +45 tests vs
  the 1441 baseline, none removed. ad-hoc real CLI/Hook + Core attack simulation
  10/10 PASS (HERMES_VERIFY_R1R5_REAL=PASS). Combined approval-chain integration
  (real git -> digest -> issuance -> provider verify -> Ed25519 -> SQLite consume ->
  gate) green; breaking any step keeps HIGH from PASSing.
- F1 and F2 share the trust-boundary module (approval_trust.py); F3 is risk.py.
  External integration honestly distinguished (OB-18/19/20/21); GitHub server-side
  enforcement / remote CI evidence still pending (OB-15/16); no server settings modified.

---

## Addendum — PRE-SYNC Integration Hardening (WP-01…WP-08)

- Status: Addendum implemented + tested; ChatGPT independent acceptance pending.
- Date: 2026-11-29
- Extends: R1–R5 / F1–F3 closure above. Builds on the SAME frozen trust boundary
  (`approval_trust.py`, `trust_fixtures.py` UNCHANGED).
- Card: PRE-SYNC INTEGRATION HARDENING. Code/test SHA `8045e23`; docs to `ea91ce1`.

### Context
The R1–R5 closure left real-project main-chain blockers: Registry artifact paths
never matched production output (ARTIFACT_MISSING → BLOCKED on real Java+MyBatis);
`baseline-check.py` was not wired into `aegis.py run` (`init_baseline` returned
APPROVAL_REQUIRED/NOT_IMPLEMENTED); runtime `.aegis/state/` polluted change_digest;
scaffold lacked idempotent gitignore; ledger concurrency errors were conflated;
no deployable Trusted Runner package; nested `.aegis/.aegis/` ownership unconfirmed.

### Decision (minimal, frozen-contract-preserving, each WP an independent commit)
- **WP-01** Single authoritative `ARTIFACT_RELPATHS` map (`artifact_paths.py`) sourced
  by registry + scripts + baseline consumers; containment validation; legacy paths
  recognition-only (never silently read). Fixes arch/asset/health mis-declarations.
- **WP-02** Approval-gated Baseline lifecycle PROPOSE→REVIEW→APPROVE→APPLY→COMPARE
  (`core/baseline/proposal.py`, `baseline_stage.py`), wired read-only COMPARE into run.
  AI self-approve forbidden; atomic apply + history retention + idempotent; untrusted
  scan never PASSes Baseline; no-baseline → NOT_INITIALIZED.
- **WP-03** Centralized Runtime Path Registry; runtime output excluded from
  change_digest without hiding real config/source changes.
- **WP-04** Idempotent non-clobbering `.aegis/.gitignore` managed block (state/,
  evidence/); assessments/ stays tracked (authoritative baseline home).
- **WP-05** Deployable Trusted Runner package (`core/trust/runner.py`, CLI, GitHub
  Actions fork-safe workflow, local DEV-ONLY example, manual). PUBLIC-only cross-boundary;
  secret never printed/argv; protected dir owner/perm checks.
- **WP-06** Distinct ledger concurrency/replay error semantics (ALREADY_CONSUMED /
  NONCE_REUSED / REVOKED / LEDGER_UNAVAILABLE / WRITE_FAILED); fail-closed unchanged.
- **WP-07** Read-only nested `.aegis/.aegis/` ownership report; preserved, not deleted.
- **WP-08** Real Java+MyBatis E2E fixtures (card §9, 13 tests) + main-chain fixes:
  NOT_ADOPTED domain applicable=False (clean full-registry PASS not SKIPPED); narrowed
  incremental baseline exemption (all other untrusted scans fail-closed).

### Consequences (PRE-SYNC)
- Full canonical regression: **1628 OK (skipped=6)**, 171.592s, exit 0 @ `8045e23`;
  none removed. WP-05 51 OK; E2E 13 OK.
- Real main-chain proven (no Mock): clean project PASS/LOW/rc0; debt project controlled
  Baseline distinguishes NEW vs historical (UNCHANGED:14 → NEW:4/NOT_COMPARABLE:2/UNCHANGED:12);
  clean commit hook rc0 (AEGIS_GATE: PASS); 6 fault injections fail-closed.
- GitHub + Gitee feature SHA consistent (`ea91ce1`); main `668b296` / Tag `220e326` untouched.
- Honest limits: GitHub Actions workflow static-checked only (not run in real Actions);
  external identity/KMS not connected; E2E local-verified. See `docs/known-gaps.md`,
  `docs/optimization-backlog.md`. Round-2 explicitly NOT started (card §13).
- Trace: `traces/2026-11-29-aegis-v11-presync-hermes.yaml`.

## WP-13 PRODUCTION READINESS CLOSURE（addendum，基线 `0ff9cd3`）
状态：**ACCEPTED-for-WP-13**（待 ChatGPT 独立验收）

- **WP13-D1 Runtime Path Registry 收口**：`asset-check.py` legacy `p3a-scan.json` 与 canonical
  工件统一经 `runtime_base()` 写入；双根 PR 模式**从不写 Trusted Core**；写失败 **fail-closed
  BLOCKED**（不再裸崩溃）；单根历史模式完全兼容；`baseline-check.py` 消费者同源读取。
- **WP13-D2 Baseline 合法 SKIPPED**：Scan Manifest `schema_version: 2`（加性）新增
  `skipped_checkers` + `checker_states`（checker_id/execution_status/applicability/skip_reason/
  artifact_required/artifact_digest）。合法性由**可信 registry/technology + 可信 Source Manifest
  + scheduler outcome** 联合判定（不信任 outcome.reason 字符串）；`required_checkers` 仅含真实执行项；
  必需 checker 缺失 / artifact 缺失 / 伪造 SKIPPED / provenance 缺失 → **BLOCKED**。
- **WP13-D3 governance.mode 进入 Gate**：`apply_baseline_policy` 保证硬完整性恒 BLOCKED
  （Source Gate 未 PASS、baseline 扫描不可信、raw BLOCKED）；域/安全检查不被历史豁免。
  `observe` 放宽为**显式 opt-in**（`governance.observe_non_blocking`，默认 false）以避免静默降门禁；
  `enforce`（及 legacy `review`）在**可信正式 baseline + COMPLETE 可比扫描**下将历史
  UNCHANGED/EXISTING/RESOLVED 放宽为 **REVIEW**（CLI exit 0），NEW/EXPANDED/REOPENED → FAIL，
  NOT_COMPARABLE/身份不确定 → UNKNOWN，无可信 baseline → 严格 FAIL。
- **WP13-D4 Trusted Workflow 单一权威**：`.github/workflows/aegis-trusted-gate.yml` 为部署版，
  `.aegis/runners/github-actions/aegis-trusted-approval.yml` 为可复用模板；关键安全不变量由测试
  一致性保证。部署版显式 `--config`、要求**唯一非 Fork PR**、head SHA 与 `workflow_run` 交叉校验；
  Fork PR 显式 `FORK_PR_UNSUPPORTED` fail-closed 并披露。
- **验证**：canonical **1810 OK (skipped=6)**，≈256.8s，exit 0（1779 历史 + 31 新增，零删减）；
  真实 CLI E2E（正常 / 违规 Mapper / 无 Mapper XML / asset 写入失败）；真实 baseline
  propose/approve/apply 生命周期。
- **未接入外部服务**：外部审批服务 / KMS / 人类身份（沿用 OB-18/19/20）；远程 GitHub Actions
  仍未验证（需管理员合并默认分支，OB-23）；Fork PR 暂不支持（显式 BLOCKED，OB-26）。