# AEGIS v1.1 — Batch A 基线完整性与范围守卫加固报告

> Baseline Integrity & Scope Guard Hardening（P2-E.2.1 五项修复）

| 项 | 值 |
|---|---|
| 批次 | Batch A（A1 BL-01 … A5 BL-05） |
| Base Commit | `ba1c3a618d5ed3e4ad5f06be4b24a47b8ae7c053` |
| 分支 | `feature/aegis-v1.1-project-aware-governance` |
| 风险档 | MEDIUM |
| 最终 HEAD | `a10d30752dd533a9ce64edea717d0dc6eaa79ee8` |
| 执行模式 | 批量任务，每项独立验证、独立提交 |
| 日期 | 2026-11-28 |

---

## 1. 执行前检查（已通过）

- HEAD/branch：起始 HEAD = `ba1c3a6`，分支 `feature/aegis-v1.1-project-aware-governance`。
- `git status`：工作树 tracked 干净；无其他会话改动。
- `main` = `668b296f2481a1de325319a523125721aaa2cf1e`（未动）。
- Tag `aegis-v1.0.0^{commit}` = `668b296f2481a1de325319a523125721aaa2cf1e`（未动）。
- upstream 差异：起始 `0 15`（未推送）。
- 保留未跟踪项（全程未触碰）：`.aegis/.aegis/`、`docs/aegis-v1.1-p2e-gate1-baseline-assessment.md`。
- 仓库内无 BL-01~BL-05 发现文档（grep/search 0 命中），按任务卡描述实施。

## 2. 提交链（五项独立 Commit，parent 关系已核验）

```
ba1c3a6 (base)
  └─ 6b24eff  fix(aegis): harden baseline normalization        (A1 BL-01)
       └─ e1f365e  fix(aegis): strengthen resolved guards      (A2 BL-02)
            └─ 9a4ff88  fix(aegis): require baseline content digest  (A3 BL-03)
                 └─ 6e85125  fix(aegis): validate scan manifest integrity  (A4 BL-04)
                      └─ a10d307  fix(aegis): support partial checker comparison  (A5 BL-05)
```

未 amend `ba1c3a6`；未修改 main；未推送（upstream `0 20`）；未合并；未创建 Tag。

---

## 3. 任务 A1 — BL-01 Normalizer 完整性

- **Commit**：`6b24eff4bd77ce211a9eb9b3b40be9ba48c1e052`
- **Parent**：`ba1c3a618d5ed3e4ad5f06be4b24a47b8ae7c053`
- **修改范围**：`core/baseline/lifecycle.py`（+77）、`scripts/baseline-check.py`（+8）、`tests/test_baseline_lifecycle.py`（+120）。
- **修复前证据**：`compare` 仅按 `current_ids` 匹配；`_resolved_guard` 无「当前 normalization 完整性」维度；当前侧 UNKNOWN/ERROR/COLLISION/INCOMPLETE Provenance 的 finding 不进 transitions（静默丢弃）；不完整 Checker 仍可产生 RESOLVED；CLI 未传 `current_normalization`。
- **修复后证据**：
  - `_resolved_guard` 新增 `identity_incomplete: frozenset` 形参 + `CURRENT_NORMALIZATION_INCOMPLETE` 守卫（`lifecycle.py:113/139`）。
  - 新增 `_nonstable_transitions`（`lifecycle.py:313`）：把每个 UNKNOWN/COLLISION/ERROR 当前 finding 显式输出为 `TRANSITION_UNKNOWN`（`finding_id=None`，AD-7 不自动匹配），绝不静默丢弃。
  - `compare` 新增 `current_normalization` 形参，按 `NormalizationResult.is_complete`（F-57）计算 `identity_incomplete` 并附两条 warning（`lifecycle.py:344/362`）。
  - CLI 收集 `norm_results[checker]=nr` 并传入 `B.compare(..., current_normalization=norm_results)`（`baseline-check.py:246`）。
- **测试结果**：新增 `NormalizerCompletenessTests` 7 项；Baseline 专项 **87/87 OK**（80 旧 + 7）。
- **遗留问题**：无。完整 Checker 可比较、不完整 Checker 不得 RESOLVED 已由 Core 守卫保证。

## 4. 任务 A2 — BL-02 RESOLVED 守卫

