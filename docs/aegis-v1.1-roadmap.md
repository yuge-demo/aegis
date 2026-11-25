# AEGIS v1.1 — 演进路线图（Phase 0 设计产物）

- 基线：`aegis-v1.0.0`（`668b296f2481a1de325319a523125721aaa2cf1e`），本文件不修改基线任何内容。
- 事实依据：`docs/aegis-v1.1-phase0-assessment.md`（缺陷登记 F-01…F-25，实证 T1…T13）。
- 性质：**仅设计，不实现**。每项改进卡给出八字段论证；正式开发须待评审确认后按阶段启动。
- 硬纪律：不新增 EQ/UER/ARCH 规则编号；不修改 v1.0.0 tag；不修改业务项目 baseline；不修改正式 Hook/CI；不自动安装；**每个改进卡独立实施、独立测试、独立 Gate 验收、独立 Git Commit；严禁多阶段混入一个提交**。

---

## 1. 改进卡（I-01 … I-10）

### I-01 项目配置基座：aegis-project.yaml schema + 加载器 + 校验器

| 字段 | 内容 |
|---|---|
| 当前实现 | 无任何项目配置机制。6 个脚本不读 registry/profiles/任何 yaml（grep 全量核验：无 argparse、无配置加载）；项目值全部是脚本内常量 |
| 实际缺口 | 缺统一配置 schema、加载/校验入口、Core/Project 分离边界；F-15 三层脱节的根因 |
| 源码证据 | assessment §2 通用事实；gate-check.py:17-20（仅 CWD 常量）；registry.yaml 无消费方；profiles 阈值与 health 实测不符（health-check.py:288,320-353 vs profile.yaml） |
| 修改范围 | **新增** core：`schema/aegis-project.schema.yaml`、`core/config.py`（加载/校验/默认值合并）、`templates/project/aegis-project.yaml.template`；不改任何 checker 行为（本卡只建基座） |
| 依赖关系 | 无前置；是 I-02…I-10 的公共前置 |
| 风险等级 | **低**（纯新增，零行为变更） |
| 测试方案 | schema 单测：必填缺失/类型错误/多模块/混合技术栈/非法枚举各样例；加载器对 assessment §3.4 示例与 3 个真实形态夹具（多模块 Maven、Gradle 多项目、Vue+Python 混合）解析通过；重复 module_id/owned_tables 冲突报错 |
| 验收条件 | ① schema 覆盖任务 §3 全部字段（Project/Technology/Modules/Build/Governance）② 校验器对非法配置给出可定位错误 ③ core 内 grep 无 zichan/RuoYi 字面量（模板示例用抽象值）④ 既有 6 checker 行为回归不变（T1-T13 复跑结果一致） |

### I-02 Checker 去硬编码：路径/模块/表/例外全部配置化

| 字段 | 内容 |
|---|---|
| 当前实现 | 路径、模块表、表归属、例外、公共服务白名单全部写死（F-01/F-02/F-03/F-24） |
| 实际缺口 | ① 6/6 checker 只能在 zichan 布局运行 ② TABLE_OWNER 双源漂移（24 vs 40，16 表不一致）③ EXCEPTIONS 重复键静默覆盖 ④ 幻影 owner fixedasset ⑤ CWD 假设矛盾 ⑥ 30s 超时偏紧 |
| 源码证据 | arch-check.py:20-21,24-39,41-49,51-65,69-96（重复键 70/90）,99-104,284,352,379；asset-check.py:19-21；mapper-check.py:21,24-46,48-53,99-104；health-check.py:22-23,432-435；gate-check.py:47-67 |
| 修改范围 | 6 个 checker 的常量区改为从 I-01 加载器取值；`--config` 参数 + project_root 锚定（CWD 无关）；TABLE_OWNER 合并为 modules[].owned_tables 单一真源；例外移入 exceptions_path 文件（加载查重）；超时进 checker_settings；删除死常量（arch JAVA_SRC_ROOT、asset MAPPER_ROOT）与 4 个写死目标文件 |
| 依赖关系 | I-01 |
| 风险等级 | **高**（改变所有 checker 的输入面；zichan 现网行为必须等价回归） |
| 测试方案 | ① zichan 形态夹具：v1.0.0 与 v1.1 对同一夹具的 findings 集合逐条等价（规则编号/分类不变）② 多模块 Maven/Gradle/Vue/Python 夹具各跑通 ③ 空项目不再崩溃（与 I-04 联测）④ 重复例外键加载报错 ⑤ 任意 CWD 下运行结果一致 |
| 验收条件 | ① core 脚本 grep 无项目专名 ② 两份 TABLE_OWNER 漂移归零（单源）③ 例外重复键在加载期暴露 ④ zichan 等价回归通过 ⑤ 多模块夹具每模块独立出报告 |

