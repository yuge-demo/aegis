---
task_id: aegis-v1.1-p2c
phase: P2-C
title: Project-aware Health Checker
risk: MEDIUM
base_commit: 4ab067a
branch: feature/aegis-v1.1-project-aware-governance
agent: Hermes (qwen4-max)
date: 2026-11-25
status: Gate 1 design — approved for implementation
---

# P2-C Task Context / Gate 1 设计记录

## 0. Git 核验（§1）
- HEAD = `4ab067a6da8d65ec918a1d15052b76eed4356902`（P2-B.2）= 当前基础 ✓
- branch = `feature/aegis-v1.1-project-aware-governance` ✓
- `git status`：仅 `?? docs/aegis-v1.1-phase0-assessment.md`、`?? docs/aegis-v1.1-roadmap.md`（他会话，保留不动）
- main = `668b296`，tag aegis-v1.0.0 = `220e326`（均不动）
- 不 amend / 不修改 main / Tag / 历史。

## 1. 现状调查（§2）
读取：health-check.py(709行)、gate-check.py(365行)、core/models.py、core/loader.py、
schema/aegis-project.schema.yaml、既有 phase4-health-gate.json、mapper-check.py 接入范式。

### 1.1 当前扫描路径（缺陷）
- `ROOT = os.getcwd()`（:21）——**禁止**（§3）。
- `JAVA_SRC = {ROOT}/RuoYi-Vue/ruoyi-system/src/main/java`（:22）——写死 RuoYi-Vue/ruoyi-system，**禁止**。
- `VUE_SRC = {ROOT}/RuoYi-Vue3/src/views`（:23）——写死 RuoYi-Vue3，**禁止**。
- `scan_project` 仅 os.walk 这两个硬编码目录，跳过 <500 字节文件。**无多模块、无配置、无 TypeScript**。

### 1.2 Java/Vue 识别方式
- Java：`*.java` 后缀；analyze_java_file 用正则提取 LOC、方法签名、@Autowired/@Resource 依赖、
  @Transactional、import、throw/return/try、字段、构造参数、implements、public/private、方法长度方差、 stereotype。
- Vue：`*.vue` 后缀；analyze_vue_file 提取 SFC 段、script_ratio、ref/reactive、api_calls、props/emits、
  component_imports、watch/computed。
- **无 TypeScript 分析器**（本次新增）。

### 1.3 LOC 与复杂度评分
- compute_java_score：多信号加权（LOC>800/>500、methods>25/>15、autowired>8/>5、transactional>3、
  import>30、throw>10、return>20、try>3、fields>15、ctor_params>5、variance>10/>5、is_service+LOC>600 等）。
- compute_vue_score：LOC>600/>400、script_ratio>0.6、refs>15、api_calls>5、component_imports>8 等。
- classify_tier：java score>=12 REVIEW；>=7 且 variance>5 REVIEW 否则 INFO；>=4 INFO；else PASS。
  vue score>=8 REVIEW；>=5 且 script_ratio>0.6 REVIEW 否则 INFO；>=3 INFO；else PASS。**最高 REVIEW（BLOCK 禁用）**。

### 1.4 Gate 对 Health 的消费（冻结，不改）
- `run_health_check() = run_checker("health-check.py", ["scan","--json"], timeout=60)`。
- run_checker：`output = stdout[:5000]`，`status = PASS if rc==0 else FAIL`。
- `classify_gate("health", cr, mode)`：cr.status BLOCKED/UNKNOWN/SKIPPED/FAIL 直接映射；
  PASS 分支 `json.loads(output)` 读 `execution_status`：BLOCKED→BLOCKED、COMPLETED_WITH_FINDINGS→REVIEW、
  UNKNOWN→UNKNOWN、else→PASS；JSON 解析失败→BLOCKED。
- **关键约束**：stdout 必须是 **≤5000 字符的完整合法 JSON**（截断后仍可 json.loads），否则→BLOCKED。
- health 仅在 **CI 模式**消费（run_test 无 health）。

### 1.5 历史 Finding 登记 / baseline
- 既有 phase4-health-gate.json：version 0.5.0、execution_status PASS、findings=[]、summary 全 0。
- `_load_previous_snapshot()` 读 `phase4-scan.json`，但脚本只写 `phase4-health-gate.json` → **永不命中**，
  baseline_status 恒 NEW。**Health baseline 无可靠写入机制**（§7 如实记录，留 P2-E）。

## 2. 配置接入设计（§3）
复用 P1 统一 Config Model，**禁止第二份 YAML 解析**：
- `AEGIS_DIR = Path(__file__).resolve().parent.parent`；`sys.path.insert(0, str(AEGIS_DIR))`；
  `from core.loader import load_config`、`from core.models import Module`（与 mapper-check 同范式）。
- `DEFAULT_CONFIG_RELPATH = ".aegis/aegis-project.yaml"`；main `--config` 默认 `Path(os.getcwd())/DEFAULT_CONFIG_RELPATH`
  （cwd 仅用于**发现配置文件**，不推断项目根）。
- `project_root = cfg.project_root`（loader 已相对配置文件目录解析）；扫描范围 = `cfg.modules[].source_roots`（绝对路径）。
- 语言/Profile 判定（Schema 事实）：
  - `technology.java.enabled` → kind==java 模块扫 `*.java`。
  - `technology.frontend.enabled` → kind==frontend 模块扫 `*.vue`(Vue) + `*.ts/*.tsx`(TypeScript)。
  - `technology.python.enabled` → 本次**不实现** Python scanner → kind==python 模块 SKIPPED（说明原因）。
  - kind==library → 无源码语言 → SKIPPED。
  - Profile 未启用（java/frontend.enabled=false）→ 对应模块 SKIPPED（说明原因）。
