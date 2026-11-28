# AEGIS v1.1 — P2-E.2.3 Baseline Artifact Completeness & CLI Outcome Integrity 报告

- **任务**：BL-09（完整 Artifact Digest）+ BL-10（CLI 不得静默 PASS）
- **Base Commit**：`1592c45778d468de6303f81c0e233ff52b2e249c`
- **交付 Commit**：`a905ba180368b8d1d108d0842acc79d3c3bc5c5f` — `fix(aegis): enforce baseline artifact completeness`
- **分支**：`feature/aegis-v1.1-project-aware-governance`
- **风险档**：MEDIUM（核心治理语义 + CLI 退出码；可逆本地变更，用户已批准）
- **状态**：实现 + 验证 + 独立提交完成，停止等待独立验收。**未进入 Batch B / P2-E.3。**

---

## 1. 修复前复现

### BL-09 — seal 只按 findings 提取 Checker
`provenance.py` 旧 `seal_new_baseline()`：
```python
checkers = sorted({sf.checker_id for sf in snapshot.findings if sf.checker_id})
for c in checkers:
    v = ad.get(c)
    if not isinstance(v, str) or not _ARTIFACT_DIGEST_RE.fullmatch(v):
        issues.append(f"NEW_BASELINE_ARTIFACT_DIGEST_REQUIRED:{c}")
```
**缺陷**：必需 Checker 仅来自 `snapshot.findings`。一个**零 Finding 但确实执行过**的 Checker（存在于 `scan_provenance.checker_execution_status` / `checker_versions`）不被要求提供 `artifact_digest`，也不校验 `checker_version` / `execution_status`。于是「全部 Checker 完整、零 Finding、Digest 齐全」与「某 Checker 零 Finding 但缺 Digest」都被放行 → 不完整来源可被 Seal。

复现（修复前语义）：`make_snapshot([], checkers=ALL_CHECKERS)` + `artifact_digests={"arch": ART_A}` → 旧逻辑 `checkers=[]`（无 findings）→ 不校验任何 artifact digest → Seal 通过（错误）。

### BL-10 — CLI 完整可信扫描静默 PASS
`baseline-check.py compare` 旧尾部：
```python
if fr.ok and not missues:
    _emit({"command": "compare", "status": "OK", "comparison": cmp.to_dict()})
    return 0
```
**缺陷**：退出码只取决于 freshness（`fr.ok`）与 manifest issues（`missues`），**完全忽略 `ComparisonResult.unresolved_scope` / `counts["NOT_COMPARABLE"]`**。当扫描完整可信、但 Baseline 比较因证据不足产生 NOT_COMPARABLE（如历史摘要缺失而当前存在）时，CLI 仍 `status=OK` / `exit 0` → 静默 PASS。

复现（修复前语义）：legacy baseline（无 digest）+ 当前 arch 零 Finding 完整扫描 → arch 历史 finding 走 RESOLVED 守卫 → `HISTORICAL_PROVENANCE_INCOMPLETE` → NOT_COMPARABLE，`unresolved_scope` 非空，但旧 CLI `exit 0`。

---

## 2. 修复后证据

### BL-09（`.aegis/core/baseline/provenance.py:180-199`）
必需 Checker 改为来自**完整扫描 provenance**：
```python
prov = snapshot.scan_provenance
exec_status = dict(prov.checker_execution_status or {})
versions = dict(prov.checker_versions or {})
finding_checkers = {sf.checker_id for sf in snapshot.findings if sf.checker_id}
required = sorted(set(exec_status) | set(versions) | finding_checkers)   # :188
for c in required:
    # checker_version 缺失/空 → NEW_BASELINE_CHECKER_VERSION_REQUIRED:{c}   :193
    # execution_status 缺失/空 → NEW_BASELINE_EXECUTION_STATUS_REQUIRED:{c} :196
    # artifact_digest 缺失/格式错 → NEW_BASELINE_ARTIFACT_DIGEST_REQUIRED:{c}
```
- 零 Finding Checker 同样被要求 version + execution_status + artifact_digest。
- 必需摘要缺失 → 拒绝 Seal，返回结构化 `issues` 元组（明确指出对应 Checker）。
- **非必需 Checker**（不在 provenance 中）不被错误要求工件。
- 不自动补算历史摘要；不修改正式 Baseline（`dataclasses.replace` 仅作用于新提案快照，`metadata.config_digest/ruleset_digest` + `scan_provenance.artifact_digests`）。
- AD-09/AD-10 兼容规则保持不变（双缺失 Legacy 路径在 Core compare 层，seal 仍要求新 Baseline 完整 Digest）。