### I-03 执行状态与零文件防御

| 字段 | 内容 |
|---|---|
| 当前实现 | mapper/health/baseline 扫零文件仍 PASS（F-04）；仅 health 有 execution_status；asset/mapper/baseline 无 |
| 实际缺口 | "扫了个寂寞=全绿"是门禁最危险的失效模式：配置错一个路径，门禁永久放行且无人察觉 |
| 源码证据 | T3（mapper 0 XML exit 0）、T4（health 0 文件 PASS）、T6（baseline sections=[]）、T7b（gate 对三者判 PASS）；mapper-check.py:427-431 无 execution_status；health-check.py:507-524 |
| 修改范围 | 全部 checker 输出统一增加 `execution_status` + `files_scanned`（分类型计数）+ `scan_roots_resolved`；gate 增加零文件判定（`zero_files_policy`，默认 BLOCKED）；声明 enabled 但解析到 0 个扫描根 → BLOCKED 并列出期望路径 |
| 依赖关系 | I-01、I-02（路径解析结果作为判定输入） |
| 风险等级 | **中**（会把"配置错误的静默放行"变成显式 BLOCKED——这正是目的，但需 observe 模式缓冲） |
| 测试方案 | 空项目/错路径/部分根缺失/正常四类夹具 × 6 checker 矩阵；断言零文件→BLOCKED（默认）或显式 SKIPPED+原因（配置放宽时）；gate 端到端复跑 T7b 期望 OVERALL BLOCKED 且退出码非 0（与 I-05 联测） |
| 验收条件 | ① 6/6 checker 输出含 execution_status/files_scanned ② T3/T4/T6 场景复跑不再 PASS ③ 正常项目扫描计数与 v1.0.0 一致 ④ 判定策略可配置且默认保守 |

### I-04 自测与生产扫描分离 + 崩溃防御

| 字段 | 内容 |
|---|---|
| 当前实现 | test_* 混入主流程；arch/asset 在 foreign 项目必崩溃（F-05）；生产扫描写 /tmp |
| 实际缺口 | ① 自测硬编码 zichan 文件导致其他项目 exit 1 且无报告 ② 崩溃被 gate 计为 FAIL 而非 BLOCKED，语义混淆 ③ /tmp 写入与假引用自测污染生产输出 |
| 源码证据 | arch-check.py:462,505,528,624（T2）；asset-check.py:225,310-323（T5）；mapper /tmp/aegis_p3c_test_*.xml；arch /tmp/aegis_test_injection.java；baseline-check.py:296-390 合成自测 |
| 修改范围 | 自测全部移入独立 `test` 子命令（生产 scan 路径零自测）；自测夹具改用 scratch 临时目录（tempfile）而非 /tmp 固定名与项目目录；文件打开加存在性守卫；扫描异常捕获→execution_status=BLOCKED+errors 列表（不再裸崩溃）；删除 asset Test7 假引用自证 |
| 依赖关系 | I-02（路径配置化后自测夹具才能参数化）；与 I-03 协同 |
| 风险等级 | **中** |
| 测试方案 | 空项目/foreign 布局跑 scan：无崩溃、有结构化报告；test 子命令独立运行全绿；断言生产扫描不写 /tmp、不产生假引用；gate 对崩溃场景判 BLOCKED（非 FAIL） |
| 验收条件 | ① T2/T5 场景复跑 exit 结构化（非异常崩溃）② scan 路径 grep 无 test_* 调用 ③ 自测全部可在任意项目目录运行 ④ gate 自测 S1-S10 全绿（为 I-05 的 S6 修复铺路） |

### I-05 Gate 协议统一：结构化判定 + 语义化退出码

