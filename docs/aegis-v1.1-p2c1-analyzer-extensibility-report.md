# AEGIS v1.1 — P2-C.1 交付报告
## Extensible Analyzer Architecture（F-39 修复 + 可扩展分析器架构）

- **任务**: P2-C.1 — 修复 F-39，建立语言分析器与框架适配器的可扩展架构
- **风险档**: MEDIUM（标准档偏快车道，需求由批准卡完整定义、改动可逆）
- **Base Commit**: `8e764d2`（P2-C）
- **Branch**: `feature/aegis-v1.1-project-aware-governance`
- **Commit message**: `feat(aegis): add extensible health analyzer dispatch`
- **修改文件**: `.aegis/scripts/health-check.py`、`.aegis/tests/test_health_check.py`、`docs/aegis-v1.1-p2c1-task-context.md`、本报告
- **冻结路径零 diff**: gate-check.py / mapper-check.py / arch-check.py / asset-check.py / baseline-check.py / schema / governance / standards / policies / workflows（`git diff --stat` 验证为空）

---

## 1. F-39 修复证据

### 根因（Gate 1 调查确认，双重缺陷）
1. `_EXT_LANG` 仅映射 `{.java, .vue, .ts, .tsx}`，`.js/.jsx/.mjs/.cjs/.mts/.cts` 永不映射 → **静默遗漏**。
2. `_module_languages` 前端分支无条件 `return {"vue", "typescript"}`，完全忽略 `technology.frontend.language` 与 `frontend.framework` → Vue+JS 漏 `.js`、React+JS 漏 `.jsx`，且部分源码未扫描却返回 PASS。

### 修复
- 扩展名→语言映射改由 **Registry 动态生成**（`extension_language_map()`），覆盖 `.js/.jsx/.mjs/.cjs`（JavaScript）与 `.ts/.tsx/.mts/.cts`（TypeScript）、`.vue`、`.java`。
- `_module_languages(module, tech)` 改为**配置驱动**：读取真实字段 `frontend.framework [vue,react,none]` 与 `frontend.language [typescript,javascript]`。
- 新增 `JavaScriptLanguageAnalyzer` 与 `analyze_js_file`（与 TypeScript 共用框架无关的 `_analyze_script_file`）。

### 实测证据（独立 ad-hoc，真实子进程，临时 fixture）
| 场景 | 断言 | 结果 |
|---|---|---|
| Vue + JavaScript | `.js` 扫描数=2、`.vue`=1、coverage_complete=True | PASS |
| React + JavaScript | `.jsx` 扫描数=3、不假定 `.vue`（vue=0） | PASS |
| 纯 JavaScript | `.js/.mjs/.cjs` 全扫描=3 | PASS |
| 纯 TypeScript | `.ts/.mts/.cts` 全扫描=3 | PASS |

**Schema 无需扩展**：`technology.frontend` 已含 `framework`+`language`，足以表达 Vue/React × JS/TS 全部组合（任务卡 §2 触发条件未成立）。

---

## 2. Analyzer Registry 架构

统一注册机制 `REGISTRY` + `register_analyzer(analyzer)`，每个分析器具备：
`analyzer_id` / `analyzer_type` / `supported_languages` / `supported_extensions` / `supported_profiles` / `analyze()`（或 `augment()`）/ `capabilities`（capability metadata）/ `metadata()`。

内置注册：
| analyzer_id | analyzer_type | languages | extensions | profiles |
|---|---|---|---|---|
| java | language | java | .java | java-spring |
| vue | language | vue | .vue | java-spring |
| typescript | language | typescript | .ts/.tsx/.mts/.cts | java-spring |
| javascript | language | javascript | .js/.jsx/.mjs/.cjs | java-spring |
| spring | framework | java | — | java-spring |

分发辅助函数：
- `extension_language_map()`：扩展名→语言（仅 language 分析器）。
- `language_analyzer_for(lang)`：按语言取 Language Analyzer。
- `framework_adapters_for(profiles, language)`：按 profile∩语言取 Framework Adapter 列表。

**安全约束**：注册仅通过 Python API（`register_analyzer`）。**禁止**执行 YAML 中指定的任意 Python 文件；`unknown_fields_policy: reject` 使 YAML 注入 `analyzer_plugin` 路径直接被配置校验拒绝（BLOCKED）——ad-hoc 与单元 `test_yaml_cannot_inject_python_analyzer` 均验证。外部插件发现机制留待后续阶段。

---

## 3. Language Analyzer 与 Framework Adapter 区别

- **Language Analyzer**：语言层面、框架无关的代码分析（LOC、方法/函数、复杂度、import、throws、SFC 结构等）。Health Core 仅依赖此层。
- **Framework Adapter**：框架特有结构与语义，通过 `augment(content, signals, filepath)` **增量贡献**信号，不改写语言核心。

