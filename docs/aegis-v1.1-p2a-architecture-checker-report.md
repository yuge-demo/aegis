# AEGIS v1.1 P2-A — Project-aware Architecture Checker 报告

- task_id: AEGIS-V11-P2A
- agent: Hermes (default profile)
- risk_tier: MEDIUM（任务卡指定；命中 risk-tiering：跨模块检测逻辑 + 公共脚本接口适配）
- 分支: feature/aegis-v1.1-project-aware-governance
- 基线 HEAD: 5c8f833e250da3e78e2d40af3cd9849ebb281c34（P1.1.1，已验收）
- 提交关系: 6845d9dd(P1) → 025a30df(P1.1) → 5c8f833e(P1.1.1)；main = aegis-v1.0.0 = 668b296f（不动）
- 状态: 完成，等待用户验收（Gate 1/2/3 均已执行并留证）

## 1. Task Context（实现前）

### 适用规则（registry.yaml 过滤，MUST 优先）

| 规则 | 适用原因 | 验证方式 |
|---|---|---|
| EQ-02/04/05 | arch-check 单一职责：结构识别/依赖判定/报告分层，不复制配置解析（统一 Config Model） | 代码审查：无第二份配置解析；core.loader 唯一入口 |
| EQ-06 | 删除 v1.0.0 硬编码模块表/内嵌测试前的反向依赖检查 | grep 已执行：test_injection_forms/test_three_cases 仅 arch-check.py 内部引用；可执行消费者仅 gate-check（exit code+stdout 标记）与 baseline-check（phase2.1-scan.json） |
| EQ-07 | 重写后文件 LOC 控制 | 函数粒度拆分，报告记录 LOC |
| EQ-08 | 错误路径分级：配置缺失/零扫描=BLOCKED(Tier1 阻断)，例外文件缺失=降级警告(Tier2 必须 WARN)，不可映射=UNKNOWN | 测试覆盖每条错误路径 |
| EQ-09 | 测试证据：独立 fixtures A/B/C + 原注入矩阵保留 | unittest 全量执行输出 |
| EQ-11 | 配置加载不执行命令/代码；YAML 仅 safe_load；pom 仅 stdlib ElementTree 解析 | AST/代码审查 + 测试 |
| EQ-14 | PASS 必须有执行证据；BLOCKED/UNKNOWN 不是 PASS | 退出码语义 0/2/3 |
| EQ-15/16 | 例外登记带可选 expiry；遗留问题记入本报告未解决节 | 例外匹配测试 |
| ARCH-001/002/003 | 循环依赖/模块边界/表所有权检测语义保留 | fixtures 断言 |

N/A：EQ-10（无持久化 schema 变更，phase2.1-scan.json 为 gitignore 工件且字段向后兼容）、UER-*（无 UI）。

### 范围

只改 `.aegis/scripts/arch-check.py` + 新增 `.aegis/tests/test_arch_check.py` + 本报告。
禁改清单（任务卡 §7）：Mapper/Health/Asset/Baseline Checker、Gate Coordinator、Git Hook、CI、治理规则、正式 baseline、任何业务项目。core/schema/templates/policies 一律不动。

### 历史失败基线（Gate 3 对照依据，已复现）

v1.0.0 arch-check.py 在本仓库 exit 1（0.0s）：模块顶层执行 `test_three_cases()` → `arch-check.py:528` 裸 `open()` zichan 业务文件 `service/purchase/support/PurchaseContractLinkResolver.java` → FileNotFoundError。**这是硬拷贝遗留崩溃，不是真实架构违规。** 证据：/tmp/p2a-arch-historical.log；CI 基线 phase5-1795492862.json arch={gate:FAIL,status:FAIL,elapsed:0.0}。
其他历史 FAIL（build/asset/gate S6）与本次无关，不修。

## 2. Gate 1 — 模块识别与依赖判定设计（实现前确认）

### 2.1 配置权威 + Maven 结构证据

