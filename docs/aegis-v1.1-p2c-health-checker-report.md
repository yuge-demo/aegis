# AEGIS v1.1 — P2-C 交付报告：Project-aware Health Checker

- 任务：把 EQ-07 Health Checker 改为配置驱动、全模块扫描、证据化职责集中观察。
- 分支：`feature/aegis-v1.1-project-aware-governance`
- 风险档：MEDIUM
- 前置基础：`4ab067a`（P2-B.2）
- 设计记录：`docs/aegis-v1.1-p2c-task-context.md`（Gate 1，先于实施）
- 约束遵守：仅改 `health-check.py` + Health 专项测试 + 本任务 Context/Report；Schema / Loader / Validator / Models / Architecture / Mapper / Asset / Baseline / Gate / Git Hook / CI / 37 条规则**全部未改**（`git diff --name-only` 仅 `health-check.py`）。

---

## 1. 当前实现与问题（改造前）

原版 `health-check.py`（709 行，v0.5.0）的扫描与评分核心：

| 维度 | 原实现 | 问题 |
|---|---|---|
| 项目根 | `ROOT = os.getcwd()`（:21） | 违反配置驱动；换工作目录即错 |
| Java 扫描路径 | 写死 `RuoYi-Vue/ruoyi-system/src/main/java`（:22） | 只扫 ruoyi-system，**遗漏 ruoyi-framework / ruoyi-admin** |
| Vue 扫描路径 | 写死 `RuoYi-Vue3/src/views`（:23） | 单目录、无多模块 |
| 语言 | Java + Vue | **无 TypeScript** |
| 多模块 | 无 | 单路径硬编码 |
| 去重 | 无 | 重叠根会重复计数 |
| 生成目录 | 仅跳过 <500 字节文件 | 不排除 node_modules/target/dist/build/.git |
| 缺失/零文件 | 静默扫 0 个 → PASS | **假 PASS**（工具仓实测：0 文件仍 PASS） |
| 职责观察 | 无 | 只有 LOC/方法/复杂度密度信号 |

**保留的有效核心**（逐字保留，未放宽）：`compute_java_score` 是**密度自适应**模型
（`methods_per_100` / `deps_per_100` / `txn/loc_per_100` / `throws_per_100` / variance 比值），
`compute_vue_score`、`classify_tier(signals, language)`（Java：score≥12 REVIEW，或 score≥7 且 variance>5；
Vue：score≥8，或 score≥5 且 script_ratio>0.6；最低 INFO，**从不返回 PASS/BLOCK**），
以及内置 `test_eight_scenarios()` 8 场景矩阵。

> 关键自我纠正：归档摘要曾把历史评分误述为「简单 LOC 阈值」。全文重读后确认是密度自适应模型，
> 故 P2-C **逐字保留**真实评分核心，仅叠加新能力，满足「不得放宽历史阈值」。

---

## 2. 配置接入设计

- 复用 P1 统一 Config Model：`sys.path.insert(0, .aegis)` + `from core.loader import load_config`，
  与 mapper-check 同范式。**无第二份 YAML 解析器**。
- 项目根：`project_root = Path(cfg.project_root).resolve()`（来自配置）。
  加载失败回退根从 **config_path 派生**（`<root>/.aegis/aegis-project.yaml` 的 `parent.parent`），
  **不用 `os.getcwd()` 推根**（比 mapper:875 的 cwd 回退更严格）。
- 配置发现：`--config` 显式优先；缺省 `Path(os.getcwd())/DEFAULT_CONFIG_RELPATH`
  （仅用于**定位配置文件**，与 mapper:1345 一致；项目根仍取自 cfg）。
- 扫描范围 = 各模块 `source_roots` × 启用的技术栈 Profile：
  - `technology.java.enabled` → Java 模块（kind=java/library）扫 `.java`
  - `technology.frontend.enabled`（framework=vue, language=typescript）→ frontend 模块扫 `.vue/.ts/.tsx/.js/.jsx`
  - kind=python → 明确 SKIPPED（本次不实现 Python Health Scanner）
- Governance：`cfg.governance.checker_settings.health.enabled=false` → 整体 SKIPPED（属性访问，非 dict.get）。
- **现有 Schema 足以描述全部能力**（modules[].kind/source_roots + 全局 technology + gates.health），
  本次**未扩展 Schema**。

禁止项核验：无写死 RuoYi-Vue / ruoyi-system / RuoYi-Vue3；无第二 YAML 解析；无 cwd 推根。
`test_no_hardwired_ruoyi` 用完全自定义模块名验证可扫描。