| 字段 | 内容 |
|---|---|
| 当前实现 | gate 靠 stdout 文本匹配分类（F-06/F-07/F-09/F-14）；arch 分支恒不触发；asset 被自测永久触发；mapper BLOCK 不可达；5000 截断误判；恒 exit 0；崩溃→hook 放行 |
| 实际缺口 | 门禁的"判定"与"事实"脱节：真实违规放行（T12）、健康项目误拦（T8）、崩溃放行（T10）、失败不传播（T7b） |
| 源码证据 | gate-check.py:34（截断）,104-173（classify_gate：arch 134-138 / asset 144-146 / mapper 148-153 / health 155-167）,176-189（SKIPPED 忽略）,216/257；T1/T8/T10/T12；hook:80-96（GATE_EXIT 未用、else 放行） |
| 修改范围 | ① 全 checker 统一机器可读报告（gate 读 JSON 报告文件而非截断 stdout；stdout 仅人读）② classify_gate 改为消费 execution_status+findings 分类计数，删除全部文本匹配分支 ③ SKIPPED 语义：`skipped_policy` 默认 BLOCKED ④ gate 语义化退出码（0 PASS / 1 REVIEW 或 BLOCK 按 mode / 2 BLOCKED/UNKNOWN）⑤ 修复 S6 自测场景 ⑥ CHANGED_FILES 接线（git diff --cached）⑦ hook/CI 模板同步改为读退出码（OVERALL 行保留为人读冗余） |
| 依赖关系 | I-03（execution_status 统一）、I-04（崩溃→BLOCKED 语义）；模板更新与 I-10 协同但**退出码变更必须与 hook 模板同批交付** |
| 风险等级 | **高**（破坏性变更窗口：现有依赖恒 0 退出码的接线全部受影响；需评审决策点 5 确认） |
| 测试方案 | 协议黄金测试：每 checker 构造 PASS/REVIEW/BLOCK/BLOCKED/SKIPPED 五态报告，断言 gate 分类与退出码；T8 复跑（>5000B）不再误判；T12 复跑真实违规→REVIEW/BLOCK（按 mode）；T10 复跑崩溃→拦截；S6 修复后 test 10/10；staged 删除 fixture 触发 asset 删除检测 |
| 验收条件 | ① classify_gate 无文本匹配（grep 断言）② 五态×6 checker 矩阵全过 ③ T8/T10/T12 复跑达到期望判定 ④ gate test 10/10 ⑤ 退出码语义文档化且 hook/CI 模板同批更新 ⑥ observe 模式下 REVIEW 不拦提交、enforce 模式拦 |

### I-06 构建与密钥扫描配置化

| 字段 | 内容 |
|---|---|
| 当前实现 | build 检查硬编码 `npm run test`@ROOT（F-08）；gitleaks 缺失→SKIPPED 被忽略（F-09） |
| 实际缺口 | Java-only 项目 build 恒 FAIL；无 npm 环境 gate 崩溃；名为 build 实为 test；无后端构建门禁；密钥扫描缺失静默放行 |
| 源码证据 | gate-check.py:70-82（仅捕获 TimeoutExpired）,85-99（gitleaks SKIPPED）；T7b（build FAIL）、T9（npm 崩溃） |
| 修改范围 | build/test/frontend_build 三命令从 `build.*` 配置读取，working_dir/timeout 可配；工具缺失→BLOCKED（TOOL_MISSING）而非崩溃；命令未配置→显式 SKIPPED+原因并受 skipped_policy 约束；gitleaks 策略同上 |
| 依赖关系 | I-01、I-05（退出码/SKIPPED 语义） |
| 风险等级 | **中** |
| 测试方案 | Java-only/Maven+Vue/纯前端/无工具链四类夹具；断言命令按配置执行、缺失工具 BLOCKED、未配置命令显式 SKIPPED；T9 复跑不再崩溃 |
| 验收条件 | ① gate 内 grep 无 "npm" 硬编码 ② 四类夹具判定符合配置 ③ 工具缺失场景退出码 2 ④ 构建命令证据（实际命令行+退出码）入报告 |

### I-07 Baseline 机制修复