- **Commit**：`e1f365ed2739928947026dce850bf36ca3a048aa`
- **Parent**：`6b24eff4bd77ce211a9eb9b3b40be9ba48c1e052`
- **修改范围**：`core/baseline/lifecycle.py`（+65）、`scripts/baseline-check.py`（+7）、`tests/test_baseline_lifecycle.py`（+106）。
- **修复前证据**：`_resolved_guard` 仅校验当前侧 `freshness.checker_completeness`，未校验历史侧（`baseline.scan_provenance`/`metadata`）的 execution status / version / module / profile，亦无 config_digest / ruleset_digest / artifact_digest 历史↔当前连续性。
- **修复后证据**：守卫落在 **Core**（`_resolved_guard`，`lifecycle.py:113`），CLI 仅接线。同时验证历史与当前八维，新增/保留 reason（精确字符串）：
  `NEW_CHECKER_FIRST_ONBOARDING`、`HISTORICAL_EXECUTION_NOT_COMPLETE:{hist_exec}`、`HISTORICAL_CHECKER_VERSION_UNKNOWN`、`CHECKER_VERSION_CHANGED`、`BASELINE_COVERAGE_UNKNOWN`、`HISTORICAL_MODULE_NOT_COVERED`、`HISTORICAL_PROFILE_NOT_COVERED`、`CONFIG_DIGEST_UNVERIFIED`、`CONFIG_DIGEST_CHANGED`、`RULESET_DIGEST_UNVERIFIED`、`RULESET_DIGEST_CHANGED`、`HISTORICAL_ARTIFACT_DIGEST_UNVERIFIED`、`ARTIFACT_DIGEST_CHANGED`、`ARTIFACT_DIGEST_UNVERIFIED`、`IDENTITY_NOT_RELIABLE`、`CURRENT_NORMALIZATION_INCOMPLETE`。
  - `compare`/`_classify_baseline_only` 新增 `current_config_digest`/`current_ruleset_digest`/`current_artifact_digests` 三形参并透传（`lifecycle.py:266/344`）。
  - CLI 传 `current_artifact_digests=thaw(bundle.artifact_digests)`；config/ruleset digest 由 P2-F 提供，不伪造（`baseline-check.py:257`）。
  - 不满足 → `TRANSITION_NOT_COMPARABLE` + `UnresolvedScope`；`IDENTITY_NOT_RELIABLE` → `TRANSITION_UNKNOWN`。
- **测试结果**：新增 `ResolvedGuardHistoryTests` 13 项（含「双方均无 digest 仍 RESOLVED」向后兼容用例）；Baseline 专项 **100/100 OK**。
- **遗留问题**：digest 连续性采取「baseline 记录了才校验」策略——双方均无 → 保持 happy-path RESOLVED（兼容 80 旧测试）；baseline 有而当前缺 → `*_UNVERIFIED` 阻断。当前侧 config/ruleset digest 待 P2-F 编排层注入（设计边界，非缺陷）。

## 5. 任务 A3 — BL-03 Baseline content_digest 完整性

- **Commit**：`9a4ff885c0fc889de949739f00881c73e999776d`
- **Parent**：`e1f365ed2739928947026dce850bf36ca3a048aa`
- **修改范围**：`core/baseline/io.py`（+20）、`core/baseline/model.py`（+2）、`core/baseline/__init__.py`（+2）、`core/baseline/schema.py`（+6）、`tests/test_baseline_lifecycle.py`（+77）。
- **修复前证据**：`schema.py:297 _check_digest(raw.get("content_digest"),...)` 放行 `None`；`io.load_baseline` 用 `stored or recomputed` 静默回填缺失 digest；缺失/格式错无独立结构化错误。
- **修复后证据**：完整性**单一归属** `io.load_baseline`（EQ-05），三态区分（`io.py:166-195`）：
  - 缺失/空串 → `LOAD_DIGEST_MISSING`（issue code `DIGEST_MISSING`，field `content_digest`）。
  - 非 str 或不匹配 `^[0-9a-f]{64}$` → `LOAD_DIGEST_MALFORMED`（`DIGEST_MALFORMED`）。
  - well-formed 但与重算 body digest 不符 → `LOAD_DIGEST_MISMATCH`（`DIGEST_MISMATCH`）。
  - 移除 `stored or recomputed`，改 `content_digest=stored`；`schema.py` 删除重复格式校验。
  - load 全程只读，**绝不回填/覆盖**损坏 Baseline。
  - 新增常量 `LOAD_DIGEST_MISSING`/`LOAD_DIGEST_MALFORMED`（`model.py:283-284`）并同步 `__init__.__all__`。
- **测试结果**：新增 `BaselineDigestIntegrityTests` 10 项（含 mismatch/missing 均断言文件未被改写）；Baseline 专项 **110/110 OK**。
- **遗留问题**：无。

## 6. 任务 A4 — BL-04 ScanManifest 安全