---

## 3. 全模块扫描结果（真实子进程证据）

混合多模块 fixture（Java×3 + Vue/TS 前端），`scan --json` 实测：

```
execution_status: COMPLETED_WITH_FINDINGS
module_stats:
  ruoyi-admin      PASS  scanned=1  by_lang={java:1}
  ruoyi-framework  PASS  scanned=1  by_lang={java:1}
  ruoyi-system     PASS  scanned=1  by_lang={java:1}
  ui               PASS  scanned=2  by_lang={typescript:1, vue:1}
summary lang totals: java=3, vue=1, typescript=1
```

保证项（均有专项测试）：
- 所有适用模块进入扫描；ruoyi-framework / ruoyi-admin **不被遗漏**（test_02/03）。
- 一个模块失败不被掩盖：good=PASS、bad=BLOCKED 并存，整体 BLOCKED（test_07c）。
- 必需源码路径缺失 → BLOCKED（test_07/07b）；存在但零文件 → BLOCKED（test_08）。
- Profile 未启用 → SKIPPED 并说明原因（java/frontend/python，test_09/09b/09c）。
- 重叠根/跨模块重复路径去重（test_06/06b：scanned=1, dedup_skipped≥1）。
- 排除 node_modules/target/dist/build/.git（test_10：仅 1 文件计入）。
- 不同工作目录执行结果一致，project_root 取自配置（test_11）。
- 每模块输出扫描统计（module_id/files_scanned/by_language/status/dedup_skipped/reasons）。
- 文件路径为**项目根相对路径**（test_project_relative_paths）。

---

## 4. 评分模型变化

**历史信号与阈值：零改动。** 新增项均为**纯附加**：

1. **TypeScript 分析器** `analyze_ts_file` + `compute_ts_score`（密度自适应，与 Java 同构），
   tier 复用 `classify_tier(..., "typescript")`（按 Java 阈值）。
2. **职责集中观察信号**（`compute_responsibility_bonus`，上限 +6，**只加分、绝不降级**）：
   - `remote_call_in_transaction`（事务方法内远端调用）→ +4
   - `dependency_domain_spread`（跨业务域依赖扩散）≥4 → +2，≥3 → +1
   - `max_method_loc`≥120（复杂度集中）→ +1
   - `mixed_stereotype`（@Service+@RestController 混用）→ +2
   - 无强证据时 bonus=0 → 历史 tier 完全不变。
3. 观察项 `injected_dependency_count`（依赖数量异常）等以 INFO 观察输出，附证据。

**不放宽阈值**证明：`test_16_density_score_review_preserved`（god-object 信号 → score≥12 REVIEW）、
`test_16d_low_density_not_over_flagged`（内聚小类 → INFO）、`test_classify_tier_*_thresholds_unchanged`
（Java/Vue 边界逐点断言）、`test_eight_scenarios_preserved`（内置 6/6）。

**不因 LOC 高直接判重构**：`test_12_large_cohesive_not_flagged`（60 字段纯数据类，无职责混乱信号）。

> 已发现的历史缺陷（**保留不修**）：v0.5.0 `method_length_variance` 的 brace 循环在到达方法体 `{`
> 前因 `brace_count==0 and i>start+3` 提前 break，导致 variance 恒≈1.0。修复它会**改变历史评分**
> （违反「历史 REVIEW 保持一致」），故逐字保留；test_15 的高事务 REVIEW 由真实密度信号
> （txn/throw/dep/import）驱动，不依赖该缺陷。登记为遗留观察项（见 §9）。

---

## 5. 多职责识别证据（真实 Finding）

`ruoyi-system/.../MultiRespServiceImpl.java`（module=ruoyi-system）实测：

```
tier=REVIEW  score=13
signal dependency_domain_spread  value=5
  evidence: {domain: com.x.asset, deps:[{type:AssetService, field:assetService, line:11,
             import:com.x.asset.service.AssetService}]}  （另含 order/contract/system/remote 域）
signal remote_call_in_transaction  value=1
  evidence: {method:syncAll, method_line:16, remote_field:remoteUserClient,
             remote_type:RemoteUserClient, call_line:18}
```

- 每个 Finding 给实际证据；能定位时提供**文件+行号**（import 行、字段行、方法行、调用行）。
- **非关键词计数伪装**：`test_no_keyword_count_fake`——注释/字符串里堆砌
  RemoteUserClient/@Transactional 等词，但无真实注入字段/调用 → 不产生职责信号。
  域扩散基于真实 import 包前缀聚类 + @Autowired 字段；远端调用基于事务方法体内对远端字段的真实调用。
