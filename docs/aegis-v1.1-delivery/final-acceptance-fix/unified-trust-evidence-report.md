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

## 7. WP-12 最终 Scheduler SKIPPED 集成收口（基线 bc780fc → e39594c / f2fb80a）

针对独立验收提出的「空适用范围闭环」缺口，本轮在既有 Scheduler / Source Pipeline 上加性收口
（不新建治理域、不重构其他治理模块），完成真实 `Scheduler → Source Pipeline → aggregate_gate` 闭环。

### 7.1 两种合法 SKIPPED 的区分（均有可信证据）
- **NOT_APPLICABLE**：项目技术栈不适用该 Checker（`spec.applicable(technology)` 为假）。
- **EMPTY_SOURCE_SCOPE**：技术栈适用，但**可信 Source Manifest** 中不存在该 Checker 负责扫描的文件。
  由可信 manifest 重算的 **primary applicable scope** 为空时，Scheduler 显式返回
  `SKIPPED / applicable=false / reason=EMPTY_SOURCE_SCOPE`；**不触发 ZERO_SCAN、不伪造 PASS、
  不允许 Agent 自行声明空范围**（空范围权威只来自可信 manifest 重算，绝不取自 outcome）。

### 7.2 架构决议（ADR — ACCEPTED）
- **WP12-D1 主范围与覆盖范围分离**：新增 `CHECKER_PRIMARY_SUFFIXES` / `primary_applicable_paths`
  仅裁决「是否有真实工作要做」（EMPTY_SOURCE_SCOPE）；既有宽覆盖范围
  `CHECKER_SCOPE_SUFFIXES` / `applicable_paths` / `verify_scan_coverage` **保持不变**，
  以保住 1767 项历史断言不被改坏。mapper 主目标按 `mapper-check.py` 发现规则精确化为
  「module resource roots 下的 MyBatis XML」（`_is_mapper_primary_target`：`.xml` 且路径含 `/resources/`），
  Maven `pom.xml` 位于模块根、非 resources 树，**排除**——否则 Java 项目 mapper 范围永远非空，场景 1 无法成立。
- **WP12-D2 空范围权威单一**：EMPTY_SOURCE_SCOPE 只由可信 manifest 重算驱动；outcome 的
  `EMPTY_SOURCE_SCOPE` 仅在可信重算也为空时被接受。范围非空却声明 SKIPPED →
  `REQUIRED_CHECKER_SELF_SKIPPED` → BLOCKED（判定顺序前置于通用 not-executed 信号，避免死代码）。
- **WP12-D3 Source Gate 三态**：有 issue → BLOCKED；有真实执行 → PASS；全部合法 SKIPPED →
  显式 SKIPPED 且 `applicable=false`，最终结果交其他适用治理项决定——**全 SKIPPED 不制造假 PASS，
  也不拖动适用治理 PASS**。保留 `file_count==0 → SOURCE_EMPTY` 的 WP-05 fail-closed，
  只放行「树里有文件但某 checker 主范围为空」，不削弱空源门禁。

### 7.3 Source Pipeline 判定表（与 card §3 一致）
| 情况 | 最终判定 |
|---|---|
| 技术栈不适用 | SKIPPED（NOT_APPLICABLE） |
| 技术栈适用但主范围为空，有可信 SKIPPED 记录 | SKIPPED（EMPTY_SOURCE_SCOPE） |
| 技术栈适用、范围非空、正常执行 | 正常判定 |
| 范围非空但没有 Outcome | BLOCKED（REQUIRED_OUTCOME_MISSING） |
| 范围非空但没有 Artifact | BLOCKED（REQUIRED_ARTIFACT_MISSING） |
| 范围非空却声明 EMPTY_SOURCE_SCOPE | BLOCKED（REQUIRED_CHECKER_SELF_SKIPPED） |
| 缺少可信 Manifest | BLOCKED（SOURCE_MANIFEST_MISSING） |
| Checker 擅自声明 SKIPPED | BLOCKED（REQUIRED_CHECKER_SELF_SKIPPED / REQUIRED_CHECKER_MISSING） |