- 模块清单、package_prefix、allowed_dependencies、public_services、owned_tables、mapper_roots、exceptions_path **全部来自统一 Config Model**（core.loader.load_config，P1 路径契约：project root 锚定配置文件目录，绝不 os.getcwd() 推断）。本脚本不解析第二份项目配置。
- Maven 发现（discover_maven）：从 project_root/pom.xml 递归 `<modules>`，支持单模块/多模块/多级 aggregator；packaging=pom 或含 `<modules>` 的节点标记为 aggregator——**aggregator 永远不是业务模块**；配置把 java 模块指向 aggregator → BLOCKED。pom 仅用 stdlib ElementTree 解析（不执行、不引新依赖）；解析失败记结构警告，不阻断（配置是权威）。
- 扩展接口：结构发现与依赖判定分离，Gradle/Python 扫描器未来可并列接入 discover_structure 层，判定管线不变（本次不实现）。
- 模块 ID 映射：package_prefix 最长前缀匹配（段边界感知：`pkg == prefix` 或 `pkg.startswith(prefix + ".")`，修复 v1.0.0 裸 startswith 的误匹配）。

### 2.2 依赖判定管线（实际依赖来自源码扫描）

1. 扫描 java 模块 source_roots 下全部 .java（目录所有权=最长 module_path 包含）。
2. parse_java_file：**7 种注入形式检测保留 v1.0.0 语义**（FIELD_AUTOWIRED/FIELD_RESOURCE/CONSTRUCTOR/CONSTRUCTOR_AUTOWIRED/SETTER_AUTOWIRED/SETTER_RESOURCE/LOMBOK_REQUIRED_ARGS）+ import；短类名经 import 表解析为 FQN（resolve_import_type 保留，未命中返回 None）。已逐字取证：构造器正则体与 v1.0.0 完全一致，唯一差异是插值改 `re.escape(class_name)`（对 `\w+` 类名为 no-op）；参数切分 `params_str.split(',')` 两版逐字相同。新增：每条依赖记录 file:line 证据；strip_comments 块注释改为等行数空白（保留行号，检测文本不变）。
3. 跨模块边（import 边 + 注入边）逐条判定：
   - 例外匹配命中 → EXISTING_EXCEPTION（过期 → EXPIRED_EXCEPTION，仍上报不静默）；
   - 否则 target ∉ source.allowed_dependencies → NEW_VIOLATION（DISALLOWED_DIRECTION，含反向依赖）；
   - 否则 target 为 Mapper/ServiceImpl（绕过公共接口）→ NEW_VIOLATION（NON_PUBLIC_INTERFACE）；
   - 否则 service 接口且在 target 模块 public_services 登记 → COMPLIANT；
   - 其余 → CROSS_MODULE（信息级，observe 模式，沿用 v1.0.0 语义）。
   - **allowed_dependencies 只作允许方向，从不生成依赖边。**
4. 例外匹配语义保留 v1.0.0 键：`source_module:target_module:target_class`（短类名），注册表改由 governance.exceptions_path 的 YAML 提供（safe_load）；可选收窄字段 rule/file/operation/expires。必需字段缺失/非法 → BLOCKED；文件缺失 → WARN 降级（空注册表）；文件不可读/语法错 → BLOCKED。
5. 循环：detect_cycles 算法逐字保留；import 图与注入图分别构建（注入图=Spring Bean 依赖循环代理），模块级。
6. ARCH-003：按配置 mapper_roots 扫描 Mapper XML（v1.0.0 正则保留），表所有权=各模块 owned_tables 并集（冲突→UNKNOWN 结构发现并排除该表）；跨所有者引用→EXISTING_UNREGISTERED（v1.0.0 语义），带 file:line。

### 2.3 零扫描保护（不得 PASS）

| 情形 | 状态 |
|---|---|
| 配置缺失/非法（loader 拒绝） | BLOCKED CONFIG_INVALID |
| 无模块 / 无 java 模块 | BLOCKED NO_MODULES / NO_JAVA_MODULES |
| 模块目录或 source_root 不存在 / java 模块无 source_roots | BLOCKED MODULE_PATH_MISSING / SOURCE_ROOT_MISSING / NO_SOURCE_ROOTS |
| java 模块缺 package_prefix | BLOCKED PACKAGE_PREFIX_MISSING |
| java 模块指向 Maven aggregator | BLOCKED AGGREGATOR_AS_MODULE |
| 全部源码为空（0 个 java 文件） | BLOCKED ALL_SOURCES_EMPTY |
| 有文件但全部无法映射到模块 | UNKNOWN PACKAGE_MAPPING_EMPTY |
| 例外注册表非法/不可读 | BLOCKED EXCEPTIONS_INVALID / EXCEPTIONS_UNREADABLE |
| 工件写入失败 | BLOCKED ARTIFACT_WRITE_FAILED |

