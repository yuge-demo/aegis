# AEGIS v1.1.0 — UNIFIED TRUST & EVIDENCE CLOSURE 最终交付报告

分支：`feature/aegis-v1.1-workflow-readiness`
基线：`02f65f5e49eeef9e02d410f7027d7ffeaca44cfa`（WP-05 FINAL HEAD）
环境：Python 3.10.5 / PyYAML 6.0.1 / Darwin-arm64

最终目标达成：**AEGIS 不仅证明执行了 Checker，还证明检查的是哪一份真实代码、依据哪一份可信变更、
使用了哪些扫描器、产生了哪些证据，以及为什么最终允许或拒绝这次变更。**

---

## 1. 工作包提交清单（每包独立提交，依赖顺序推进）

| WP | 提交 SHA | 内容 |
|---|---|---|
| WP-01 | `e3f2caddac343f867ea26f50ba3a9f3bb8729aeb` | Trusted Change Evidence Provider 接入统一引擎 |
| WP-02 | `31ef72ef46366343d52c1e47fa7a739d00799f06` | Source Manifest + Source Gate 接入 run_governance |
| WP-03 | `be337b16ffd40567ce54d21e0bf4ff7a6c7b432b` | Checker 扫描覆盖契约 + 可信验证 |
| WP-04 | `116f1039f39b1bcd4187e47e8761b4df7249c34e` | Artifact↔Source Gate 统一身份绑定 + 包含关系修正 |
| WP-05 | `1e3e2bbeb876e859524ae4015407951cb4b63461` | 全量普通文件 Manifest + F3/TOCTOU 一致性硬化 |
| WP-06 | `f8211d6fb2e4b5363057492faeeb4d32e46b672d` | Baseline 绑定 Source-Gate 验证的可信扫描 |
| WP-07 | `14118a13c8104aee1e040491f1e86d38033fe897` | Trusted Workflow 收口（workflow_run 默认分支权威） |
| WP-08 | `2837f3fcf49dd9a467fb8959f6b6a9fc549344b7` | 真实端到端攻击测试 + 其暴露的集成缺口修复 |
| WP-09/10 | （本 docs 提交，最终 HEAD） | 回归记录 + 交付文档 + Trace |

---

## 2. 各组件设计与状态

### WP-01 Trusted Change Evidence（`core/engine/change_evidence.py`）
- PR 身份（repository_id/repository/workflow_run_id/run_attempt/pr_number/base_sha/head_sha/trusted_core_sha）
  **仅**来自可信 runner 的 env 注入（`AEGIS_*`），绝不来自 agent JSON / PR yaml。
- 可信侧 `git diff --no-ext-diff --no-textconv --find-renames --binary base head`；
  Git 硬化（禁 system/global config、禁外部 diff driver/textconv）。
- base/head commit 存在性校验；可信 base..head 为**权威**，supplied/工作树仅作 floor 并集
  → 伪造空 diff 无法缩小范围。无效/不可验证上下文 → uncertain，HIGH/CRITICAL 不得 PASS。
- 状态：**已实现 / 已测试（19）/ 已真实运行（E2E）**。

### WP-02 Source Manifest Integration（`core/engine/source_pipeline.py`）
- `begin_source_scan`（前快照）→ 真实 Checker（scheduler 绑定 source_integrity）→
  `finalize_source_scan`（后快照 F3 + 逐 Checker verify_source_artifact + 覆盖评估）→
  合成 **required** source-gate outcome 注入 `aggregate_gate`。
- Source Gate **真正改变最终 Gate**（BLOCKED 优先），非装饰性 source-gate.json。
- 本地单根模式（source_root 缺省/等于 project_root）INACTIVE，历史行为不变。
- 状态：**已实现 / 已测试（9）/ 已真实运行**。

### WP-03 Checker Coverage（`core/engine/coverage.py`）
- 六个源码 Checker（arch/mapper/asset/health/quality/security）各自真实适用范围（suffix 矩阵），
  加性产出 `scanned_paths`/`scanned_count`（source_root 相对）。
- 可信验证：scanned_paths ⊆ Manifest、禁路径穿越/绝对逃逸、禁未声明符号链接、计数一致、
  零扫描 fail-closed。**部分覆盖为正常**（不同 Checker 覆盖不同子集，不要求相同扫描集）。
- 五个治理型 Checker（business/contract/debt/arch-role/exception）保持可信治理根，不在此契约。
- 仅**适用**的源码 Checker 被要求（未采纳域合法 SKIPPED，非缺失）。
- 状态：**已实现 / 已测试（11）/ 已真实运行**。

### WP-04 Artifact Binding（`source_adapter.scan_integrity_block` / `source_gate`）
- 每个适用 Artifact 绑定 trusted_core_sha/repository_id/pr_number/base_sha/head_sha/project_id/
  run_id/checker_id/source_manifest_digest/checker_scan_count/scan_status/artifact_digest。