- 不能证明职责混乱时只输出 INFO 观察（`test_16b`：简单内聚类 findings=[]）。
- **最高 tier 恒为 REVIEW**（`test_max_tier_review_never_block`：tiers ⊆ {INFO,REVIEW}，无 BLOCK）。
  Gate 是否阻断由统一门禁策略决定（health 在 Gate 仅映射到 PASS/REVIEW/BLOCKED/SKIPPED）。

---

## 6. 测试矩阵

**Health 专项套件 `test_health_check.py`：55/55 OK**（真实子进程 + 读回工件 + 冻结 gate 模块）。
Fixture 三形态：A 单模块 Maven Java、B 多模块 Maven Java、C Java+Vue+TS 混合；全部临时目录，零业务库依赖。

| §8 项 | 覆盖测试 | 结果 |
|---|---|---|
| 1 所有模块扫描 | test_01 | OK |
| 2 framework 不遗漏 | test_02 | OK |
| 3 admin 不遗漏 | test_03 | OK |
| 4 多模块源码路径 | test_04 | OK |
| 5 多 source_roots | test_05 | OK |
| 6 重复路径去重 | test_06 / 06b | OK |
| 7 缺失路径 BLOCKED | test_07 / 07b / 07c | OK |
| 8 零文件 BLOCKED | test_08 | OK |
| 9 Profile 未启用 SKIPPED | test_09 / 09b / 09c | OK |
| 10 生成目录排除 | test_10 | OK |
| 11 不同工作目录 | test_11 | OK |
| 12 大型职责集中类 | test_12 | OK |
| 13 大型多职责 Service | test_13 | OK |
| 14 依赖数量异常 | test_14 | OK |
| 15 高事务复杂度 | test_15 | OK |
| 16 历史 REVIEW 一致 | test_16 / 16b / 16c / 16d + classify_tier + eight_scenarios | OK |
| 17 stdout>5000 | test_17 / 17b / 17c | OK |
| 18 Gate 正确消费 | test_18 / 18b / 18c / 18d | OK |
| 附加 | 证据行号/域进口/混用刻板/反关键词伪装/最高REVIEW/相对路径/无硬编码/配置缺失/必填字段/Baseline×3 | OK |

**回归（P2-C 修改后重跑）：**
- Mapper：**103/103 OK**（6.021s）
- Architecture：**48/48 OK**（0.734s）
- Config（test_project_config）：**80/80 OK**（0.445s）
- Health 内置 8 场景：**6/6 PASS**

---

## 7. Gate 联动

冻结消费协议（`gate-check.run_health_check` = `run_checker("health-check.py",["scan","--json"])`，
stdout`[:5000]` → `json.loads` 读 `execution_status`）**未改**。映射：
BLOCKED→BLOCKED、COMPLETED_WITH_FINDINGS→REVIEW、UNKNOWN→UNKNOWN、else→PASS；rc≠0→FAIL；解析失败→BLOCKED。

**真实子进程 → 冻结 Gate 联动测试**（test_18 系列，手工 cr + `gate.classify_gate("health",cr,"ci")`）：
- PASS 项目 → gate **PASS**
- 多职责 REVIEW → gate **REVIEW**
- 零文件 BLOCKED → gate **BLOCKED**
- Profile SKIPPED → gate **PASS**（冻结协议 else 分支；报告本体保留 SKIPPED+原因）

**大输出协议**（30 个 REVIEW 文件实测）：
```
stdout_len=4769 (<=5000, 完整合法 JSON)
stdout_findings=3  artifact_findings=30  findings_truncated=True  total_review=30
execution_status=COMPLETED_WITH_FINDINGS  → gate REVIEW
```
stdout 恒为 ≤5000 的**完整 JSON**（bounded 视图 + 截断标记），全量 findings 写工件
`phase4-health-gate.json`；关键状态标记在前 5000 字符内。Gate 文本解析协议不变。

### 历史基线差异（如实记录，非协议变更）