> 删 Outcome / Artifact 不能把必需 Checker 变成合法 SKIPPED：预期集合仍由可信 full_registry ×
> technology/adoption 推导（WP-11 F2），非空范围必须有真实执行 + 可信 artifact + 合法 scanned_paths。

### 7.4 WP-12 真实集成测试（`tests/test_wp12_scheduler_skipped.py`，12 项）
| # | 场景 | 手法 | 最终判定 |
|---|---|---|---|
| 1 | Java 无 Mapper XML | 真实 scheduler + finalize + aggregate | mapper SKIPPED（EMPTY_SOURCE_SCOPE），无 ZERO_SCAN |
| 2 | Java 有 Mapper XML | 同上 | mapper 真实执行（artifact + scanned_paths） |
| 3 | 有 Java 文件 | 同上 | arch 不允许 EMPTY_SOURCE_SCOPE |
| 4 | 仅 SQL 无其他资产 | 同上 | asset 按真实适用范围判定（非空，不空跳） |
| 5 | 脚本缺失（范围非空） | scripts_dir 副本缺 arch-check.py | BLOCKED（TOOL_MISSING） |
| 6 | Artifact 缺失（范围非空） | 删真实 runtime artifact | BLOCKED（REQUIRED_ARTIFACT_MISSING） |
| 7 | Agent 伪造 EMPTY_SOURCE_SCOPE | 篡改真实 scheduler outcome | BLOCKED（REQUIRED_CHECKER_SELF_SKIPPED） |
| 8 | 删 Checker Outcome（范围非空） | 删真实 outcome | BLOCKED（REQUIRED_OUTCOME_MISSING） |
| 9 | 删 Source Manifest | 剥离可信 manifest files | BLOCKED（SOURCE_MANIFEST_MISSING） |
| 10 | 全部合法 SKIPPED | bin-only 源 + full registry | 显式 SKIPPED，无虚假 PASS |
| 11 | 真实 CLI 无 Mapper XML | `aegis.py run --mode full --json` | source gate 非 BLOCKED，mapper EMPTY_SOURCE_SCOPE |
| 12 | 真实 CLI 有 Mapper XML | 同上 | mapper 真实执行（scanned_files>0） |

> 全部直驱真实生产链 `full_registry() / schedule_checkers()（真实子进程扫描，真实双根 git
> Java+MyBatis 夹具）/ finalize_source_scan() / aggregate_gate()`，**不以手工 CheckerOutcome 代替 Scheduler**。
> 结构攻击（5–9）从真实 scheduler 输出出发再篡改，模拟攻击者。11/12 走真实 CLI 端到端。
> 脚本缺失用 scripts_dir 副本构造（不改可信代码）；良性 base≠head 变更用 `.md`（不在任何 checker scope）。

### 7.5 WP-12 回归证据
- **canonical 全量：1779 tests，OK，skipped=6，failed=0，errors=0，elapsed≈227.6s，exit 0。**
  历史 1767 全部保留（零删减），本轮新增 12；真实 Java + MyBatis 夹具（`build_java_project`）真实执行。
- WP-12 12/12 OK（含真实 CLI 两组）；WP-02/03/05/11 受影响模块复跑全绿。
- 未降低原有安全门禁；未修改其他已通过模块；未改 main / 未合并 / 未发布 / 未同步业务项目。

## 8. WP-13 PRODUCTION READINESS CLOSURE（基线 0ff9cd3 → HEAD）

修复真实 Java+MyBatis 双根 PR 主链路的两个代码 Bug，完成 Baseline-aware Gate 策略，统一
Trusted Workflow 定义，并提高 E2E 验收强度。七个工作包全部落地（只处理本任务，不重构其他治理模块）。

### 8.1 WP-01 Asset Checker 双根 Artifact 写入修复
- 根因：`write_artifacts` 用裸 `project_root` 写 legacy `p3a-scan.json`；双根 PR 的 Trusted Core 只读 →
  写入崩溃（scheduler 误报 EXECUTION_FAILED）。
- 修复：新增 `core.engine.artifact.runtime_base()` 单一权威；legacy 原子写入 runtime；写失败抛
  `ArtifactWriteError` 并由 `main()` 映射为显式 **BLOCKED**（exit 2），不再裸崩溃；`baseline-check.py`
  消费者同源读取；单根历史模式完全兼容。