退出码：0=COMPLETED，2=BLOCKED，3=UNKNOWN。BLOCKED/UNKNOWN **不写** phase2.1-scan.json（陈旧工件不能掩盖失败扫描）。

### 2.4 冻结消费者契约（已逐字核实）

- gate-check.py：exit code 判 PASS/FAIL；stdout 含 `NEW_VIOLATION`+`WRITE` → BLOCK，仅 `NEW_VIOLATION` → REVIEW。P2-A 输出保留标记行。BLOCKED 在 gate 侧呈现 FAIL+原因文本（gate-check 冻结，BLOCKED→gate BLOCKED 的接线属 P2-B，不在本次范围）。
- baseline-check.py：phase2.1-scan.json 必需 summary.{total_findings,new_violations,existing_exceptions,import_cycles,injection_cycles}（compliant 可选）+ findings[].{rule,classification,source_module,target_module,file,target_type,status}；file 为**项目根相对路径**（hash_file 以 cwd 拼接）。全部保留，新增字段只增不改。
- 内嵌测试迁移：v1.0.0 `test_injection_forms` 为 print-only（无断言），其检测代码逐字迁入新测试（包名/类名中性化 com.example.*），print 检查升级为真断言；原版未触发的 plain CONSTRUCTOR 形式由独立新测试覆盖（不冒充历史断言）。test_three_cases 的三分类语义由 fixtures 等价覆盖（COMPLIANT/NEW_VIOLATION/EXISTING_EXCEPTION）。EQ-06 grep 证实无外部调用者。

### 2.5 模块放置

arch-check.py 保持单文件脚本（与同目录 checker 一致），内部按「结构发现 / 解析 / 判定 / 报告」分层函数；不新建抽象层、不新增依赖（PyYAML 已是 core 依赖）。

## 3. Gate 2 — 检测准确性 / 例外匹配 / 循环识别

**结论：PASS（含两处审查/验证发现并已修复的缺陷，见 §3.2、§3.5）。**

### 3.1 注入检测准确性（7/7 形式）

- 原 v1.0.0 `test_injection_forms` 检测代码逐字保留（中性化包名/类名），print-only 检查升级为断言：6 形式（FIELD_AUTOWIRED/FIELD_RESOURCE/CONSTRUCTOR_AUTOWIRED/SETTER_AUTOWIRED/SETTER_RESOURCE/LOMBOK_REQUIRED_ARGS）全部检出。
- plain CONSTRUCTOR（无 @Autowired 注解的公共构造器）由独立新测试 `PLAIN_CTOR_CODE` 覆盖，行号断言精确到构造器声明行。
- 逐字取证（对照 `git show 5c8f833e:.aegis/scripts/arch-check.py`）：构造器正则体两版完全一致，唯一差异为插值 `{class_name_from_content}` → `{re.escape(class_name)}`（类名来自 `\w+` 捕获，escape 为 no-op）；`params_str.split(',')` 参数切分逻辑逐字相同；`resolve_import_type` 未命中返回 None 语义相同。
- 行号证据：`test_block_comment_does_not_shift_evidence_lines`（块注释占 3 行时 import/注入行号不漂移）+ `test_injection_line_numbers_are_accurate` + `test_strip_comments_preserves_line_count` 全部通过。

### 3.2 例外匹配