| 字段 | 内容 |
|---|---|
| 当前实现 | JSON 装 .yaml；死桩扫描；无新鲜度校验；缺失/空 baseline→PASS（F-10/F-25） |
| 实际缺口 | 锚点不可信：陈旧扫描、缺失锚点、空锚点全部静默全绿；hash 变化误分类为 EXPANDED；新增缺失引用不标记；baseline 默认不入库 |
| 源码证据 | baseline-check.py:16-18,22-36,53,69,99,142-147,156-160,220-224,232-240；T6/T13；.gitignore（.aegis/assessments/ 被忽略） |
| 修改范围 | ① 格式正名（真 YAML 或改名 .json，迁移旧文件）② 记录 git_head+扫描时间戳，compare 校验新鲜度（max_scan_age_hours）③ 缺失 baseline→BLOCKED（init 引导）④ 空 sections→BLOCKED ⑤ hash 变化分类修正（MODIFIED≠EXPANDED）⑥ 新增缺失引用标记 NEW_BROKEN_REFERENCE ⑦ 入库策略按评审决策点 1 落地（推荐：baseline 脱离 ignore） |
| 依赖关系 | I-03（execution_status）、I-05（gate 消费）；入库策略需评审拍板 |
| 风险等级 | **中**（改变 compare 判定面；zichan 现有 baseline 需迁移验证） |
| 测试方案 | 缺失/空/陈旧/新鲜/tampered 五态锚点夹具；hash 变化与新增缺失引用语义测试；旧格式迁移测试；T6/T13 复跑不再 PASS；zichan 真实 baseline 迁移后 diff 等价 |
| 验收条件 | ① 五态锚点判定符合设计 ② 新鲜度校验生效 ③ 迁移无损（zichan 等价）④ 入库策略与评审决议一致 ⑤ init 拒绝覆盖守卫保留 |

### I-08 health/mapper/asset 语义修复

| 字段 | 内容 |
|---|---|
| 当前实现 | health 基线断链、BLOCK 档禁用、<500B 静默跳过（F-11）；mapper 无例外/baseline 接入（F-12）；asset 删除检测死代码、仅 Java（F-13） |
| 实际缺口 | ① phase4-scan.json 无写入方→finding 恒 NEW ② 阈值与 profile 脱节 ③ mapper 跨模块写无新旧区分、basic READ 约定写死 ④ asset 不感知 staged 删除、fixture 语言单一 |
| 源码证据 | health-check.py:370,381,432-435,450,468,507-524,548,559-574,704,707；mapper-check.py:195-203,395,423；asset-check.py:84；gate-check.py:20（CHANGED_FILES） |
| 修改范围 | ① health 写出 phase4-scan 快照（或改读自身上次报告），baseline_status 真实化 ② min_file_bytes/阈值进 checker_settings 并与 profile 对齐 ③ BLOCK 档策略按评审决策点 3（推荐维持 REVIEW 上限）④ mapper 接入 exceptions+baseline（新旧区分），shared_read_modules 配置化，裸名回退默认关 ⑤ asset 接线 CHANGED_FILES（I-05 提供）做删除影响检测，fixture 扩展名可配 ⑥ errors 参数真实传递 |
| 依赖关系 | I-02、I-03、I-05、I-07 |
| 风险等级 | **中** |
| 测试方案 | health 两次运行 NEW→EXISTING 抑制验证；<500B 策略开关测试；mapper 例外命中/未命中×新旧矩阵；asset staged 删除触发 DELETION_IMPACT；多语言 fixture（.json/.csv）引用检测 |
| 验收条件 | ① 二次扫描 EXISTING 抑制生效 ② mapper 违规新旧分类与 baseline 一致 ③ staged 删除场景端到端触发 ④ 阈值与 profile 声明一致（或显式记录差异理由）⑤ 单文件 IO 错误入 errors 不崩溃 |

### I-09 项目发现 + aegis init + 安装/版本管理

