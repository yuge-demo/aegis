# AEGIS v1.1 — P2-C.1 Task Context（Gate 1 设计记录）

- task_id: aegis-v1.1-p2c1-analyzer-extensibility
- agent: Hermes (default profile)
- risk_tier: MEDIUM（单模块 health-check.py 架构演进 + F-39 缺陷修复；可逆；无新表/接口/状态机）
- base_commit: 8e764d2（P2-C）
- branch: feature/aegis-v1.1-project-aware-governance
- 判档: 标准档偏快车道（改动面≤单模块、需求由批准卡完整定义、可逆）→ 自主实施，不拷问。

## 1. Git 核验（已执行）
HEAD=8e764d2=P2-C；branch 正确；main=668b296；tag aegis-v1.0.0=220e326；P2C_IS_ANCESTOR=YES；
工作树仅他会话未跟踪 docs/aegis-v1.1-phase0-assessment.md、docs/aegis-v1.1-roadmap.md（不覆盖）。

## 2. Gate 1 现状调查（真实字段，不猜测）

### technology 真实 Schema 字段（aegis-project.schema.yaml:189-235）
- java: {enabled, version, build_tool[maven,gradle]}
- frontend: {enabled, framework[vue,react,none], language[typescript,javascript], package_manager[npm,pnpm,yarn]}
- python: {enabled, version, build_tool[uv,poetry,pip]}
- mybatis: {enabled}

**结论：Schema 已能表达 Vue/React × JavaScript/TypeScript 全部组合。F-39 是纯分发缺陷，
无需扩展 Schema（不提出 Schema 变更，不等待批准）。**

### F-39 根因（health-check.py）
1. `_EXT_LANG`（:687）= {.java,.vue,.ts,.tsx} —— **无 .js/.jsx/.mjs/.cjs/.mts/.cts**，JavaScript 文件永不映射→静默遗漏。
2. `_module_languages`（:699）前端硬编码返回 {"vue","typescript"} —— **忽略 frontend.language 与 frontend.framework**：
   - Vue+JavaScript 仍只扫 vue+typescript，漏 .js；
   - React+JavaScript 漏 .jsx，且错误地总是含 vue；
   - 部分源码未扫却返回 PASS（无覆盖完整性校验）。

### Gate 消费协议（冻结，gate-check.py:65-67/158-198）
run_health_check = `health-check.py scan --json`；gate 取 stdout[:5000]→json.loads→execution_status；
PASS→PASS / COMPLETED_WITH_FINDINGS→REVIEW / SKIPPED→按 skipped_policy / BLOCKED→BLOCKED / JSON 失败→UNKNOWN。
**部分覆盖必须用现有 COMPLETED_WITH_FINDINGS（REVIEW）表达，不新增顶层状态。**

### Spring 耦合点（§5 需适度隔离）
语言无关 Java 信号：loc/class_name/methods/import_count/throw_count/return_count/try_blocks/fields/
constructor_params/implements_interfaces/public_methods/private_methods/method_length_variance。
Spring/RuoYi 专属：autowired_deps(@Autowired/@Resource)、transactional_count(@Transactional)、
is_service/is_controller/is_domain 路径启发式、analyze_responsibility（注入域跨度/远端事务/混合 stereotype）、
compute_responsibility_bonus、_REMOTE_TYPES、_NON_BUSINESS_PREFIXES。

## 3. 设计

### 3.1 Analyzer Registry（统一注册）
- LanguageAnalyzer：analyzer_id / analyzer_type="language" / supported_languages / supported_extensions /
  supported_profiles / capabilities / analyze(filepath, project_root, framework_adapters)。
- FrameworkAdapter：analyzer_type="framework" / supported_languages / supported_profiles / capabilities /
  augment(content, signals, filepath)（增补信号+观察，不做语言级解析）。
- REGISTRY: analyzer_id→实例；register_analyzer() 注册（仅 Python API，**禁止执行 YAML 指定的 Python 文件**）。
- 注册：JavaLanguageAnalyzer / VueLanguageAnalyzer / TypeScriptLanguageAnalyzer / JavaScriptLanguageAnalyzer(新增) /
  SpringFrameworkAdapter。外部插件发现留待后续阶段。

### 3.2 扩展名→语言（F-39 修复）
- java {.java}；vue {.vue}；typescript {.ts,.tsx,.mts,.cts}；javascript {.js,.jsx,.mjs,.cjs}。
  （.mjs/.cjs/.mts/.cts 由同一正则脚本分析器处理，确认支持。）

### 3.3 配置分发规则（_module_languages 重写，读真实字段）
- kind=java/library：java.enabled→{"java"}，否则 SKIPPED（原因）。
- kind=frontend：frontend.enabled=false→SKIPPED；否则
  script_langs = language==typescript→{typescript} / ==javascript→{javascript} / 未设→{javascript,typescript}（避免静默漏扫）；
  framework==vue→{vue}∪script_langs；framework==react/none→script_langs。