- 三段键 `source_module:target_module:target_class` 语义保留；可选收窄 rule/file/operation 不匹配即失效（测试覆盖）；expires 过期 → EXPIRED_EXCEPTION 独立计数且仍上报。
- fixture B 实测：登记例外命中 2 条（EXISTING_EXCEPTION），未登记违规 4 条（NEW_VIOLATION），过期后 expired=2、new=2、total=9（绝对值断言）。
- **审查发现并修复**：gate-check（冻结）只按 stdout `NEW_VIOLATION`/`WRITE` 标记升级；EXPIRED_EXCEPTION 原本不打印标记也不计入 new_violations → 仅有过期例外时会静默 PASS。修复：print_report 对过期例外输出 `NEW_VIOLATION … reason=EXPIRED_EXCEPTION` 标记行（JSON 分类不变，baseline 契约不受影响）；新增回归测试 `test_expired_exception_emits_gate_marker`（断言标记含 WRITE → gate BLOCK 路径）。

### 3.3 循环依赖识别

- detect_cycles 算法逐字保留（DFS + rec_stack）；import 图与注入（Spring Bean）图分开构建。
- fixture B 实测：import_cycles=1、injection_cycles=1，均带环路径证据；正常/反向/未允许依赖各有独立断言。
- 已知保留局限（v1.0.0 行为兼容，见 §7）：全局 visited 集合可能漏报仅经由已访问节点可达的环。

### 3.4 零扫描保护（真实 CLI 执行）

- 无配置目录运行：exit 2，输出 `BLOCKED: CONFIG_NOT_FOUND`（不再崩溃）。
- 测试覆盖全部 BLOCKED/UNKNOWN 路径：NO_MODULES/NO_JAVA_MODULES/MODULE_PATH_MISSING/SOURCE_ROOT_MISSING/NO_SOURCE_ROOTS/PACKAGE_PREFIX_MISSING/AGGREGATOR_AS_MODULE/ALL_SOURCES_EMPTY/PACKAGE_MAPPING_EMPTY/EXCEPTIONS_INVALID 等。
- 不同运行目录：从无关 cwd 以 --config 绝对路径运行，结果与项目内运行一致（路径锚定配置目录，非 os.getcwd()）。

### 3.5 提交后 ad-hoc 复验发现：摘要行 gate 词元污染（已修复，追加提交）

- **缺陷**：首版 print_report 的计数摘要行无条件打印 `NEW_VIOLATION: 0` 等大写分类名。冻结 gate-check 按 stdout **子串**匹配 `NEW_VIOLATION`/`WRITE` → 完全合规的项目也会被判 REVIEW，PASS 不可达。v1.0.0 摘要标签为 `ARCH-002 VIOLATIONS:` 等（不含 gate 词元），词元仅在真有违规的明细行输出（v1.0.0:505，受 `if violations:` 保护）——新版摘要行偏离了该隐式契约。
- **发现途径**：提交 930aa94 后的 ad-hoc 定向验证（合规 fixture A 走真实 gate 分类路径）暴露；既有 unittest 无一断言摘要行格式，故套件未拦截。
- **修复**：摘要行改小写中性标签（`new=/exceptions=/expired=/compliant=/cross_module=`），gate 词元只出现在逐条违规/过期例外标记行（语义不变）；代码内注释固化该契约。新增回归测试 `test_compliant_run_emits_gate_markers`（真实子进程跑合规 fixture A：exit 0 且 stdout 不含 `NEW_VIOLATION`/`WRITE`）。
- **修复后证据**：定向 48/48、全量 128/128、ad-hoc 8/8（§4.2）、CI 逐项 IDENTICAL（§4.3）。

## 4. Gate 3 — 完整测试 / 基线对比 / Diff 审查

**结论：PASS。**

### 4.1 测试证据（全部真实执行）

| 套件 | 结果 |
|---|---|
| arch 定向套件 `unittest discover -p test_arch_check.py` | **48/48 OK**（0.779s，含摘要行回归测试） |
| 全量套件 `unittest discover -s .aegis/tests -t .aegis` | **128/128 OK**（1.108s）= 原有 80 + 新增 48 |
| 改动前基线（P1.1.1） | 80/80（本次未删除/弱化任何原有测试） |

fixtures 全部 tempfile 独立目录：A 单模块 Maven、B 多模块+多级 aggregator（platform→core/biz）、C Java+Vue 混合；不依赖真实业务仓库/数据库。