- **Commit**：`6e85125704d32845512f8cf539adee634432172e`
- **Parent**：`9a4ff885c0fc889de949739f00881c73e999776d`
- **修改范围**：`core/baseline/freshness.py`（+124）、`tests/test_baseline_lifecycle.py`（+153）。
- **修复前证据**：`load_scan_bundle` 仅 `safe_load`+`_check_duplicate_keys`；无递归 alias / python-tag 拒绝；artifact 绝对路径直接采用（无 containment）；`ap.is_file()` 跟随外部符号链接；JSON 根任意类型接受；manifest 容器字段无结构校验。
- **修复后证据**（`freshness.py:260-407`，复用 `core.loader` 安全 YAML，不重实现）：
  - 安全 YAML：`_check_recursive_aliases` → `RECURSIVE_YAML_ALIAS`；`_check_duplicate_keys` → `DUPLICATE_YAML_KEY`；`safe_load` python-tag → `PYTHON_TAG_REJECTED`（`_manifest_yaml_issue`）。
  - 结构校验：`_validate_manifest_structure`（artifacts 映射且路径为 str、checker_versions/execution_status/artifact_digests 映射、profiles/module_coverage/required_checkers 字符串列表、project_id str、coverage_complete bool）→ `TYPE_MISMATCH`；根非映射 → `NOT_A_MAPPING`；空文档 → `MANIFEST_EMPTY`。
  - path containment：`_artifact_path_escape` 拒绝绝对/盘符/UNC/父级逃逸 → `ARTIFACT_PATH_ESCAPE`；`real.is_relative_to(base_real)` 拒绝解析越界。
  - 外部符号链接：`ap.is_symlink()` 且解析越界 → `ARTIFACT_EXTERNAL_SYMLINK`。
  - JSON 根校验：非 mapping → `ARTIFACT_ROOT_NOT_MAPPING`；解析异常 → `ARTIFACT_PARSE_ERROR`；不可解析路径 → `ARTIFACT_PATH_ERROR`。
  - 异常全部结构化（`BaselineIssue`，新增 `PATH` 类别）。
  - **单工件失败隔离**：每工件失败 `continue` + 对应 issue，仅影响该 Checker；其他有效工件照常加载。全局 manifest 不可信（None bundle）才整体放弃。
- **测试结果**：新增 `ScanManifestSecurityTests` 15 项；Baseline 专项 **125/125 OK**。
- **遗留问题**：无。

## 7. 任务 A5 — BL-05 Checker 级独立完整性比较

- **Commit**：`a10d30752dd533a9ce64edea717d0dc6eaa79ee8`
- **Parent**：`6e85125704d32845512f8cf539adee634432172e`
- **修改范围**：`scripts/baseline-check.py`（+35）、`tests/test_baseline_lifecycle.py`（+132）。
- **修复前证据**：CLI `compare_baseline` 在 `if not fr.ok:` 时**全局 abort**（旧 reason `SCAN_NOT_TRUSTED_OR_INCOMPLETE`），即使仅 Mapper BLOCKED 而 manifest 可信、Arch/Health/Asset COMPLETE 也放弃全部比较，无 Checker 级独立完整性输出。
- **修复后证据**：
  - Core 逐 Checker 守卫已就绪（A1/A2）：`_resolved_guard` 按 `freshness.checker_completeness[checker]` 独立判定，BLOCKED → `EXECUTION_NOT_COMPLETE:BLOCKED` → 该 Checker 历史 Finding `NOT_COMPARABLE`，不影响其他完整 Checker RESOLVED。
  - CLI 分级门禁（`baseline-check.py:241-298`）：
    - `fr.status == SCAN_NOT_COMPARABLE`（全局不可信：project mismatch / mixed round / stale artifact）→ `MANIFEST_UNTRUSTED`，**不输出任何 comparison**，exit 2。
    - `not fr.provenance_complete`（无真实 scan 上下文）→ `PROVENANCE_UNTRUSTED`，**不输出 comparison**，exit 2。
    - provenance 可信 → 逐 Checker 比较：完整 Checker 正常比较（缺席历史 Finding 可 RESOLVED），不完整 Checker 历史 Finding 由 Core 保留为 `NOT_COMPARABLE`；`fr.ok and not missues` → `OK` exit 0；否则整体 `INCOMPLETE_PROVENANCE` + reason `CHECKER_INCOMPLETE`，**仍输出 per-checker comparison**，exit 2。
  - 验收场景实测（Arch COMPLETED / Mapper BLOCKED / Health COMPLETED / Asset COMPLETED）：Arch/Health/Asset = RESOLVED，Mapper = NOT_COMPARABLE，整体 INCOMPLETE，CLI exit 2。