- kind=python：python.enabled→无 Analyzer（记录 enabled-language-missing-analyzer，不得 PASS）；否则 SKIPPED。

### 3.4 Spring 隔离（适度，不大规模重构）
- JavaLanguageAnalyzer.analyze 计算语言级信号后，调用激活的 FrameworkAdapter.augment 增补 Spring 信号。
- SpringFrameworkAdapter.augment 封装 autowired/transactional/stereotype/responsibility（原 analyze_responsibility）。
- 无 Adapter 时语言级分析仍工作（Spring 信号置中性 0/False，observations=[]），并记录能力缺口；不标 PASS 为已执行框架分析。
- analyze_java_file 保留为向后兼容入口（默认应用 Spring Adapter）→ 8 场景与历史评分逐字不变。
- scan_project 按 governance.applicable_profiles 选择 Adapter（java-spring→Spring）；fixture 均含 java-spring→历史一致。

### 3.5 扫描完整性统计（§6）
每个发现文件（排除生成目录）必被分类：
- analyzed_files：语言分析器执行成功。
- skipped_files：去重 + 语言未在该模块启用 + 非源码资产（.json/.md/.css 等）。
- unsupported_files：已知源码扩展名但无可用 Analyzer（如 .py/.rb）。
- discovered_files = analyzed + skipped + unsupported。
- analyzer_counts / framework_adapter_counts：按 id 计数。
- coverage_complete：无 unsupported、无 enabled-language-missing-analyzer、全部分类、无 missing/zero BLOCKED。
状态：missing-root/zero-file/read-error→BLOCKED（保留）；applicable=0 且无 missing-analyzer→SKIPPED；
coverage 不完整或 missing-analyzer 或 has_review→COMPLETED_WITH_FINDINGS（REVIEW）；否则 PASS。

## 4. 适用规则
EQ-04（Registry 命名真实能力：语言分析 vs 框架适配）、EQ-05（分发规则单一来源）、EQ-08（错误路径：
missing/zero→BLOCKED、unsupported→REVIEW 记录、read-error→BLOCKED）、EQ-09（测试证据）、EQ-06（不删文件）。
ARCH：Health Core 不依赖 Spring/Vue/RuoYi（框架检测经 Adapter）。冻结：Gate/Schema/Mapper/Arch/Asset/Baseline/Hook/CI/37 规则。

## 5. 验证计划
保留 P2-C 55 测试 + 新增 A–L fixture（Vue/React×JS/TS、纯 JS/TS、混合、自定义 Adapter、不支持语言、
Analyzer 缺失、Profile 未启用、部分覆盖）；.js/.jsx/.ts/.tsx/.vue 不漏扫；stdout≤5000；全量 Finding 落工件。
回归：Health 全量 / Mapper 103 / Arch 48 / Config 80 / Gate test / Gate CI / 真实子进程→冻结 Gate / 独立 ad-hoc。
区分 suite green 与 ad-hoc。

## 6. 修改范围
health-check.py + Health 测试 + Fixtures + 本 Context/Report。不动冻结清单。
独立提交 feat(aegis): add extensible health analyzer dispatch；不 amend P2-C；不改 main/合并/推送/Tag。

## 7. 完成证据（实施后回填）
- Schema 无需扩展（frontend.framework+language 已覆盖四组合）；F-39 双根因修复（扩展名映射 + 配置驱动分发）。
- Registry：java/vue/typescript/javascript/spring 内置；register_analyzer 仅 Python API；YAML 注入被 reject→BLOCKED。
- Spring 信号移入 SpringFrameworkAdapter.augment；默认 adapter 保留历史评分；无 adapter 语言分析仍工作（framework_adapters_applied=[]）。
- 覆盖统计 7 字段 + missing_analyzer_languages/unsupported_detail；部分覆盖→REVIEW，无新顶层状态。
- 测试：Health 72/72（55 原有+17 新增 A–L+Registry）；Mapper 103/Arch 48/Config 80；canonical discover 303/303。
- Gate test 9/10（S6 既有冻结失败）；Gate CI health BLOCKED/OVERALL BLOCKED（与 P2-C 基线一致，非回归）。
- 独立 ad-hoc hermes-verify-p2c1.py 19/19 ALL_PASS（历史 REVIEW score=13/spread=5/remote=1 零漂移），跑完自删。
- 冻结路径 git diff 为空；仅 health-check.py + test_health_check.py + 本 Context/Report 改动。
- 详见 docs/aegis-v1.1-p2c1-analyzer-extensibility-report.md。完成后停止，等待独立验收，不进入 P2-D。