| 命令 | 基线（HEAD） | P2-C | 说明 |
|---|---|---|---|
| `gate-check.py test` | 9/10（S6 FAIL got BLOCKED） | **9/10 同** | S6 用合成 dict（非 JSON output）→ classify_gate 解析失败 BLOCKED，**不调 health-check.py**，与本次无关，冻结 gate 测试既有缺陷 |
| `gate-check.py ci` health | ✓ PASS | **⊘ BLOCKED** | 工具仓**无** `.aegis/aegis-project.yaml`。旧 health 用 cwd+写死路径扫 0 文件却**假 PASS**；新 project-aware health 无配置时**如实 BLOCKED**（§4「扫描不完整必须 BLOCKED」）。实测旧版 `execution_status=PASS, java.total=0`，新版 `BLOCKED, CONFIG_NOT_FOUND` |
| `gate-check.py ci` OVERALL | FAIL | **BLOCKED** | health BLOCKED 使 compute_overall 升为 BLOCKED；build/arch/asset/mapper FAIL 为既有（无配置），未变 |

> 此差异是「配置驱动」的**正确后果**，不是回归：在**配置化项目**中 health 正常工作（55 测试证明）。
> 工具仓本身不是被治理项目，无配置 → BLOCKED 是诚实状态。未为消除该差异而恢复假 PASS，未改 Gate。

---

## 8. Git Commit

- 独立提交：`feat(aegis): make health checker project-aware`
- 仅显式暂存本任务文件：`.aegis/scripts/health-check.py`、`.aegis/tests/test_health_check.py`、
  `docs/aegis-v1.1-p2c-task-context.md`、`docs/aegis-v1.1-p2c-health-checker-report.md`。
- **不暂存**他会话未跟踪文件 `docs/aegis-v1.1-phase0-assessment.md`、`docs/aegis-v1.1-roadmap.md`。
- 不 amend 历史提交、不修改 main、不合并、不推送、不创建 Tag。
- diff 规模：`health-check.py` +845/−451（含保留核心 + 配置扫描 + 职责证据 + TS + 输出协议）。
- 本提交包含本报告自身；commit hash 以 `git log -1` 为准（仅 amend 本任务提交以纳入报告，未 amend 任何历史提交）。

---

## 9. 未解决问题 / 遗留

1. **Health baseline 写入机制不可靠（留 P2-E）**：读取端 `_load_previous_snapshot` 读
   `phase4-scan.json`（PREV_SNAPSHOT_RELPATH:43），但写入端 `write_artifact` 写
   `phase4-health-gate.json`（ARTIFACT_RELPATH:42）→ 正式 baseline 永不自填充。
   P2-C **不自动刷新正式 baseline**、不改 `baseline-check.py`。测试证明：外部已有
   `phase4-scan.json` 时正确判 EXISTING_UNCHANGED（不降级），缺失时判 NEW；运行后不产生
   `phase4-scan.json`。可靠写入机制留待 P2-E。
2. **历史 `method_length_variance` 缺陷**（恒≈1.0）：逐字保留以维持历史评分一致；
   修复会改变历史 tier，需独立评估（建议 P2-E 或后续专项，伴随 baseline 重建）。
3. **工具仓 gate ci health=BLOCKED**：因工具仓无项目配置（见 §7），属预期；
   若希望工具仓自检绿，需为其提供配置或调整 gate ci 范围——**超出 P2-C 授权范围，未做**。
4. **Python Health Scanner**：本次不要求，kind=python 明确 SKIPPED。
5. 静态告警：`test_health_check.py` 若干 Pyright `reportOptionalSubscript`（art 可能 None），
   与 `test_mapper_check.py` 既有风格一致，运行期由断言保护，非缺陷。

---

## 10. 完成判据核对

- [x] Gate 1 设计记录先于实施（task-context.md）
- [x] 复用统一 Config Model，无第二 YAML / 无硬编码 / 无 cwd 推根
- [x] 全模块扫描 + BLOCKED/SKIPPED 语义 + 去重 + 生成目录排除 + 每模块统计
- [x] Java/Vue/TypeScript；Python 明确 SKIPPED
- [x] 保留历史信号/阈值；职责证据化、最高 REVIEW、反关键词伪装
- [x] 输出协议（必填字段/相对路径/≤5000 完整 JSON/BLOCKED 标记）；Gate 协议未改
- [x] Baseline 不自动刷新、不降级、不改 baseline-check.py
- [x] 55 Health + 103 Mapper + 48 Arch + 80 Config + 内置 6/6 全绿
- [x] Gate test 9/10 与基线一致；Gate ci 差异如实记录
- [x] 仅改允许文件；独立提交；不动 main/Tag/历史
- [x] 报告生成；**停止，等待独立验收；不进入 P2-D**