| 字段 | 内容 |
|---|---|
| 当前实现 | 无发现机制、无安装器、无 version.lock（F-21/F-22）；README 快速开始手工 cp 且路径错误 |
| 实际缺口 | 多模块项目无法被正确识别（pom.xml≠单模块）；安装可能覆盖项目 AGENTS.md/hook/配置；core 无版本固定与回滚 |
| 源码证据 | assessment §4/§5 设计；README:17-19；INSTALLATION.md:44-50（PROJECT.md.template 缺失）；templates/hooks/pre-commit:3（install.sh 缺失）；git tag -l 仅 v1.0.0 |
| 修改范围 | **新增**：发现引擎（Maven aggregator 递归/Gradle settings/package.json workspaces/Vue 检测/pyproject/MyBatis namespace 归属）、`aegis init`（草稿→确认→非破坏脚手架）、core 快照布局 `.aegis/core/`、version.lock、非破坏安装约束（AGENTS.md/hook/配置不覆盖）、`templates/project/aegis-project.yaml.template` |
| 依赖关系 | I-01（schema）；发现结果供 I-02 消费 |
| 风险等级 | **中**（安装器有副作用面，必须以非破坏约束+干跑兜底） |
| 测试方案 | 六类形态夹具发现正确性（多模块 Maven 3 子模块、Gradle 2 子项目、npm workspaces、Vue+TS、Python src-layout、MyBatis 多根）；已有 AGENTS.md/hook/配置的项目 init 不覆盖（断言原文件 hash 不变）；重复 init 幂等；version.lock 字段完整；凭据不落盘 |
| 验收条件 | ① 六类夹具模块数/类型识别正确 ② "单 pom.xml 多模块"不被折叠 ③ 非破坏三断言通过 ④ init --dry-run 零写入 ⑤ version.lock 含 tag/SHA/schema/checksum ⑥ owned_tables 等治理决策字段只给草稿不自动拍板 |

### I-10 aegis doctor/check/update + 迁移 + 模板参数化 + 文档对齐

| 字段 | 内容 |
|---|---|
| 当前实现 | 无 CLI（F-23）；hook/CI 模板项目化（F-16/F-17）；根文档失实（F-18）；版本 draft 混杂（F-19）；core 文档泄漏（F-20） |
| 实际缺口 | 无体检/升级/迁移入口；CI 默认跳过 gate（stage8）；模板含用户名/3307/ruoyi 模块；文档引用不存在的目录/模板/tag |
| 源码证据 | hook:12,17,20,42-45,56-67；run.sh:26,37,84,101,146-148,185-187,211,234（T11）；INSTALLATION/README/UPGRADE:115；registry/profiles/脚本版本串（assessment §2.9）；quality-gates.yaml:5-6、task-context.md:25,78、development-trace.md:43 |
| 修改范围 | ① `aegis doctor`（环境/配置/core 完整性/hook 接线/baseline 新鲜度）② `aegis check` 封装 I-05 协议 ③ `aegis update`（暂存→schema diff→迁移干跑→原子替换→回滚）+ 配置迁移链 ④ hook/CI 模板全参数化（命令/路径/工具链从配置读；stage8 默认纳入；删除用户名/3307/ry-vue 写死）⑤ 根文档与实态对齐（安装路径、模板清单、tag 引用、checker 数量表述）⑥ 版本元数据统一为 release 语义（随 v1.1.0 tag）⑦ core 文档项目专名清理（证据性引用标注来源） |
| 依赖关系 | I-05（check 协议）、I-09（init/version.lock/update 基础）；模板退出码接线与 I-05 同批 |
| 风险等级 | **中**（update 有副作用面；文档/版本低风险） |
| 测试方案 | doctor 对健康/缺工具/坏配置/坏 core 四类环境判定；update 干跑零写入、迁移前后配置等价、失败自动回滚（core.prev+lock.bak）；模板在抽象夹具上端到端（stage8 默认执行）；文档引用全量存在性校验脚本；版本串一致性 grep |
| 验收条件 | ① 四命令可用且退出码语义文档化 ② update 回滚演练通过 ③ 模板 grep 无项目专名/用户名/端口写死 ④ CI 默认阶段含 gate ⑤ 文档引用校验脚本全绿 ⑥ 全仓版本元数据一致 ⑦ core grep 无 zichan/RuoYi（除标注的溯源证据） |

---

## 2. 分阶段计划与依赖

```text
P1 配置基座        I-01                          （低风险，纯新增）
        │
P2 执行层改造      I-02 → I-03 → I-04            （高风险，等价回归护航）
        │
P3 门禁协议        I-05 + I-06                   （高风险，破坏性变更窗口，模板同批）
        │
P4 锚点与语义      I-07 + I-08                   （中风险，依赖评审决策点 1/3）
        │
P5 发现与安装      I-09                          （中风险，依赖 P1 schema）
        │
P6 CLI 与收尾      I-10                          （中风险，依赖 P3/P5）
```