### BL-10（`.aegis/scripts/baseline-check.py:293-305`）
```python
if fr.ok and not missues:
    if cmp.unresolved_scope or cmp.counts.get(B.TRANSITION_NOT_COMPARABLE, 0):   # :298
        _emit({"command": "compare", "status": B.SCAN_NOT_COMPARABLE,
               "reason": "BASELINE_NOT_COMPARABLE", "comparison": cmp.to_dict(),
               "freshness": fr.to_dict(), "note": ...})
        return 2
    _emit({"command": "compare", "status": "OK", "comparison": cmp.to_dict()})
    return 0
```
- `unresolved_scope` 非空或存在 NOT_COMPARABLE → `reason=BASELINE_NOT_COMPARABLE`、`exit 2`、输出**完整 ComparisonResult**（`finding_transition` / `unresolved_scope` / `counts` / `comparison_warnings` 全保留）。
- 完整 Checker 的部分比较结果不丢弃；其他 Checker 有效 Findings 保留。
- **Legacy Compatibility Path 与真正 NOT_COMPARABLE 区分**：双缺失兼容 finding 走 RESOLVED（不入 `unresolved_scope`）→ 仍 `exit 0`；只有真正证据不足才 NOT_COMPARABLE。
- 正常完整可信扫描（EXISTING/NEW/RESOLVED，无 unresolved_scope）仍 `exit 0`。
- 不完整 freshness 路径（`fr.ok=False`）仍走既有 `CHECKER_INCOMPLETE` / `exit 2`（BL-05 契约不变）。
- **未修改 `gate-check.py`**。

### 独立 ad-hoc 验证（OS 临时目录，真实 Core + CLI）
脚本 `hermes-verify-p2e23.py`（`tempfile` 落 OS 临时目录，跑完已删）覆盖卡 §3 A–E：
```
[PASS] A_zero_finding_all_digests_seal_ok
[PASS] B_zero_finding_missing_digest_seal_fail
[PASS] BL09_checker_version_missing_reject
[PASS] BL09_non_required_checker_not_demanded
[PASS] D_legacy_both_absent_resolved
[PASS] E_normal_complete_exit0
[PASS] BL10_complete_not_comparable_exit2
[PASS] BL10_json_full_comparison
[PASS] C_partial_preserves_all_checkers_exit2
HERMES_VERIFY_BASELINE_LIFECYCLE=PASS (9/9)
```

---

## 3. 测试结果

| 套件 | 结果 |
|---|---|
| Baseline lifecycle | **Ran 179 tests … OK**（165 原有全保留 + 14 新增，零删除零弱化） |
| 全量 discover | **Ran 737 tests … OK (skipped=6)**（723 + 14） |
| py_compile（3 改动文件） | OK |
| git diff --check | OK |

新增 14 项（`test_baseline_lifecycle.py:1788` `ArtifactCompletenessCliIntegrityTests`），覆盖卡 §4 全部要点：

| # | 测试 | 覆盖点 |
|---|---|---|
| 1 | zero_finding_checker_missing_digest_rejected | 零 Finding + 缺 Digest → 拒绝 |
| 2 | zero_finding_checker_valid_digest_sealed | 零 Finding + 合法 Digest → 通过 |
| 3 | partial_checker_missing_digest_names_it | 部分 Checker 缺 Digest → 指明对应 Checker |
| 4 | non_required_checker_not_demanded | 非必需 Checker 不被错误要求 |
| 5 | checker_version_missing_rejected | Checker Version 缺失 |
| 6 | execution_status_missing_rejected | Execution Status 缺失 |
| 7 | multi_checker_seal_complete | 多 Checker Seal |
| 8 | seal_does_not_modify_formal_baseline | 不修改正式 Baseline |
| 9 | cli_complete_scan_not_comparable_exit2 | NOT_COMPARABLE + unresolved_scope + exit 2 |
| 10 | cli_partial_preserves_complete_results_exit2 | 部分比较输出保留 + exit 2 |
| 11 | cli_normal_complete_exit0 | 正常完整扫描 exit 0 |
| 12 | cli_json_output_completeness | JSON 输出完整性 |
| 13 | cli_legacy_existing_not_misjudged_exit0 | Legacy 不误判 |
| 14 | core_legacy_both_absent_resolved_not_not_comparable | Legacy 双缺失兼容 |

---

## 4. Git Commit 与纪律核验