### 4.2 冻结消费者契约实测（ad-hoc，tempfile hermes-verify-p2a-*，跑完已清理）

- baseline-check.py `init` exit 0 + `compare` exit 0，直接消费新 arch 产出的 phase2.1-scan.json；baseline.yaml 9 条边全部 hash 可解析（无 MISSING）→ file 项目根相对路径契约成立。
- gate-check `classify_gate`（冻结代码原样 exec）对真实 arch 输出：PASS+NEW_VIOLATION+WRITE→BLOCK、仅 NEW_VIOLATION→REVIEW、无标记→PASS、FAIL→FAIL，全部符合。
- 真实 CLI 从无关 cwd 运行 exit 0 且标记齐全。
- **修复后复验（hermes-verify-p2a-gatefix-*，8/8 PASS，脚本与 scratch 已清理）**：C1 fixture B→gate BLOCK；C2 合规 fixture A→stdout 无 gate 词元、gate PASS（§3.5 回归点）；C3 缺配置→exit 2 + BLOCKED CONFIG_NOT_FOUND；C4 READ-only 违规→gate REVIEW；C5 过期例外→标记齐全、gate BLOCK；C6 baseline init/compare exit 0 无 MISSING；C7 工件契约字段+相对路径；C8 零扫描→exit 2 BLOCKED。
- 标注：以上为定向 ad-hoc 验证（非仓库 canonical suite 的一部分），与 unittest 套件证据并列。

### 4.3 仓库级 CI 基线对比（历史 FAIL 与本次新增严格区分）

执行 `gate-check.py ci`，修复后报告 phase5-1795502753.json 对照历史基线 phase5-1795492862.json（修复前中间报告 phase5-1795501113.json 亦逐项一致）：

| checker | 历史 | 本次 | 判定 |
|---|---|---|---|
| gitleaks | PASS | PASS | IDENTICAL |
| build | FAIL | FAIL | IDENTICAL（历史遗留，不修） |
| arch | FAIL（崩溃 exit 1，0.0s） | FAIL（干净 BLOCKED exit 2） | gate 判定相同，**原因改变** |
| baseline | PASS | PASS | IDENTICAL |
| asset | FAIL | FAIL | IDENTICAL（历史遗留，不修） |
| mapper | PASS | PASS | IDENTICAL |
| health | PASS | PASS | IDENTICAL |

**PER-CHECKER IDENTICAL: True。** arch 的历史 FAIL 是硬拷贝崩溃（顶层 test_three_cases 裸 open zichan 文件 → FileNotFoundError，证据 /tmp/p2a-arch-historical.log）；本次 FAIL 是干净 BLOCKED CONFIG_NOT_FOUND——本仓库尚未接入项目配置（.aegis/aegis-project.yaml 不存在），属预期行为而非新增缺陷。本次**零新增失败**。

### 4.4 Diff 审查与安全扫描

- 改动面：`.aegis/scripts/arch-check.py`（终态 870 行、32 函数、无 >100 行函数）；新增 `.aegis/tests/test_arch_check.py`（908 行、48 测试）；新增本报告。**禁改清单零触碰**（git status 核实：core/schema/templates/policies/其他 checker/hook/CI/baseline 均未动；两份 Phase 0 未跟踪文档属其他会话，未暂存）。
- EQ-06：无文件删除；内嵌测试迁移前反向依赖 grep 已执行（无外部调用者）。
- 静态安全：py_compile 通过；AST 扫描无 eval/exec/compile/os.system/os.getcwd/subprocess/pty/ctypes/yaml.load 等禁用调用/导入；YAML 仅 safe_load；pom 仅 stdlib ElementTree。
- 密钥扫描：gitleaks protect --staged（提交前执行，结果见 §6）。
- Pyright：本环境 CLI 不可用（which pyright 空、npx --no-install 不可用）→ 以 py_compile+AST+unittest 替代，如实记录为验证局限（§7）。

## 5. Development Trace