### Spring 信号隔离（任务 §5，适度隔离非大重构）
`analyze_java_file(filepath, project_root, framework_adapters=None)`：
- 语言核心只保留语言级信号（loc/methods/import_count/throw_count/fields/method_length_variance 等）。
- `autowired_deps`、`transactional_count`、`is_service/is_controller/is_domain`、`analyze_responsibility`（依赖域扩散 / 远端调用 in tx）全部移入 `SpringFrameworkAdapter.augment()`。
- 默认 `framework_adapters=None → [SpringFrameworkAdapter()]`，**逐字保留历史评分与 tier**。
- 无 adapter 时 `setdefault` 中性默认（deps=0/txn=0/stereotype=False/observations=[]），语言分析仍运行，`framework_adapters_applied=[]` 明确记录能力缺口——**绝不把未执行的框架分析标为 PASS**。

**独立性实证**：`analyze_java_file(..., framework_adapters=[])` 仍返回 loc>0、methods≥1、tier 正常，autowired_deps=0、applied=[]；同一文件加 Spring adapter 后 autowired_deps=1、applied 含 spring。Health Core 不依赖 Spring/Vue/RuoYi。

---

## 4. 配置分发规则

| module.kind | 条件 | 扫描语言 |
|---|---|---|
| java / library | java.enabled=true | {java} |
| java / library | java.enabled=false | SKIPPED（原因：enabled is false） |
| frontend | frontend.enabled=false | SKIPPED（原因：enabled is false） |
| frontend | framework=vue, language=typescript | {vue, typescript} |
| frontend | framework=vue, language=javascript | {vue, javascript} |
| frontend | framework=react/none, language=typescript | {typescript} |
| frontend | framework=react/none, language=javascript | {javascript} |
| frontend | language 未设 | {javascript, typescript}（两族都扫，避免静默遗漏） |
| python | python.enabled=true | SKIPPED + 全局 missing_analyzer → REVIEW |
| python | python.enabled=false | SKIPPED（原因：enabled is false） |

规则：**不因 framework=Vue 忽略 JavaScript，不因 framework=React 跳过 JSX**。语言由 `frontend.language` 决定，`.vue` 仅在 framework=vue 时纳入。

---

## 5. 支持和不支持的能力

**支持（Language Analyzer）**：Java、Vue（SFC）、TypeScript（.ts/.tsx/.mts/.cts）、JavaScript（.js/.jsx/.mjs/.cjs，本轮新增）。
**支持（Framework Adapter）**：Spring（依赖注入计数、事务边界、stereotype、远端客户端、职责簇）。
**本轮不要求完整实现**：React/Spring/FastAPI 的全部框架语义（React 仅做语言级分发，无专属 adapter；FastAPI 无）。
**不支持（明确记录，绝不静默 PASS）**：`.py/.rb/.go/.kt/.scala/.rs/.php/.cs/.c/.cpp/.h/.swift/.m/.mm` 等源码扩展名 → `unsupported_files` 计数 + `unsupported_detail`（file/extension/reason）+ coverage_complete=False → REVIEW。
**配置启用但无 Analyzer 的语言**（如 python.enabled=true）→ `missing_analyzer_languages` 记录 → 不得 PASS（REVIEW）。

---

## 6. 扫描完整性统计

新增/完善字段（summary 与每个 module_stat 均含）：
`discovered_files` / `analyzed_files` / `skipped_files` / `unsupported_files` / `analyzer_counts` / `framework_adapter_counts` / `coverage_complete`，另含 `missing_analyzer_languages`、`unsupported_detail`、`skipped_lang_disabled`、`skipped_non_source`、`dedup_skipped`。

八项要求落实：
1. 配置范围内每个源码文件都被分类（analyzed / skipped / unsupported）。
2. 支持的文件不静默遗漏（Registry 扩展名全覆盖）。
3. 不支持的文件明确记录（unsupported_detail）。
4. 语言部分覆盖不伪装完整 PASS（skipped_lang_disabled>0 或 unsupported>0 → coverage_complete=False → REVIEW）。
5. Profile 未启用 SKIPPED 且带原因。
6. 启用语言无 Analyzer 不得 PASS（missing_analyzer_languages → REVIEW）。
7. 零文件 BLOCKED 保留（source_roots 存在但零可扫源码 → BLOCKED）。
8. 多模块扫描与去重保留（seen_files 跨模块/跨 root 去重，dedup_skipped 计数）。

**Gate 兼容**：部分覆盖通过现有 `COMPLETED_WITH_FINDINGS` → Gate `REVIEW` 协议表达，**未新增任何顶层状态**。

---

## 7. 测试矩阵

保留 P2-C 原有 **55** 项 + 新增 **17** 项 = Health **72** 项全绿。