- 证据：`TestWP01AssetDualRoot` **6/6**（runtime 接收、自动创建、只读核心、写失败 BLOCKED、单根兼容、
  baseline 同源读取）。

### 8.2 WP-02 Baseline 合法 SKIPPED
- `_build_manifest` 区分 EXECUTED / LEGIT_NOT_APPLICABLE / LEGIT_EMPTY_SOURCE_SCOPE / ILLEGAL_SKIP；
  合法性由**可信 registry/technology + 可信 Source Manifest + scheduler outcome** 联合判定，不信任
  `outcome.reason` 字符串。Scan Manifest `schema_version: 2`（加性）新增 `skipped_checkers` +
  `checker_states`；`required_checkers` 仅含真实执行项，合法 SKIPPED 不再需要虚构 Artifact。
- fail-closed：必需 checker 缺失 / 已执行但 Artifact 缺失 / 伪造 SKIPPED / provenance 缺失 → block。
- 证据：`TestWP02BaselineLegitimateSkipped` **9/9**（真实双根链路）。

### 8.3 WP-03 Baseline-aware Gate 与治理模式
- `governance.mode` 进入 schema / model / loader / `run_governance` / Gate 聚合；
- **observe** 放宽为**显式 opt-in**（`governance.observe_non_blocking`，默认 false）——未 opt-in 的既有
  项目保持原严格门禁，不静默降门禁；
- **enforce**（及 legacy `review`）：可信正式 baseline + COMPLETE 可比扫描下，历史
  UNCHANGED/EXISTING/RESOLVED → **REVIEW**（CLI exit 0），NEW/EXPANDED/REOPENED → **FAIL**，
  NOT_COMPARABLE / 身份不确定 → **UNKNOWN**，无可信 baseline → **严格 FAIL**；硬完整性（Source Gate
  未 PASS、baseline 不可信、raw BLOCKED）恒 BLOCKED；域/安全检查不被历史豁免。
- 证据：`TestWP03BaselineAwareGate` **9/9**（真实 propose/approve/apply + 策略矩阵）。

### 8.4 WP-04 真实主链路 E2E
- 正常 PR：asset/arch/health PASS、mapper PASS-or-SKIPPED、source gate PASS、baseline
  NOT_INITIALIZED、overall PASS、exit 0；违规 PR：mapper FAIL + finding 锚点 + source gate PASS +
  overall FAIL + exit 2；无 Mapper XML：mapper 合法 SKIPPED、source gate 不 BLOCKED、无
  `BASELINE_ARTIFACT_MISSING:mapper`、overall 不 BLOCKED、exit 0；asset 写失败：overall BLOCKED、exit 3。
- 证据：`TestWP04MainChainE2E` **4/4**（真实 CLI）。

### 8.5 WP-05 Trusted Workflow 收敛
- `.github/workflows/aegis-trusted-gate.yml` = 仓库部署版；`.aegis/runners/github-actions/aegis-trusted-approval.yml`
  = 可复用模板；关键安全不变量由一致性测试保证。部署版显式 `--config`、要求恰好一个非 Fork PR、
  base repo id 匹配、head SHA 与 `workflow_run.head_sha` 交叉校验；Fork PR 显式
  `FORK_PR_UNSUPPORTED` fail-closed 并披露；不执行 PR 源内脚本；保持 workflow_run 默认分支权威。
- 证据：`TestWP05WorkflowConvergence` **3/3** + 既有 `test_wp07_workflow` / `test_wp05_workflow_security` 全绿。

### 8.6 回归证据与诚实边界
- **canonical 全量：1810 tests，OK，skipped=6，failed=0，errors=0，elapsed≈256.8s，exit 0。**
  历史 1779 全部保留（零删减），本轮新增 31；真实 Java + MyBatis 夹具、真实 CLI、真实 baseline 生命周期。
- 未接入：外部审批服务 / KMS / 人类身份（OB-18/19/20）；远程 GitHub Actions 未验证（OB-23）；
  Fork PR 暂不支持（显式 BLOCKED，OB-26）；主范围仍为后缀/路径近似（OB-22）。
- 未改 main / Tag；未合并 / 未发布；未同步业务项目。