- Schema 无需扩展：source_roots/kind/technology 已能表达全部所需能力。**不修改 Schema/Loader/Validator/Models**。

## 3. 全模块扫描设计（§4）
- 遍历**所有**配置模块；按 kind+Profile 决定扫描语言或 SKIPPED。
- 必需 source_root 缺失 → BLOCKED；存在但零文件 → BLOCKED（fail-closed，gate.zero_files_policy 默认 BLOCKED）。
- 适用模块 source_roots 为空 → BLOCKED（扫描范围未定义）。
- 去重：按 `Path.resolve()` 全局 seen_files；同一物理文件只扫一次；跨模块/嵌套根重复路径归首个模块（排序），
  module_stats 记 dedup 计数。
- 排除生成目录：路径 parts 含 {node_modules,target,dist,build,.git,out,.gradle,.idea,coverage} 即跳过。
- 每模块输出扫描统计（files_scanned、by_language、skipped/blocked 原因、dedup）。
- 一个模块失败（BLOCKED）不被其他模块成功掩盖：任一必需模块 BLOCKED → 整体 execution_status=BLOCKED。

## 4. 健康模型设计（§5）
- **保留**现有 Java/Vue LOC/方法/复杂度信号与阈值（不放宽、不降级历史 REVIEW）。
- **新增可解释职责集中观察信号**（全部基于真实结构证据 + 行号，非关键词计数）：
  1. `dependency_domain_spread`：解析注入字段(@Autowired/@Resource/构造)类型 → import 简名映射 → fqcn 业务域包段，
     统计**不同业务域**数；证据=每个依赖字段(行号+解析 import+域)。
  2. `injected_dependency_count`：注入依赖总数（autowired+resource+ctor）；证据=字段行号列表。
  3. `remote_call_in_transaction`：@Transactional 方法体行范围内出现远端 client 字段调用
     (RestTemplate/WebClient/Feign/*Client/*Api)；证据=方法名+行号+远端调用行号。
  4. `max_method_loc`：最长方法体 LOC（复杂度集中）；证据=方法名+起始行+LOC。
  5. `mixed_stereotype`：@Service 同时含 @RestController/@Controller 端点等跨层职责；证据=注解行号。
- 这些信号产出**观察证据**；不能证明职责混乱时仅 INFO 观察，不强判 REVIEW。
- 对强证据信号（remote_in_transaction、高 domain_spread）给予**小幅**score 贡献（只增不减，不降低历史阈值）。
- **最高 tier 保持 REVIEW**；Gate 是否阻断由统一门禁策略决定（health→REVIEW，observe 不阻断）。
- 新增 TypeScript 分析器：LOC、function/method 数、import 数、class/interface 数、any 使用、最长函数 LOC、
  复杂度(if/for/while/switch/catch/&&/||)；多信号评分，最高 REVIEW。

## 5. Finding 与输出协议（§6）
- 保留 Gate 消费协议：stdout = **compact JSON ≤5000**（execution_status 前置），artifact = 完整报告(indent=2)。
- finding 字段：file(项目根相对)、module_id、language、loc、method_count、score、tier、
  findings(职责观察证据)、severity、baseline_status、type(兼容)。
- 报告顶层：checker、version、execution_status、summary、module_stats、findings、reasons、errors。
- stdout 超 5000 时按 score 截断 findings（REVIEW 优先），置 findings_truncated/findings_total，
  execution_status+summary+module_stats+reasons 恒保留 → 保证 json.loads 成功。
- execution_status ∈ {PASS, COMPLETED_WITH_FINDINGS, BLOCKED, UNKNOWN, SKIPPED}；scan 退出码 0（由 JSON 表达状态）。
- 扫描不完整 → execution_status=BLOCKED（明确标记）。

## 6. Baseline 与历史兼容（§7）
- 保留 `_load_previous_snapshot`(phase4-scan.json) 机制；**不自动刷新正式 baseline**、不写 phase4-scan.json。
- 不将历史 REVIEW 降级 INFO；不修改 baseline-check.py。
- Health baseline 无可靠写入机制 → 如实记录，留 P2-E。无快照时 baseline_status=NEW（无prior记录的诚实结果）。

## 7. 修改限制（§9）
只改：health-check.py、新建 .aegis/tests/test_health_check.py、必要临时 Fixtures、本 Context/Report。
不改：Schema/Loader/Validator/Models、arch/mapper/asset/baseline/gate、Hook/CI、37 规则。
不因 Health 发现问题重构业务项目。

## 8. 验证计划（§8/§10）
- 新建 test_health_check.py：Fixtures A(单模块Maven Java)/B(多模块Maven Java)/C(Java+Vue+TS混合)，18 项覆盖。
- 回归：Health 全量、Mapper 103、Arch 48、Config 80、gate test、gate ci、diff、真实子进程→冻结 Gate、独立 ad-hoc。
- 区分 suite green / ad-hoc / 历史基线差异 / UNKNOWN·BLOCKED·SKIPPED。
- **预期基线差异**：工具仓无 aegis-project.yaml → health 由 PASS（硬编码路径不存在空扫）变 BLOCKED（配置缺失），
  与 mapper P2-B 同理；gate ci OVERALL 仍 FAIL；gate test 无 health 不受影响。如实披露。

## 9. 风险与回滚
- MEDIUM：单 checker 改造，冻结其余。回滚 = `git revert` 本提交（不改历史）。
-  stdout 截断风险：compact + findings 截断保证 ≤5000 合法 JSON（ad-hoc 验证 >5000 场景）。