| Fixture | 场景 | 关键断言 | 结果 |
|---|---|---|---|
| A | Vue + JavaScript | .js=2/.vue=1，complete，gate PASS | OK |
| B | Vue + TypeScript | .vue=1/.ts+.tsx=2，complete | OK |
| C | React + JavaScript | .jsx+.js=3，vue=0，complete | OK |
| D | React + TypeScript | .tsx+.ts=2，complete | OK |
| E | 纯 JavaScript | .js/.mjs/.cjs=3 | OK |
| F | 纯 TypeScript | .ts/.mts/.cts=3 | OK |
| G | Java + Vue + TS | java=1/vue=1/ts=1，spring adapter=1 | OK |
| H | 自定义 Framework Adapter | 注册+分发+augment 标记 | OK |
| I | 不支持的语言 | unsupported=1，非 PASS，gate REVIEW | OK |
| J | 启用但 Analyzer 缺失 | missing=[python]，非 PASS，gate REVIEW | OK |
| K | Profile 未启用 | SKIPPED + 原因 | OK |
| L | 混合语言部分覆盖 | complete=False，skipped≥1，gate REVIEW | OK |
| — | stdout 预算 + 工件 | stdout≤5000 合法 JSON，工件 20 findings 全留 | OK |
| — | Registry 元数据 | 5 内置 id + metadata 字段齐全 | OK |
| — | 扩展名映射 | 10 扩展名全覆盖 | OK |
| — | 框架独立性 | 无 adapter 语言分析仍工作 | OK |
| — | YAML 禁注入 | analyzer_plugin 被 reject → BLOCKED | OK |

特别验证全部通过：.js/.jsx/.ts/.tsx/.vue 不漏扫、自定义 Adapter 可注册、Adapter 缺失不影响语言 Analyzer、不支持文件不静默 PASS、stdout≤Gate 限制、全部 Finding 落工件。

---

## 8. 回归测试（suite green，区别于 ad-hoc）

| 套件 | 结果 |
|---|---|
| Health 全量 | **72/72 OK** |
| Mapper 回归 | **103/103 OK** |
| Architecture 回归 | **48/48 OK** |
| Config 回归 | **80/80 OK** |
| canonical discover（全量） | **303/303 OK**（286 基线 + 17 新增） |
| Gate test | 9/10（S6_complexity_growth FAIL→BLOCKED 为**既有冻结基线失败**，本轮未触碰） |
| Gate CI | gitleaks PASS / build·arch·asset·mapper FAIL（工具仓无 `.aegis/aegis-project.yaml`）/ health BLOCKED / OVERALL BLOCKED — **与 P2-C 基线逐字一致，非回归** |

**真实子进程 → 冻结 Gate 联动**：Dispatch 测试经 `Project.run()` 真实子进程 + `gate.classify_gate("health", …, "ci")` 断言 PASS/REVIEW/BLOCKED。

**独立 ad-hoc**（`hermes-verify-p2c1.py`，OS 临时目录、跑完自删）：**19/19 ALL_PASS**，含历史 REVIEW 零漂移（MultiRespServiceImpl score=13、dependency_domain_spread=5、remote_call_in_transaction=1，与 P2-C 基线一致）。

---

## 9. Gate 联动

- 冻结消费协议不变：`gate-check.py:run_health_check` 仍 `run_checker("health-check.py", ["scan","--json"])`。
- stdout 恒 ≤5000 完整合法 JSON；`execution_status`/`summary`/`module_stats`/`reasons` 保留；findings 按 REVIEW 优先排序、超限降级、`findings_truncated` 标记；全量 findings 落 `phase4-health-gate.json`。
- 状态映射：PASS→PASS、COMPLETED_WITH_FINDINGS→REVIEW、BLOCKED→BLOCKED、SKIPPED→（带原因）。部分覆盖复用 REVIEW，无新顶层状态。
- 历史阈值未放宽，Health 最高仍 REVIEW（不 BLOCK 业务代码）；零文件/缺失 root 仍 BLOCKED。

---

## 10. Git Commit

- **Message**: `feat(aegis): add extensible health analyzer dispatch`
- **Parent**: `8e764d2`（P2-C，未 amend）
- **Branch**: `feature/aegis-v1.1-project-aware-governance`
- **暂存**: 仅本任务 4 文件显式 `git add`（health-check.py / test_health_check.py / task-context / report）
- **未做**: 不修改 main（`668b296`）、不合并、不推送、不建 Tag（`aegis-v1.0.0`=`220e326` 未动）
- 他会话未跟踪文件 `docs/aegis-v1.1-phase0-assessment.md`、`docs/aegis-v1.1-roadmap.md` 未覆盖。
- Commit hash 见交付摘要 / `git log -1`。

---

## 11. 未解决问题（留待后续阶段）

1. **Health baseline 写入机制不可靠**：读 `phase4-scan.json`、写 `phase4-health-gate.json`，正式 baseline 刷新留 **P2-E**（本轮不自动刷新、不降级历史 REVIEW）。
2. **method_length_variance 历史缺陷保留**：brace 循环提前 break，恒≈1.0；为避免改变历史 tier 本轮不修（与 P2-C 一致）。
3. **React/FastAPI 框架语义**：本轮仅语言级分发，专属 Framework Adapter 留后续。
4. **外部插件发现机制**：本轮仅 Python API 注册，YAML 动态执行被禁止；插件发现留后续阶段。
5. **Gate test S6_complexity_growth** 与 **Gate CI 工具仓无配置**：既有冻结基线状态，非本轮范围。
6. **Pyright 建议性告警**：test_health_check.py 的 `reportOptionalSubscript`（art 为 Optional）与既有 test_mapper_check.py 同风格，非阻塞。

---

**完成后停止，等待独立验收。禁止提前进入 P2-D。**