- task_id: AEGIS-V11-P2A
- agent: Hermes (default profile)
- risk_tier: MEDIUM
- applied_rules: EQ-02/04/05/06/07/08/09/11/14/15/16、ARCH-001/002/003（详见 §1 表）
- design_decisions:
  1. 配置权威=统一 Config Model（core.loader），Maven 发现只产结构证据，aggregator 永不为业务模块；
  2. 结构发现/解析/判定/报告分层，Gradle/Python 扩展点保留不实现；
  3. 注入检测与例外键语义逐字保留 v1.0.0，新增 file:line 证据与 expires 能力；
  4. 冻结 gate/baseline 契约优先：过期例外经 stdout 标记升级而非改 JSON 分类；
  5. 零扫描一律 BLOCKED/UNKNOWN 且不写工件；
  6. gate 词元（NEW_VIOLATION/WRITE）只允许出现在逐条违规标记行，计数摘要行用中性标签（§3.5 缺陷教训，代码注释固化）。
- changed_files: .aegis/scripts/arch-check.py（重写 + §3.5 修复）、.aegis/tests/test_arch_check.py（新增 + 2 回归测试）、docs/aegis-v1.1-p2a-architecture-checker-report.md（新增）
- verification_evidence: §4.1–4.4（48/48、128/128、CI 逐项 IDENTICAL、契约 ad-hoc 8/8、AST/py_compile 清洁）
- exceptions: 无新增治理例外登记；验证局限=Pyright CLI 缺失（替代手段已列）
- final_status: 完成，等待用户验收；未进入 P2-B

## 6. Commit

- 提交信息: `feat(aegis): make architecture checker project-aware`
- 分支: feature/aegis-v1.1-project-aware-governance；父提交: 5c8f833e（P1.1.1）
- 暂存方式: 逐文件 git add（3 个文件），未用 git add .；未 amend、未合并 main、未推送、未建 Tag
- main 与 aegis-v1.0.0 Tag 保持 668b296f 不变
- 本提交 SHA 见 git log（报告与代码同提交，SHA 自引用无法预填）
- gitleaks protect --staged: PASS（提交前执行）

### 6.1 追加修复提交（§3.5，禁 amend 故独立提交）

- 提交信息: `fix(aegis): keep gate tokens out of arch-check summary line`
- 父提交: 930aa94（首版）；改动面: arch-check.py +6/−3、test_arch_check.py +12、本报告更新
- 暂存方式: 逐文件 git add（3 个文件）；gitleaks protect --staged PASS；未 amend、未合并、未推送、未建 Tag
- 本提交 SHA 见 git log（同上，自引用无法预填）

## 7. 未解决问题（含 EQ-16 技术债登记；assessments/ 被 gitignore，故登记于此）

1. **本仓库未接入项目配置**：无 .aegis/aegis-project.yaml → arch BLOCKED CONFIG_NOT_FOUND（预期；项目接入属后续卡）。v1.0.0 此处是崩溃，本次改为干净阻断。
2. **历史遗留 FAIL 不修**（任务卡 §7 范围外）：build FAIL（前端测试链路）、asset FAIL、gate S6_complexity_growth BLOCKED。
3. **detect_cycles 全局 visited 局限**（v1.0.0 行为保留）：仅经由已访问节点可达的环可能漏报；修复会改变历史行为，留待独立卡评估。
4. **正则解析局限**：无 Java AST；strip_generics 贪婪 `<.*>` 对嵌套泛型/同行多泛型有边界风险；注解换行变体未全覆盖。与 v1.0.0 同等局限，未扩大。
5. **Gradle/Python 扫描未实现**：扩展接口已保留（结构发现层并列接入），本次任务卡明确不强制。
6. **Pyright 不可用**：本环境无 CLI，静态类型检查以 py_compile+AST+测试替代；如需 0 错 0 警证据需先安装 pyright。
7. **gate-check 将 arch BLOCKED 呈现为 FAIL**（冻结契约）：BLOCKED→gate BLOCKED 的语义接线属 P2-B，本次不做。
8. **文档同步滞后**：UPGRADE.md/README 中 checker 描述未随本次更新（§7 只允许改 checker+测试+报告）；建议后续卡统一同步。
9. **规则计数口径**：registry.yaml 实测 35 条（EQ16+UER16+ARCH3），任务卡称 37 条；一律未改，差异来源待用户确认。