| 阶段 | 包含改进卡 | 阶段 Gate 验收（全部满足才进入下一阶段） |
|---|---|---|
| P1 | I-01 | schema 覆盖任务 §3 全字段；校验器测试绿；core 无项目专名；v1.0.0 行为回归不变 |
| P2 | I-02, I-03, I-04 | zichan 形态等价回归；多模块夹具跑通；零文件→BLOCKED；foreign 项目不崩溃；每卡独立 commit |
| P3 | I-05, I-06 | 五态×6 checker 协议矩阵；T8/T10/T12 复跑达标；gate test 10/10；退出码语义+模板同批；评审决策点 5 已确认 |
| P4 | I-07, I-08 | 五态锚点判定；NEW→EXISTING 抑制；staged 删除端到端；zichan baseline 迁移等价；决策点 1/3 已落地 |
| P5 | I-09 | 六类形态发现正确；非破坏三断言；version.lock 完整；init 干跑零写入 |
| P6 | I-10 | 四命令验收；update 回滚演练；模板/文档/版本全量校验绿；v1.1.0 tag 准备（**打 tag 本身需用户授权，不在自动流程内**） |

提交纪律：

- 每个改进卡 = 1 个独立 Git Commit（实施+测试+Gate 验收证据同卡）；一个阶段含多卡时逐卡提交，**禁止跨阶段混合提交**。
- 每卡提交前跑该卡测试方案 + 上一阶段回归；Gate 验收不通过不合入。
- v1.0.0 tag 永不移动；v1.1 开发在独立分支（分支名由用户指定），合入与 push 须用户显式授权。

## 3. 测试策略（贯穿各阶段）

1. **夹具矩阵**（scratch 构建，不触碰业务项目）：空项目 / 单模块 Maven / 多模块 aggregator（3 子模块）/ Gradle 多项目 / npm workspaces Vue+TS / Python pyproject / MyBatis 多根 / 混合仓库 / zichan 等价形态。
2. **协议黄金测试**：每 checker 五态（PASS/REVIEW/BLOCK/BLOCKED/SKIPPED）报告 → gate 分类与退出码断言。
3. **回归基准**：T1-T13 全部固化为可复跑脚本（Phase 0 已验证其可复现性），每阶段复跑并记录期望值变化（变化必须能追溯到具体改进卡）。
4. **等价回归**：zichan 形态夹具上 v1.0.0 vs v1.1 findings 逐条比对（规则编号/分类不变，仅判定协议与退出码按设计变化）。
5. **非破坏断言**：安装/更新前后 AGENTS.md、.git/hooks/*、aegis-project.yaml、exceptions、baseline 的 hash 比对。
6. **真实冒烟**：每阶段末在真实起服务/真实 git 仓库环境冒烟（单测绿不够——沿用用户"充分测试"标准）。

## 4. 风险与回滚

| 风险 | 等级 | 缓解 |
|---|---|---|
| 退出码语义变更破坏现有接线 | 高 | I-05 与 hook/CI 模板同批交付；observe 模式缓冲；评审决策点 5 前置确认 |
| checker 去硬编码改变 zichan 现网判定 | 高 | 等价回归夹具逐条比对；配置默认值还原 zichan 现状（项目侧配置，不入 core） |
| 零文件 BLOCKED 误伤配置不全的项目 | 中 | 默认 observe + 显式 SKIPPED 放宽通道；doctor 提前暴露路径问题 |
| update 迁移损坏项目配置 | 中 | 干跑先行 + .bak + core.prev 原子回滚 + doctor 收尾 |
| baseline 入库策略变更引发跨会话冲突 | 中 | 评审决策点 1 拍板后单独交付；与并行会话文件不覆盖纪律叠加 |
| 大仓超时（30s）误判 BLOCKED | 低 | 超时进配置（I-02），默认值按夹具实测校准 |

## 5. 明确不做（Non-Goals）

- 不新增 EQ/UER/ARCH 规则编号；不改变既有规则语义（只参数化执行）。
- 不在 AEGIS 内实现 Agent Runtime（派活/审批/risk-routing 仍属运行时层）。
- 不修改 v1.0.0 tag、不修改业务项目、不修改业务 baseline、不接线正式 Hook/CI。
- Phase 0 不实现任何代码；本路线图全部为设计，实施须逐卡经评审启动。
- 不自动打 v1.1.0 tag、不自动 push——均须用户显式授权。

---

**等待用户与架构评审对 assessment §8.2 六个决策点与本路线图阶段划分确认后，按 P1→P6 逐卡启动正式开发。**