- 加性 Schema（不破坏历史消费者）；Source Gate 校验全部身份 + 新鲜度 + 缺失/损坏。
- **修正包含关系 bug**：旧 `core in scanned.split(os.sep)` 永不匹配 trusted-core 子目录；
  改为 resolved-path parents 双向检查（core 子目录 / source 含 core）+ source/runtime 重叠检查。
- 状态：**已实现 / 已测试（10）/ 已真实运行**。

### WP-05 F3/TOCTOU（`source_adapter` 全量 manifest）
- `all_files=True` 全量普通文件 Manifest（二进制/资产不再被 suffix 白名单遗漏）+ 明确 SKIP_DIRS
  排除（.git/build/node_modules/.aegis 等）；每文件 permission mode 快照。digest canon 不变（历史保留）。
- 前/后快照 + 目录结构二次校验：内容变化（digest）、删除、新增、模式变化检测；符号链接拒绝。
  采集期间任何变化 → 拒绝可信 PASS。**不声称普通 stat 解决所有 TOCTOU**。
- 状态：**已实现 / 已测试（10）/ 已真实运行**。

### WP-06 Baseline（`baseline_stage`）
- `run_baseline_compare` 加性 `source_gate` 参数：Source Gate 失败 → 扫描不可信 → baseline 阻断
  并撤回所有可信生命周期结论（不对未验证源码宣称 RESOLVED）。
- compare 严格只读（formal baseline bytes/mtime 不变）；正式 baseline 仅经可信人工审批更新
  （PROPOSE→REVIEW→APPROVE→APPLY→COMPARE）；baseline 路径来自可信 config，非 PR yaml。
- 双根模式 artifact/scan-bundle 从隔离 runtime base 读取。
- 状态：**已实现 / 已测试（5）/ 已真实运行**。

### WP-07 Workflow（`.github/workflows/`）
- `aegis-trusted-gate.yml`：`workflow_run` 触发（**仅当文件在默认分支才生效**→默认分支权威）；
  可信核心 checkout 默认分支；PR 身份经可信 GitHub API 交叉验证后 env 注入；隔离 pr-source/runtime；
  自算可信 diff（`aegis.py run --mode full --json`）；上游 pr-aux-data 仅数据（continue-on-error）；
  上游 conclusion 非 success → fail-closed。
- `aegis-pr-scan.yml`：pull_request 辅助数据生产者（不可信，非权威）。
- 状态：**代码已实现 / 结构已测试（8）/ 远程 Actions 尚未验证（需管理员，见 §4）**。

### WP-08 E2E（`tests/test_wp08_e2e.py`）
- 真实 git 双根夹具（可信核心 clone + 不可信 PR source）、真实 Checker 子进程、真实 CLI，
  **非 empty registry**。A 正常 PR（source gate PASS、适用项真实执行）；B 违规 PR（真实 mapper
  发现跨模块 WRITE → FAIL）；C 伪造空 diff（可信变更集不变、风险不降）；G baseline 只读。
- D/E/F（manifest/artifact/runtime/replay 攻击）由 WP-02/04/05 对真实 manifest/artifact 的测试证明。
- 状态：**已实现 / 已测试（5）/ 已真实运行**。

---

## 3. 回归证据（WP-09，真实执行）

- **canonical 全量：1757 tests，OK，skipped=6，failed=0，errors=0，elapsed≈178.6s，exit 0。**
  历史基线 1680 全部保留；本轮新增 77（19+9+11+10+10+5+8+5），无删减。
- 真实 CLI：`python3 .aegis/scripts/aegis.py run --mode full --json` 在真实 git 双根夹具运行；
  正常 PR source gate PASS；违规 PR exit 4（FAIL）；伪造空 diff 风险仍 HIGH。
- 真实 Checker / 真实 Git / Source Gate / Artifact Gate / Baseline / Hook / 攻击测试均在 canonical 内。
- 不为通过测试而放宽 Gate（零扫描/穿越/身份不符/TOCTOU 仍 fail-closed）。

---

## 4. 诚实状态区分

| 类别 | 项 |
|---|---|
| **已实现 + 已测试 + 已真实运行** | WP-01..06、WP-08 全部本地能力 |
| **已实现 + 结构已测试 / 远程尚未验证** | WP-07 GitHub Actions（workflow_run 需文件在默认分支） |
| **需要管理员权限（部署前置，未执行）** | 将两个 workflow 合并到默认分支 main；配置 Actions 权限/GITHUB_TOKEN |
| **尚未接入（沿用历史 OB）** | 人类身份认证 / 外部审批服务 / KMS 信任根 / runner secret 平台保护（OB-18/19/20/21）；期间 HIGH/CRITICAL 保持 BLOCKED |

**远程 GitHub Actions 未伪造任何运行结果。** 本轮严禁修改/合并 main、移动 Tag、创建 Release、
修改 budget-server/zichan-0324、删除历史 Finding/Baseline/ADR/Trace、碰其他会话未提交目录——均遵守。

---

## 5. 停止条件核对（card §14）