- **测试结果**：新增 `PartialCheckerComparisonTests` 4 项（Core）+ `PartialCheckerCliTests` 3 项（真实子进程）；Baseline 专项 **132/132 OK**。
- **遗留问题**：无。A2 与 A5 共同完成最终 RESOLVED 安全验证（Core 守卫 + CLI 全局不可信禁结论）。

---

## 8. 回归汇总

### 8.1 Canonical（`python3 -m unittest`，项目 python3 = 3.10.5 + PyYAML）

| 套件 | 模块 | 计数 | 结果 |
|---|---|---|---|
| Baseline 全量 | `tests.test_baseline_lifecycle` | **132**（80 旧 + 52 新） | OK |
| Finding Normalizer | `tests.test_finding_normalizer` | **117** | OK (skipped=6) |
| Architecture | `tests.test_arch_check` | **48** | OK |
| Mapper | `tests.test_mapper_check` | **103** | OK |
| Health | `tests.test_health_check` | **72** | OK |
| Asset | `tests.test_asset_check` | **138** | OK |
| Config | `tests.test_project_config` | **80** | OK |
| **全量 discover** | `discover -s tests -t .` | **690** | **OK (skipped=6)** |

- 旧 80 项 Baseline 测试全部保留，未删除/弱化。新增 52 项 = A1·7 + A2·13 + A3·10 + A4·15 + A5·7。
- `py_compile`（8 个改动文件）：OK。`git diff --check`：OK。

### 8.2 Ad-hoc（独立真实子进程，项目 python3）

- 独立脚本 `hermes-verify-batch-a.py`（非 unittest runner，复用 fixture 但独立断言 + 真实 `baseline-check.py` CLI 子进程）：**17/17 PASS，`HERMES_VERIFY_BATCH_A=PASS`，exit 0**。覆盖 A1 不完整 normalization 阻断、A2 artifact digest 变更阻断、A3 三态 digest 错误 + 只读、A4 递归 alias/路径逃逸/JSON 根/单工件隔离、A5 partial exit2 + 全局不可信禁结论。脚本验证后已清理。
- 调试记录：A3 mismatch 首跑 FAIL 系 ad-hoc 脚本以**未加引号** `"0"*64` 写 YAML 被解析为整数 → MALFORMED（产品正确区分非 str 与 well-formed 不符）；加引号后 PASS。**非产品缺陷**。

### 8.3 NOT_VERIFIED / 环境性（非 Batch A 回归）

- **Gate test**（`gate-check.py test`，10 故障注入）：**9/10 PASS**，`S6_complexity_growth` FAIL(got BLOCKED)。`gate-check.py` 与四 Checker 在 `ba1c3a6..HEAD` **零改动**（`git diff --name-only` 证实），S6 为既有 health REVIEW-tier 分类条件，非 Batch A 引入；§9 禁改 gate-check.py，留待独立评估。
- **Gate CI**（`gate-check.py ci`）：OVERALL **BLOCKED**。gitleaks PASS；build/arch/asset/mapper FAIL、health BLOCKED——独立治理仓库无 npm/java 应用工程可扫，纯环境性；`gate-check.py` 未改，非 Batch A 回归。本次生成的 ephemeral CI 报告已清理（`.aegis/state/ci/` 为 gitignored 既有状态目录）。

## 9. 修改范围与 Git 纪律核验

- `ba1c3a6..HEAD` 改动文件恰为 8 个在范围内文件：`core/baseline/{__init__,freshness,io,lifecycle,model,schema}.py`、`scripts/baseline-check.py`、`tests/test_baseline_lifecycle.py`。
- **未修改**：四 Checker、Finding Identity afid1、项目配置 Schema、`gate-check.py`、`.gitignore`、Hook/CI、37 条治理规则、正式 Baseline 数据。
- 五项独立 Commit，前缀与任务卡建议一致；未 amend base、未改 main、未推送、未合并、未建 Tag。
- 工作树最终仅余两个保留未跟踪项：`.aegis/.aegis/`、`docs/aegis-v1.1-p2e-gate1-baseline-assessment.md`。

## 10. 遗留问题汇总

1. 当前侧 `config_digest`/`ruleset_digest` 由 P2-F 编排层注入，CLI 不伪造（设计边界）。
2. Gate test S6 / Gate CI BLOCKED 为既有/环境性，非 Batch A 回归，§9 禁改，留待独立评估。
3. 测试文件既有 Pyright `reportOptionalMemberAccess` 同型噪声（`res.snapshot` Optional / frozen `dataclasses.replace`），运行时有前置断言，132 测试全绿；非新增缺陷。

---

**全部完成，停止。等待独立验收。不自动进入批次 B。**