- **Commit**：`a905ba180368b8d1d108d0842acc79d3c3bc5c5f` `fix(aegis): enforce baseline artifact completeness`
- **Parent**：`1592c45778d468de6303f81c0e233ff52b2e249c`（**未 amend**）
- **numstat**：`provenance.py 20/4`、`baseline-check.py 13/0`、`test_baseline_lifecycle.py 169/0`（202+ / 4-）
- **main**：`668b296f2481a1de325319a523125721aaa2cf1e`（**未修改**）
- **Tag**：仅 `aegis-v1.0.0`（**未建 Tag**）
- **upstream**：`0 22`（**未推送、未合并**）
- **未跟踪保留**：`.aegis/.aegis/`、`docs/aegis-v1.1-batch-a-baseline-hardening-report.md`、`docs/aegis-v1.1-p2e-gate1-baseline-assessment.md`、`docs/aegis-v1.1-p2e2.2-provenance-strictness-report.md`（全保留，未清理未覆盖）
- 提交链：`… a10d307 → 1592c45 → a905ba1`

---

## 5. 遗留问题

1. **Gate 既有/环境性（非本批次引入）**：`gate-check.py test` 9/10（`S6_complexity_growth` BLOCKED）；`gate-check.py ci` OVERALL BLOCKED（独立治理仓库无 npm/java 工程可扫）。本批次未改 `gate-check.py` 与四 Checker，零回归。
2. **模型字段归属澄清（已核实，非缺陷）**：`config_digest` / `ruleset_digest` 属 `BaselineMetadata`（`model.py:96-97`），`artifact_digests` / `checker_versions` / `checker_execution_status` 属 `ScanProvenance`（`model.py:110-115`）。seal 正确替换 `metadata`（config/ruleset）与 `scan_provenance`（artifact）。新增测试初稿曾误用 `scan_provenance.config_digest`，已修正为 `metadata.config_digest`。
3. **P2-F 未开始**：CLI 仍按 AD-10 本地确定性计算 config/ruleset digest；P2-F 完成后优先消费 ScanManifest 经验证 Digest（沿用 AD-10）。
4. **正式 Baseline 写入路径**：seal 仅校验/封新提案快照，真正写盘留 P2-E.3 审批路径（本批次不写正式 Baseline）。

---

## Development Trace

```yaml
task_id: P2-E.2.3
agent: Hermes (qwen4-max)
risk_tier: MEDIUM
base_commit: 1592c45778d468de6303f81c0e233ff52b2e249c
final_commit: a905ba180368b8d1d108d0842acc79d3c3bc5c5f
applied_rules:
  - EQ-05   # 单一归属：必需 Checker 来自完整扫描 provenance，复用既有 digest 校验
  - EQ-08   # 错误分级：结构化 issues / NOT_COMPARABLE / exit 2，不静默 PASS
  - EQ-09   # 测试证据：179 baseline + 737 discover + ad-hoc 9/9
  - EQ-11   # 安全：不完整来源拒绝 Seal，CLI 不静默放行
  - AD-09   # Legacy 双缺失兼容保留，不绕过其余守卫
  - AD-10   # CLI 本地确定性 digest 计算保持
design_decisions:
  - BL-09 必需 Checker = checker_execution_status ∪ checker_versions ∪ findings.checker_id
  - 零 Finding Checker 同样要求 version + execution_status + artifact_digest
  - 非必需 Checker（provenance 之外）不被要求工件
  - BL-10 以 unresolved_scope 为权威「withheld」信号；Legacy RESOLVED 不入 → 仍 PASS
  - 完整可信扫描存在 NOT_COMPARABLE → reason BASELINE_NOT_COMPARABLE / exit 2 / 全量输出
  - 不完整 freshness 仍走 CHECKER_INCOMPLETE（BL-05 不变）；未改 gate-check.py
changed_files:
  - .aegis/core/baseline/provenance.py        # +20/-4
  - .aegis/scripts/baseline-check.py          # +13/-0
  - .aegis/tests/test_baseline_lifecycle.py   # +169/-0 (14 new tests)
verification_evidence:
  canonical:
    - "python3 -m unittest tests.test_baseline_lifecycle → Ran 179 tests OK"
    - "python3 -m unittest discover -s .aegis/tests -t .aegis → Ran 737 tests OK (skipped=6)"
    - "py_compile 3 files OK; git diff --check OK"
  ad_hoc:
    - "OS-temp hermes-verify-p2e23.py → 9/9 PASS, HERMES_VERIFY_BASELINE_LIFECYCLE=PASS (cleaned)"
  not_verified_environmental:
    - "gate-check.py test 9/10 (S6 BLOCKED); ci OVERALL BLOCKED — pre-existing, untouched"
exceptions: []
git_discipline:
  amend: false
  main_modified: false
  pushed: false
  merged: false
  tag_created: false
  untracked_preserved: true
final_status: COMPLETED_AWAITING_ACCEPTANCE
```