1. Trusted Change Evidence 接入统一引擎 ✅
2. Source Manifest 接入统一引擎 ✅
3. Source Gate 真正影响最终 Gate ✅
4. 所有适用 Checker 扫描覆盖可验证 ✅
5. Artifact 与真实 PR SHA 绑定 ✅
6. Baseline 只接受可信扫描证据 ✅
7. 正常/违规/伪造/重放四类 PR 真实 E2E ✅（重放/manifest/artifact 攻击见 WP-02/04/05 真实证据测试）
8. 全部历史测试保留并通过 ✅（1757 OK，1680 基线无删减）
9. GitHub/Gitee 镜像一致 ✅（feature 分支推送两远端，见 commit-list）
10. 文档与 Trace 与最终 SHA 一致 ✅

完成后：停止开发、不启动第二轮、不同步业务项目、交 ChatGPT 独立验收。

---

## 6. WP-11 最终 Gate 完整性收口（基线 1fa8039 → 7da280e）

针对独立验收提出的三个 Gate 级完整性缺口，本轮在既有组件上加性收口（不新建治理域）：

- **F1 完整 PR 身份强制**：PR 双根模式下 `finalize_source_scan` 要求 `trusted_pr` present+ok，
  且 7 个身份字段（trusted_core_sha / base_sha / head_sha / repository_id / pr_number /
  workflow_run_id / run_attempt）全部非空合法；缺失/格式错误/SHA 不匹配 → `PR_IDENTITY_MISSING` /
  `PR_IDENTITY_FIELD_MISSING:<field>` / `PR_IDENTITY_INVALID` → BLOCKED。**不再以 None 作为跳过验证的理由。**
  本地单根模式保持 INACTIVE，普通本地开发不受影响。
- **F2 Source Checker 缺失检测**：预期源码 Checker 集合改由可信 `full_registry()` × 真实
  technology/adoption applicability 推导（不再由已产出 outcomes 反推）；缺失 Outcome / Artifact /
  registry entry → `REQUIRED_OUTCOME_MISSING` / `REQUIRED_ARTIFACT_MISSING` / `UNKNOWN_SOURCE_CHECKER`
  → BLOCKED。删 Outcome 或 registry entry 不得获得 PASS。未采纳域仍合法 SKIPPED。
- **F3 扫描覆盖证据强制化**：`scanned_paths` 必填且为合法列表；`scanned_count` 必须等于路径数；
  路径须同时属 Manifest 与该 Checker 真实适用范围；禁路径穿越/绝对路径/未声明符号链接；
  `applicable_count>0` 而零扫描/无路径 → fail-closed。**空适用范围为合法显式 SKIPPED**（非零扫描伪装）；
  合法部分覆盖保留（applicable/scanned/uncovered 可见，不阻断）。适用范围矩阵对齐生产 Checker 真实扫描集。
  零扫描裁决权统一收归 scope-aware coverage 契约（过滤 source_adapter / source_gate 的整表粗判 ZERO_SCAN）。

### WP-11 集成攻击测试（`tests/test_wp11_gate_integrity.py`，10 项，均验证最终 Gate）
| # | 场景 | 手法 | 最终 Gate |
|---|---|---|---|
| 1 | 删 trusted_core_sha | 真实 CLI 去 env | BLOCKED |
| 2 | 删 repository_id | 真实 CLI 去 env | BLOCKED |
| 3 | 删 head_sha | 真实 CLI 去 env | BLOCKED |
| 4 | 删 Source Checker Outcome | 真实 artifact + aggregate_gate | BLOCKED |
| 5 | 删 Source Checker Artifact | 真实 artifact + aggregate_gate | BLOCKED |
| 6 | scanned_paths 缺失 | 篡改真实 artifact 重 stamp | BLOCKED |
| 7 | scanned_paths 指向不适用文件 | 同上 | BLOCKED |
| 8 | scanned_count 与路径数不符 | 同上 | BLOCKED |
| 9 | 空适用范围合法 SKIPPED | 无 checker 适用文件 | PASS（SKIPPED） |
| 10 | 正常 PR 不受影响 | 真实 CLI 全身份 | source gate PASS |

> 身份类（1/2/3/10）走真实 CLI `aegis.py run --mode full --json` 双根 git 夹具；结构类（4–9）以生产
> scan_integrity_block / stamp_artifact / write_artifact_atomic 构造真实 artifact，断言真实最终聚合
> `aggregate_gate`（run_governance 同一函数）。Outcome/Artifact 删除无法在不改可信代码前提下经 CLI 注入，
> 故采用真实 artifact 管线 + 真实最终 Gate 函数。

### WP-11 回归证据
- **canonical 全量：1767 tests，OK，skipped=6，failed=0，errors=0，elapsed≈185.7s，exit 0。**
  历史 1757 全部保留（零删减），本轮新增 10；WP-02/03 夹具强化为完整 PR 身份 + 真实 technology/adoption。
- 受影响 9 模块复跑 125 OK；WP-11 10/10 OK。
- 未修改其他已通过模块；未改 main / 未合并 / 未发布 / 未同步业务项目。