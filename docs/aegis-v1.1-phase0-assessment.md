# AEGIS v1.1 — Phase 0 项目感知治理评估报告

- 评估基线：`aegis-v1.0.0`（commit `668b296f2481a1de325319a523125721aaa2cf1e`）
- 目标仓库：`https://gitee.com/adees_undefined/aegis`（本地克隆 `/Users/lianyu_1/GHXXB/aegis`）
- 评估日期：2026-11-24
- 阶段性质：**只读调查 + 设计**。未修改任何 v1.0.0 已跟踪文件，未提交 Git，未安装 Hook/CI，未触碰业务项目与 baseline。
- 配套文档：`docs/aegis-v1.1-roadmap.md`（改进卡 I-01…I-10 的八字段完整论证与分阶段路线图）

---

## 0. 执行摘要

**一句话结论：AEGIS v1.0.0 的治理知识层（规则/标准/流程文档）是项目无关的、可用的；但执行层（6 个 Checker + Gate + Hook/CI 模板）是从 zichan-0324 单体项目"硬拷贝"出来的，路径、模块、表归属、例外全部写死，且门禁协议存在多处"看起来在拦、实际放行"的缺陷。v1.1 的核心工作是把执行层改造成"项目感知"的：统一项目配置 + 项目发现 + 结构化门禁协议 + 版本化安装。**

关键数字（全部经源码核对或 scratch 实证）：

| 维度 | 实测 |
|---|---|
| 仓库规模 | 62 个跟踪文件；7 个脚本共 3063 行；治理 md/yaml 37 份 |
| 硬编码项目路径 | 6/6 个 Checker 全部含 zichan/RuoYi 布局常量 |
| 配置输入 | 0 个脚本读取 registry/profiles/任何项目配置（无 argparse、无 yaml 加载） |
| `sys.exit` 调用 | 7 个脚本合计 **0** 处 —— 退出码完全靠"是否崩溃" |
| 零文件扫描却 PASS | mapper / health / baseline 实证复现（T3/T4/T6/T7b） |
| Gate 文本协议失配 | arch 真实违规打印后 gate 仍判 PASS（T12 实证） |
| Gate 截断缺陷 | >5000 字节 JSON 被截断 → 误判 BLOCKED（T8 实证：6387B） |
| Gate 崩溃静默放行 | gate 崩溃无 OVERALL 行 → Hook 走 else 分支放行（T9/T10 实证） |
| 自带自测 | `gate-check.py test` 9/10（S6 失败），仍 exit 0（T1） |
| 版本元数据 | registry/profiles 均 `0.2.0-draft`，脚本 `0.2.1/0.3.0/0.5.0(-draft)` 混杂，与 tag v1.0.0 不一致 |
| 规则数 | registry 35 条编号规则（EQ×16、ARCH×3、UER×16），**无任何脚本消费该文件** |

三层定位（沿用 aegis-governance 技能框架，v1.1 不改变）：

1. **Agent Runtime**（Hermes/Codex 等）——AEGIS 不实现、不替代；
2. **AEGIS 知识产物**（规则、标准、流程、模板）——v1.0.0 已基本项目无关，v1.1 仅做去项目化清理与文档对齐；
3. **Enforcement 硬门禁**（Checker/Gate/Hook/CI）——v1.1 的主战场，全部改进集中于此层与支撑它的配置/安装/CLI。

---

## 1. 仓库状态检查（任务 §1）

在 `/Users/lianyu_1/GHXXB/aegis` 实际执行：

```text
$ git status --short
（空 —— 工作区干净；本报告与 roadmap 为新增未跟踪文件，不属 v1.0.0 内容）

$ git remote -v
origin  https://gitee.com/adees_undefined/aegis.git (fetch)
origin  https://gitee.com/adees_undefined/aegis.git (push)

$ git rev-parse HEAD
668b296f2481a1de325319a523125721aaa2cf1e

$ git describe --tags --always
aegis-v1.0.0

$ git tag -l
aegis-v1.0.0
```

远端核对（`git ls-remote`）：

```text
668b296f2481a1de325319a523125721aaa2cf1e  HEAD
668b296f2481a1de325319a523125721aaa2cf1e  refs/heads/main
220e326492ba634846e19f3be83fe0023587a3a7  refs/tags/aegis-v1.0.0   （tag 对象）
668b296f2481a1de325319a523125721aaa2cf1e  refs/tags/aegis-v1.0.0^{}（peeled → 同一 commit）
```

结论：

- 当前分支 `main`，HEAD = 唯一 tag `aegis-v1.0.0` 指向的 commit，**本地与远端一致**。
- 仓库为单提交提取历史（从 zichan-0324 monorepo `ef4070a9` 提取，见 README L70 与 PROVENANCE.md）。
- 交叉验证：`~/Downloads/aegis-main.zip`（Gitee 打包，注释 SHA `668b296f…`）解压后与克隆 `diff -rq --exclude=.git` **零差异**。
- **v1.0.0 未被覆盖、未被移动、未被重打 tag。** 本阶段全部动态实验在 scratch 夹具目录执行（见 §2.8），仓库内零写入（除本 docs/ 新增交付物）。
- 注意：`UPGRADE.md:115` 引用的降级 tag `aegis-v0.2.0` **不存在**（`git tag -l` 仅 v1.0.0）——文档缺陷，见 F-18。

---

## 2. 六个 Checker 逐一审计（任务 §2）

通用事实（对全部 6 个脚本成立，grep 全量核验）：

- **根目录假设**：一律 `ROOT = os.getcwd()`（arch:17 / baseline:16 / asset:18 / mapper:20 / health:21 / gate:17）。脚本必须在"特定目录"下运行才正确，且不同脚本要求的 CWD 互相矛盾（见 F-03）。
- **输入配置**：无。没有 argparse、没有 yaml/json 配置加载、不读 `registry.yaml`、不读 profiles。唯一外部输入是 `sys.argv[1]` 子命令（scan/test/init/compare/ci/pre-commit）与 `--json` 开关。
- **退出码**：7 个脚本 `sys.exit` 出现次数均为 0。正常结束恒 exit 0（无论发现多少违规）；exit 1 只来自未捕获异常（崩溃）。
- **输出**：人读 stdout + 写 JSON 到 `{ROOT}/.aegis/assessments/architecture/`（gitignore 忽略该目录）。
- **自测混入生产路径**：arch/asset/mapper/health/baseline/gate 均在主流程内调用 `test_*` 函数，部分自测硬编码 zichan 文件、写 /tmp 临时文件、甚至先崩溃导致正式报告根本不产出。

### 2.1 arch-check.py（647 行，26,680 B）

| 审计项 | 实测 |
|---|---|
| 硬编码路径 | L20 `JAVA_SRC_ROOT={ROOT}/src/main/java`（**死常量，全文件无使用点**）；L21 `MAPPER_XML_ROOT={ROOT}/src/main/resources/mapper`；L284 实际扫描根 `impl_root={ROOT}/service/impl`（与 L20 自相矛盾，且要求 CWD=包根目录）；L352 XML 扫描硬编码 5 个模块目录 `["contract","purchase","deposit","asset","stock"]` |
| 模块识别 | L24-39 `MODULES`：7 个 zichan 模块，前缀 `com.ruoyi.system.*`；L99-104 `classify_module()` 按包前缀匹配；L41-49 `PUBLIC_SERVICES` 白名单写死 |
| 表归属/例外 | L51-65 `TABLE_OWNER` 24 张表（含 `fa_asset_card→fixedasset`，但 `fixedasset` 不在 MODULES 中——幻影 owner）；L69-96 `EXCEPTIONS_ARCH002` 13 个字面键、**12 个唯一键**：`purchase:contract:ContractMainMapper` 在 L70 与 L90 重复定义，后者静默覆盖前者（AST 解析证实） |
| 技术栈假设 | Java + Spring（`@Autowired/@Resource` 三种注入形态正则 L125-174）+ MyBatis XML；单模块 Maven 布局 |
| 输入配置 | 无 |
| 输出格式 | stdout 分节报告；L644 写 `phase2.1-scan.json`；L629 `"version":"0.2.1-draft"`。ARCH-002 违规分类 L314 `EXISTING_EXCEPTION/NEW_VIOLATION`；ARCH-003 XML 违规一律 L383/385 `EXISTING_UNREGISTERED`（无 baseline 区分新旧）；L379 文件路径用 `ROOT+"/../resources/"` 替换，与实际扫描根不一致 |
| 退出码 | 恒 0（无 sys.exit）；**但** L624 主流程调用 `test_three_cases()`（L462 起）硬编码打开 zichan 文件 `service/impl/contract/ContractStageRollbackServiceImpl.java`、`service/impl/purchase/StWarrantyAcceptHeadServiceImpl.java`、`service/purchase/support/PurchaseContractLinkResolver.java`，L528 `open()` 无存在性守卫 → 任何非 zichan 项目 **FileNotFoundError 崩溃 exit 1，且崩溃发生在 JSON 写出之前**（T2 实证） |
| 失败处理 | 无 try/except 包裹扫描；`test_injection_forms()` 每次运行写 `/tmp/aegis_test_injection.java`（测试代码混入生产扫描） |
| 零文件 PASS | `impl_root` 不存在 → `os.walk` 空 → 0 发现、无守卫；XML 目录缺失静默跳过。空项目不崩溃的前提是自测文件存在——实际空项目直接崩溃（比静默 PASS 更糟） |
| stdout 协议 | 违规以 `[FIELD_AUTOWIRED] stock… -> contract.ContractMainMapper` 形式打印，汇总行 `ARCH-002 VIOLATIONS: n`；**字面量 `NEW_VIOLATION`/`WRITE` 只出现在 JSON 与自测打印（L505），从不出现在正式 stdout** → gate 的 arch 文本分支永远匹配不到（T12 实证，见 F-06） |

### 2.2 baseline-check.py（434 行，17,820 B）

| 审计项 | 实测 |
|---|---|
| 硬编码路径 | L16-18 `BASELINE_FILE={ROOT}/.aegis/assessments/architecture/baseline.yaml` —— **文件名 .yaml，内容却是 JSON**（init 用 `json.dump`） |
| 数据来源 | L22-29 `scan_architecture()` 与 L32-36 `scan_assets()` 是**返回 `{}` 的死桩**；真实数据靠解析 arch/asset 的 stdout JSON（L53 读 `phase2.1-scan.json`、L69 读 `p3a-scan.json`）。**无新鲜度校验**：不核对扫描 JSON 的 git_head/时间戳，陈旧或缺失的扫描静默降级 |
| 模块识别 | 无（继承 arch/asset 的模块模型） |
| 输入配置 | 无；子命令 init/compare/test |
| 输出格式 | init 写 baseline（JSON 内容）；compare 打印 diff；L45 `"version":"0.3.0-draft"`。diff 类型：`NEW_VIOLATION / RESOLVED / EXISTING_EXPANDED / NEW_BROKEN_REFERENCE / DELETION_IMPACT`（L264 附近） |
| 退出码 | 恒 0。**baseline 不存在时 compare 打印 ERROR 仍 exit 0 → gate 判 PASS**（T13 实证）；扫描 JSON 缺失 → `sections: []` → "✓ No changes detected"（T6 实证） |
| 失败处理 | init 拒绝覆盖已有 baseline（L156-160，唯一正确的守卫）；`get_git_head()`（L133）在非 git 目录返回空串不报错 |
| 比较语义缺陷 | L220-224：任何文件 hash 变化都报 `EXISTING_EXPANDED`（把"修改"当"扩大"）；L232-240：资产边只处理 `missing_fixture` 的 RESOLVED，**新增的缺失引用不会被标记**；`hash_file` 取 sha256 前 16 位（L142-147） |
| 自测 | L296-390 八场景合成自测；S8（L385-388）写假 baseline `{"version":"1.0","git_head":"abc123"}` 再验证读回—— trivial |
| 版本管理矛盾 | `.gitignore` 忽略整个 `.aegis/assessments/` → **baseline.yaml 默认不进版本库**，"防篡改"自测（S9）只对单机有效，跨机器/跨克隆无共享锚点（F-25） |

### 2.3 asset-check.py（370 行，14,250 B）

| 审计项 | 实测 |
|---|---|
| 硬编码路径 | L19 `TEST_ROOT={ROOT}/RuoYi-Vue/ruoyi-system/src/test`；L20 `SQL_ROOT={ROOT}/RuoYi-Vue/sql`；L21 `MAPPER_ROOT`（**死常量，仅定义无使用**） |
| 模块识别 | 无模块概念；按文件引用关系建图 |
| 技术栈假设 | **仅 Java 测试文件**（L84 `endswith('.java')`）；SQL fixture 为 MySQL 方言（DDL 幂等要求存储过程守卫约定、种子唯一性认 INSERT IGNORE/ON DUPLICATE）；引用正则 L33 |
| 输入配置 | 无 |
| 输出格式 | stdout + L354 `p3a-scan.json`；L336 `"version":"0.3.0-draft"`；summary 含 `test_files_scanned/sql_files_scanned`（L339-340）但**无 execution_status** |
| 退出码 | 恒 0；**但** L225（及 L110/168/196/249/278/340）`os.listdir(SQL_ROOT)` 无守卫 → 无 `RuoYi-Vue/sql` 目录的项目 FileNotFoundError 崩溃 exit 1（T5 实证） |
| 失败处理 | 缺失 fixture 标 L160 `"status":"MISSING"`，但打印时归入 `[EXISTING]`（L304）——**不区分新旧缺失**；目录存在但为空 → 空洞的 "[PASS] All referenced files exist"（L308） |
| 自测污染 | Test 7（L310-323）**每次运行自造** `sql/nonexistent_new_feature.sql` + `test/FakeTest.java` 假引用再删除，并打印 "Status: MISSING" → gate 的 asset 分支匹配 "MISSING"（gate L145-146）**永久触发 REVIEW**，与真实项目状态无关（F-06） |
| 删除影响 | `check_deletion_impact` 存在但从未接线：gate 的 `CHANGED_FILES`（gate L20）全文件仅 1 处、从未赋值 → staged 删除检测是死代码（F-13） |

### 2.4 mapper-check.py（434 行，18,542 B）

| 审计项 | 实测 |
|---|---|
| 硬编码路径 | L21 `MAPPER_ROOT={ROOT}/RuoYi-Vue/ruoyi-system/src/main/resources/mapper`（zichan 布局） |
| 模块识别 | L48-53 `classify_module_from_namespace()`：namespace 含 `.mapper.<mod>.`，模块表硬编码 7 个；L99-104 裸表名回退：前缀 `st_/sys_/deposit_/aa_/fa_/bud_` ∩ TABLE_OWNER —— 全是 zichan 命名约定 |
| 表归属 | L24-46 `TABLE_OWNER` **40 张表**，与 arch-check 的 24 张**漂移**：16 张仅 mapper 有（`sys_user/sys_role/sys_menu/sys_config/sys_dept/sys_dict_*` 等 basic 表 + 8 张业务子表），共有键值无漂移（程序化集合比对证实）。两份真源无同步机制（F-02） |
| 技术栈假设 | MyBatis XML（含 dynamic/include fragment 解析）；MySQL 方言 |
| 分类逻辑 | L195-203：同模块=COMPLIANT；`basic` 表 READ=COMPLIANT（zichan 平台约定写死）；跨模块 WRITE=`ARCH_003_VIOLATION`；跨模块 READ=`CROSS_MODULE_READ`。findings 段 L395 标 `NEW_VIOLATION`，但**无例外注册表接入、无 baseline 对比**——所有跨模块写一律"新增" |
| 输出格式 | stdout **只打印前 10 条 findings**（L423 `findings[:10]`）；L427-431 写 `p3c-scan.json`（`version 0.3.0-draft, mode observe`，**无 execution_status**） |
| 退出码 | 恒 0 |
| 零文件 PASS | **实证 T3/T7b：0 个 XML → stats.total=0、findings=[] → exit 0 → gate PASS**。无任何"扫了个寂寞"守卫 |
| 自测 | 测试矩阵写/删 `/tmp/aegis_p3c_test_*.xml`；`build_test_xml` 死代码 |

### 2.5 health-check.py（709 行，27,373 B）

| 审计项 | 实测 |
|---|---|
| 硬编码路径 | L22 `JAVA_SRC={ROOT}/RuoYi-Vue/ruoyi-system/src/main/java`；L23 `VUE_SRC={ROOT}/RuoYi-Vue3/src/views`；L24 OUT_DIR |
| 模块识别 | 无；按文件扫描 |
| 技术栈假设 | Java（Spring 信号）+ Vue（信号偏 Vue3 Composition API：ref/reactive/computed）；**不支持 Python/纯 TS/React**；L370/381 **静默跳过 <500 字节文件** |
| 评分/分级 | L270-316 Vue 评分（L288 `script_loc>500` 起步）；L320-353 `classify_tier`：**BLOCK 档从未返回（被禁用）**；Java≥12 REVIEW（L327-330 两分支相同，收敛检查是死代码）；Vue≥8 REVIEW 或 ≥5 且 script_ratio>0.6 REVIEW。**实测阈值与 profile 声明（max-lines 800 等）不对应**（F-15） |
| 硬编码目标 | L432-435 "Target File Analysis" 写死 4 个 zichan 文件（ContractMainServiceImpl / AssetInventoryPlanServiceImpl / orderhead/index.vue / ContractExecutionStageSection.vue） |
| 输出格式 | L450 `save_json_report`：L468 **丢弃全部 INFO 级**；L507-524 `execution_status`（仅 errors→BLOCKED；新 BLOCK/REVIEW→COMPLETED_WITH_FINDINGS；否则 PASS）；L528 `"version":"0.5.0"`；L548 写 `phase4-health-gate.json`；`--json` 时 L554 全量 print 到 stdout |
| baseline 断链 | L559-574 `_load_previous_snapshot` 读 `phase4-scan.json` —— **全仓库无任何脚本写该文件**（本 checker 写的是 phase4-health-gate.json）→ 快照恒 None → 所有 finding 恒判 NEW，EXISTING 抑制在交付流程中不可达（F-11） |
| 退出码 | 恒 0；`errors` 参数从未被 main 传入（L704/707 调用无 errors）→ 单文件 IO 错误直接崩溃而非记录 |
| 零文件 PASS | **实证 T4/T7b：0 文件 → execution_status=PASS → gate PASS** |
| 截断交互 | gate 只保留 stdout 前 5000 字符（gate L34）。**实证 T8：20 个 REVIEW 级 Vue 文件 → JSON 6387B → gate 截断后 JSONDecodeError → 误判 BLOCKED**（完整解析应为 REVIEW） |

### 2.6 gate-check.py（365 行，13,966 B）——编排层

| 审计项 | 实测 |
|---|---|
| 硬编码 | L18 `AEGIS_SCRIPTS={ROOT}/.aegis/scripts`；L19 `BASELINE_FILE` 死常量；L20 `CHANGED_FILES = None` **全文件唯一出现、从未赋值**（staged 感知是死代码）；L70-82 build 检查硬编码 `["npm","run","test"]`、cwd=ROOT、timeout 120 |
| 运行器 | L24-42 `run_checker`：脚本缺失→BLOCKED；超时→BLOCKED（arch/baseline/asset/mapper 各 30s、health 60s，L47-67）；异常→UNKNOWN；exit≠0→FAIL；**L34 `stdout[:5000]`、L35 `stderr[:2000]` 截断** |
| 分类协议 | L104-173 `classify_gate(name,result,mode)`：状态短路 L124-131；**arch 分支 L134-138 匹配文本 "NEW_VIOLATION"/"WRITE"——arch 正式 stdout 从不输出这两个字面量 → 分支恒不触发（T12）**；baseline L140-142 文本匹配（可用）；asset L144-146 匹配 "MISSING"——被 asset 自测永久触发；mapper L148-153 匹配 "ARCH_003_VIOLATION"/"CROSS_MODULE"→仅 REVIEW，**BLOCK 不可达**（注释自认"BLOCK 留给 baseline 确认"，但 baseline 并不消费 mapper 结果）；health L155-167 唯一结构化分支（读 execution_status），解析失败→BLOCKED |
| build 检查 | 名为 build 实为 `npm run test`；只捕获 TimeoutExpired → **npm 不存在时 FileNotFoundError 崩溃**（T9）；Java-only 项目恒 FAIL（T7b）；无后端构建检查 |
| gitleaks | L85-99：`which gitleaks` 缺失→SKIPPED/TOOL_MISSING；L98 裸 except |
| 总判定 | L176-189 `compute_overall`：**SKIPPED 被忽略** → 理论上全 SKIPPED 可得 OVERALL PASS（F-09） |
| 模式 | pre-commit（L194-222）只跑 gitleaks+build+baseline **3 项**；ci（L231-239）跑 7 项。README L10 宣称"6 个 checker 在 commit 时运行"与实态不符 |
| 退出码 | **恒 0**（无 sys.exit）。T7b：OVERALL FAIL 仍 exit 0。Hook/CI 只能靠解析 "OVERALL:" 文本行 |
| 崩溃后果 | gate 崩溃 → 无 OVERALL 行 → Hook `GATE_RESULT=''` → else 分支 "✓ 允许提交"（T10 实证）；`GATE_EXIT`（hook L80）捕获后从未使用 |
| 自测 | `test` 模式 10 场景，**S6_complexity_growth 恒 FAIL(got BLOCKED) → 9/10 出厂**（T1），仍 exit 0 |
| 报告 | L216/257 `"version":"0.5.0-draft"`；L270 写 `.aegis/state/ci/phase5-<ts>.json`；L364 帮助文本称 "all 7 checkers" |

### 2.7 Hook 与 CI 模板审计（templates/）

**templates/hooks/pre-commit（102 行）**：

- L3 引用安装脚本 `scripts/hooks/install.sh` —— **该文件不存在**（templates/hooks/ 仅 pre-commit）。
- L12 PATH 回退含 `${HOME:-/Users/lianyu_1}/.local/bin`（**开发者用户名写死**）；L17 JAVA_HOME 写死 homebrew openjdk@17。
- L20  staged 垃圾文件守卫正则含 `D:/ruoyi/uploadPath/`（zichan Windows 上传路径）。
- L40-48 后端编译写死 `mvn -pl ruoyi-admin -am`、`RuoYi-Vue/pom.xml`；L56-72 前端写死 `RuoYi-Vue3/` + `build:prod`。
- L76-100 gate 段：解析 OVERALL 文本；BLOCK/BLOCKED/UNKNOWN→拦截（保守，正确）；REVIEW→放行；**其余（含空串=崩溃）→ "✓" 放行**（T10）；gate 脚本缺失→警告跳过（L97-98）；末行无条件 `exit 0`。

**templates/ci/run.sh（325 行）**：

- L26 `STAGES_REQ="1,2,3,4,5,6,7"` —— **默认不含 stage 8（aegis-gate）**，即 CI 默认跳过 AEGIS 门禁（T11 实证）；文件头却称"七阶段"而实际定义 8 阶段。
- L36 JAVA_HOME 写死；L37 `MYSQL_CMD=(mysql -h127.0.0.1 -P3307 -uroot)`（zichan 本地端口/凭据写死）。
- stage1/2（L84/101）写死 ruoyi-admin/ruoyi-system；stage3（L120/130）写死 surefire 路径；stage4（L146-156）写死 RuoYi-Vue3；stage6（L185-187）写死 zichan 测试命名模式 `Isolation|SqlTest`；stage7（L205-235）写死 `RuoYi-Vue/sql` 与 `ry-vue` schema。
- stage8（L259-284）：解析 OVERALL 文本；REVIEW→记录不升级（observe）；未知状态→BLOCKED（比 hook 保守，正确）。
- L325 `[ "$OVERALL" = "PASS" ] && exit 0 || exit 1` —— CI 本身会传播失败（与 gate-check 恒 0 不同）。

### 2.8 动态实证矩阵（全部在 scratch 夹具执行，仓库零写入）

夹具根：`~/.hermes/cache/scratch/aegis-phase0/`（empty/ 空项目、bigvue/ Vue 夹具、archfx/ 违规夹具、nobase/ 无 baseline、mods/ 脚本副本供 import）。调用方式：`cd 夹具 && python3 <仓库绝对路径>/xxx-check.py`（因脚本 ROOT=CWD）。

| # | 实验 | 结果 | 证明 |
|---|---|---|---|
| T1 | `gate-check.py test`（空项目） | **9/10 PASS，S6 FAIL(got BLOCKED)，exit 0** | 自测带伤出厂；失败不影响退出码 |
| T2 | `arch-check.py`（空项目） | exit 1，FileNotFoundError @L528（PurchaseContractLinkResolver.java），无 JSON 产出 | 非 zichan 项目必崩溃（F-05） |
| T3 | `mapper-check.py scan`（空项目） | exit 0，0 XML，p3c-scan.json total=0，无 execution_status | 零文件 PASS（F-04） |
| T4 | `health-check.py scan --json`（空项目） | exit 0，execution_status=PASS，java/vue total=0 | 零文件 PASS（F-04） |
| T5 | `asset-check.py`（空项目） | exit 1，FileNotFoundError @L225（RuoYi-Vue/sql） | 非 zichan 项目必崩溃（F-05） |
| T6 | `baseline-check.py init+compare`（空项目） | exit 0，sections=[]，"✓ No changes detected"，Git HEAD 空 | 空锚点=全绿（F-10） |
| T7 | `gate-check.py ci`（空项目，无脚本副本） | exit 0，OVERALL BLOCKED；5 checker BLOCKED + build FAIL + gitleaks PASS | 缺失→BLOCKED 正确，但退出码仍 0 |
| T7b | `gate-check.py ci`（空项目+脚本副本） | **exit 0，OVERALL FAIL**；mapper/health/baseline **PASS（零文件）**；arch/asset FAIL（崩溃）；build FAIL（npm 无 package.json） | 零文件门禁放行 + 崩溃计 FAIL 而非 BLOCKED + 恒 0 退出码 |
| T8 | health 20 个 REVIEW 级 Vue（各 ~1512 行） | JSON **6387B**，exec=COMPLETED_WITH_FINDINGS；gate 完整解析=**REVIEW**，截断 5000 后=**BLOCKED** | 截断误判（F-06） |
| T9 | `gate-check.py pre-commit`（PATH 无 npm） | exit 1，FileNotFoundError: 'npm'，**无 OVERALL 行** | build 检查崩溃（F-08） |
| T10 | 用 T9 输出复现 hook 解析逻辑 | GATE_RESULT='' → else 分支 → **"✓ 允许提交"** | 崩溃静默放行（F-07） |
| T11 | run.sh 默认 STAGES_REQ 含 stage8？ | `",1,2,3,4,5,6,7,".find(",8,")<0` → **默认跳过** | CI 默认不跑 AEGIS 门禁（F-17） |
| T12 | arch 真实跨模块注入夹具（stock→contract.ContractMainMapper，无例外） | stdout 打印 `ARCH-002 VIOLATIONS: 1` + `*** NEW VIOLATIONS (unregistered) ***` + `[FIELD_AUTOWIRED] …`；**字面量 NEW_VIOLATION/WRITE 不在 stdout**；classify_gate('arch', PASS, stdout)=**PASS** | gate↔arch 协议失配，真实违规被放行（F-06） |
| T13 | `baseline-check.py compare`（无 baseline） | exit 0 + ERROR 文本 → classify_gate=**PASS** | 缺锚点=放行（F-10） |

### 2.9 治理知识层审计（registry / profiles / templates / 根文档）

- **registry.yaml**：`version 0.2.0-draft / status pilot / mode observe`；35 条编号规则（EQ-01…16、ARCH-001…003、UER-01…16），正文经 `definition_ref` 指向权威源。**无任何脚本读取它**；UPGRADE.md 宣称的"output_format: text 注册自定义 checker"机制在 gate-check 中不存在（checker 列表硬编码）。
- **profiles**（java-spring 112 行 / vue-typescript 111 行，均 0.2.0-draft）：声明工具最低版本与阈值（如 max-lines 800、MethodLength 100），但 health-check 实测阈值（script_loc>500、tier≥8）与之**不对应**；profile 未被任何脚本消费。两 profile 中 "RuoYi" 字样仅出现在"不含 RuoYi 专有命名"的免责声明里（假阳性，不算泄漏）。
- **templates/project/**：5 个模板（assessment / baseline.yaml / dependency-map / exceptions / module-map），**无 aegis-project.yaml 模板**；INSTALLATION.md L47 要求复制的 `PROJECT.md.template` **不存在**。baseline 模板含 observe/review/enforce 三模式——v1.1 配置设计沿用该模式轴。
- **项目专名泄漏（core 内，脚本除外）**：`.aegis/policies/quality-gates.yaml:5-6`（`mvn -f RuoYi-Vue/pom.xml …`）；`.aegis/workflows/task-context.md:25,78`（`project: "zichan-0324"`）；`.aegis/workflows/development-trace.md:43`（`mvn test -pl ruoyi-system -Dtest='**/purchase/**'`）；`.aegis/standards/engineering-quality-standard.md:118,142`（zichan 证据引用，属溯源性质可保留但应标注）。
- **根文档与实态不符**：INSTALLATION.md 引用顶层 `governance/ standards/ policies/ workflows/ scripts/` —— **均不存在**（实际在 `.aegis/` 下，`ls` 证实 5 条 No such file）；README L17-19 快速开始同样引用不存在的顶层目录、且把 hook 复制到 `scripts/hooks/` 而非接线 `.git/hooks/`；README L10 "6 checkers at commit time" 与 pre-commit 实际 3 项不符；UPGRADE.md L115 降级 tag `aegis-v0.2.0` 不存在。
- **.gitignore 设计张力**：忽略 `.aegis/assessments/`（含 baseline）、`.aegis/project-contract.yaml`、`.aegis/project-context/` —— 项目侧治理锚点默认不入库（F-25，需评审拍板）。

---

## 3. 统一项目配置设计：aegis-project.yaml（任务 §3，仅设计）

### 3.1 设计原则

1. **Core/Project 硬分离**：AEGIS Core 只含 schema、默认值、profiles、checker 引擎；**一切项目值（路径/模块/表/例外/命令）只存在于项目仓库的 aegis-project.yaml**。Core 中不得出现 zichan/RuoYi 字面量（现有泄漏按 I-10 清理）。
2. **多模块一等公民**：modules 是列表，每个模块独立声明 source/test/mapper 根与包前缀；单模块只是 len=1 的特例。
3. **可发现、可校验、可迁移**：schema_version 显式；init 发现生成草稿、doctor 校验、update 按版本迁移。
4. **不新增规则编号**：配置只参数化既有 EQ/UER/ARCH 规则的执行，不发明新规则。

### 3.2 完整 schema（v1）

```yaml
schema_version: 1

project:
  project_id: string          # 唯一标识，如 zichan-0324（必填）
  project_name: string        # 显示名（必填）
  project_root: path          # 相对本文件；默认 "."；所有相对路径的锚点（解决 CWD 矛盾）

technology:
  java:
    enabled: bool
    version: "17"             # 语义化字符串
    build_tool: maven|gradle
  frontend:
    enabled: bool
    framework: vue|react|none
    language: typescript|javascript
    package_manager: npm|pnpm|yarn
  python:
    enabled: bool
    version: "3.11"
    build_tool: uv|poetry|pip
  mybatis:
    enabled: bool
    mapper_discovery: auto|explicit   # auto=按 namespace+目录发现

modules:                      # 列表，支持任意多模块、混合技术栈
  - module_id: string         # 项目内唯一（必填）
    module_path: path         # 相对 project_root（必填）
    kind: java|frontend|python|library
    source_roots: [path]      # 相对 module_path，可多个
    test_roots: [path]
    mapper_roots: [path]      # MyBatis XML 根，可多个
    package_prefix: string    # Java 包前缀（模块识别依据）
    owned_tables: [string]    # 表归属唯一真源（取代两份漂移的 TABLE_OWNER）
    dependencies: [module_id] # 允许依赖的模块（ARCH 规则参数）
    public_services: [string] # 允许跨模块注入的公共服务白名单（取代 PUBLIC_SERVICES 常量）

build:
  working_dir: path           # 相对 project_root
  build_command: string       # 后端/整体构建（取代硬编码 npm run test）
  test_command: string
  frontend_build_command: string
  timeout_seconds: int        # 默认 600

governance:
  mode: observe|review|enforce        # 沿用 baseline 模板三模式
  applicable_profiles: [string]       # 引用 core profiles，如 [java-spring, vue-typescript]
  baseline_path: path                 # 默认 .aegis/assessments/architecture/baseline.yaml
  exceptions_path: path               # 例外注册表（取代 EXCEPTIONS_ARCH002 常量）
  checker_settings:
    arch:     { enabled: bool, timeout_seconds: 120 }
    baseline: { enabled: bool, require_fresh_scan: true, max_scan_age_hours: 24 }
    asset:    { enabled: bool, fixture_extensions: [.sql, .json, .csv, .yaml] }
    mapper:   { enabled: bool, barename_fallback: false, shared_read_modules: [basic] }
    health:   { enabled: bool, min_file_bytes: 500, thresholds: { java_review: 12, vue_review: 8 } }
    gate:
      zero_files_policy: BLOCKED|SKIPPED   # 扫零文件时的判定（默认 BLOCKED）
      skipped_policy: BLOCKED|PASS         # 工具缺失 SKIPPED 是否可放行（默认 BLOCKED）
      changed_files_source: git-staged|git-diff|none
```

### 3.3 与现状的映射（每个硬编码常量的去处）

| 现状常量 | 去处 |
|---|---|
| arch MODULES / classify_module 前缀 | `modules[].module_id + package_prefix` |
| arch PUBLIC_SERVICES | `modules[].public_services` |
| arch TABLE_OWNER(24) + mapper TABLE_OWNER(40) | `modules[].owned_tables`（**单一真源**，两 checker 共读） |
| arch EXCEPTIONS_ARCH002（含重复键） | `governance.exceptions_path` 指向的例外文件（加载时查重报错） |
| arch impl_root / MAPPER_XML_ROOT / 5 模块目录表 | `modules[].source_roots / mapper_roots` |
| asset TEST_ROOT / SQL_ROOT | `modules[].test_roots` + asset fixture 根（checker_settings） |
| mapper MAPPER_ROOT / namespace 模块表 / 裸名前缀 | `modules[].mapper_roots / package_prefix`；barename_fallback 默认关 |
| health JAVA_SRC / VUE_SRC / 4 个目标文件 | `modules[].source_roots`（按 kind 分流）；目标文件分析改为可选配置 |
| gate npm run test / gitleaks 假设 | `build.*_command` + 工具探测 |
| 各脚本 ROOT=CWD | `project.project_root` 锚定，CWD 无关 |

### 3.4 多模块示例（抽象示意，**非 zichan 配置入库**）

```yaml
modules:
  - module_id: core-domain
    module_path: backend/core-domain
    kind: java
    source_roots: [src/main/java]
    test_roots: [src/test/java]
    mapper_roots: [src/main/resources/mapper]
    package_prefix: com.example.core
    owned_tables: [t_order, t_order_item]
    dependencies: [platform]
  - module_id: platform
    module_path: backend/platform
    kind: java
    package_prefix: com.example.platform
    owned_tables: [sys_user, sys_dict]
    dependencies: []
  - module_id: web
    module_path: frontend
    kind: frontend
    source_roots: [src]
    dependencies: []
```

Maven aggregator（父 pom + N 子模块）映射为 N 个 java module 条目；Gradle 多项目、npm workspaces 同理。**"存在 pom.xml ≠ 单模块"由发现机制保证（§4）。**

---

## 4. 项目发现机制设计（任务 §4，仅设计）

### 4.1 发现算法（init 阶段执行，产出草稿配置供人工确认）

```text
discover(project_root):
  1. Maven：递归收集 pom.xml
     - <packaging>pom</packaging> 且含 <modules> → aggregator，递归展开子模块
     - 叶子 pom 且存在 src/main/java → 一个 java module（module_id 建议=artifactId）
     - 记录父子关系 → dependencies 草稿
     ★ 绝不因"找到一个 pom.xml"就认定单模块
  2. Gradle：settings.gradle(.kts) 的 include/includeFlat → 子项目列表；
     子项目 build.gradle 含 java plugin → java module
  3. package.json：name + workspaces（npm/yarn/pnpm）→ 前端模块树；
     dependencies 含 vue → framework=vue；含 typescript/tsconfig.json → language=typescript
  4. Python：pyproject.toml（[project]/[tool.poetry]）或 setup.py → python module；
     识别 src-layout / flat-layout
  5. MyBatis：glob **/mapper/**/*.xml + 解析 namespace → 按包前缀归入对应 java module
     的 mapper_roots；同时读 application*.yml 的 mybatis.mapper-locations 交叉验证
  6. 汇总：每个候选模块带 confidence（证据强度）与 evidence（命中文件列表）
  7. 输出 aegis-project.draft.yaml + 发现报告；人工确认后落为正式配置
```

### 4.2 关键约束

- **多模块保真**：aggregator 的每个叶子独立成条目；混合仓库（Java+Vue+Python）各技术栈并存。
- **置信度分级**：强证据（pom modules 声明、settings include）自动采纳；弱证据（裸目录含 .java）仅建议、需确认。
- **不猜测业务语义**：owned_tables/dependencies/public_services 发现阶段只给空草稿或基于 mapper namespace 的建议，**必须由项目方确认**（表归属是治理决策，不是扫描结论）。
- **幂等**：重复 init 不覆盖已确认配置（diff 提示）。
- 发现机制本身不新增任何 EQ/UER/ARCH 规则。

---

## 5. 安装与版本管理设计（任务 §5，仅设计）

### 5.1 获取与固定

- **私有 Gitee 下载**：`git clone --branch <tag> --depth 1` 或 tag archive；凭据走用户既有 git credential helper，**AEGIS 不存储、不索取凭据**。
- **Tag 固定**：安装必须指定 tag（如 aegis-v1.1.0），拒绝裸 main；记录 tag→commit SHA 映射。
- **本地 Core 快照**：core 落于项目 `.aegis/core/`（只读语义），与项目文件（aegis-project.yaml、exceptions、baseline、assessments）物理隔离。
- **version.lock**（项目侧，入库）：

```yaml
aegis_version: aegis-v1.1.0
commit_sha: <40-hex>
schema_version: 1
fetched_at: <ISO8601>
core_checksum: <sha256 of core manifest>
migrations_applied: []
```

### 5.2 更新与迁移

```text
aegis update --to aegis-v1.2.0:
  1. 拉取新 core 到暂存区 .aegis/core.staging/
  2. 比对 schema_version：相同→直接换；不同→按迁移链生成 diff，先 --dry-run 展示
  3. 项目配置迁移只改 aegis-project.yaml（备份 .bak），绝不触碰 exceptions/baseline/业务代码
  4. 原子替换 core（保留 .aegis/core.prev 供回滚），更新 version.lock
  5. 自动跑 doctor 验证；失败→回滚 core.prev + version.lock.bak
```

### 5.3 非破坏性安装（硬约束）

- **AGENTS.md**：已存在→不覆盖；仅当缺少 AEGIS 引用块时提议追加（展示 diff，需确认）。
- **Git Hook**：`.git/hooks/pre-commit` 已存在→不覆盖；安装 `.aegis/hooks/pre-commit.aegis` 并输出手工合并/链式调用指引；`--force` 需显式确认且先备份。
- **项目配置**：aegis-project.yaml 已存在→init 只产出 draft 供 diff。
- **CI**：不修改项目既有 CI 配置；run.sh 模板参数化后由项目方自行接线。
- 本阶段（Phase 0）**不执行任何安装**。

---

## 6. CLI 架构设计（任务 §6，仅设计）

单一入口 `bin/aegis`（Python，stdlib-only 起步），分发到 core；六个 checker 保留独立可调用（向后兼容），新增 `--config` 参数。

| 命令 | 职责 | 关键行为 | 退出码 |
|---|---|---|---|
| `aegis init` | 发现→草稿配置→非破坏性脚手架→version.lock | §4 发现算法；§5.3 非破坏约束；`--dry-run`/`--no-hook` | 0 成功 / 1 需人工确认 / 2 环境错误 |
| `aegis doctor` | 环境与配置体检 | python/java/node/npm/gitleaks 探测；schema 校验；core 完整性（checksum）；hook 接线状态；baseline 存在性与新鲜度；profiles 可解析 | 0 健康 / 1 警告 / 2 阻断 |
| `aegis check` | 运行门禁 | 子命令 pre-commit/ci/all；按配置选择 checker；**结构化 JSON 协议**（不再文本匹配）；`--json` 报告；`--mode` 覆盖 | 0 PASS / 1 REVIEW(observe) 或 BLOCK(enforce) / 2 BLOCKED/UNKNOWN |
| `aegis update` | core 升级与配置迁移 | §5.2 流程；`--check` 干跑；`--rollback` | 0 / 1 迁移需确认 / 2 失败已回滚 |

设计要点：

- **check 的退出码语义是 v1.1 门禁可信的根基**：BLOCKED/UNKNOWN 必须非 0，Hook 不再需要解析文本（保留 OVERALL 行仅作人读冗余）。
- doctor 是 update/init 的内置收尾步骤，也可独立运行（CI 环境健全性检查）。
- CLI 不实现 Agent Runtime 职能（不派活、不审批）；risk-routing/approval 仍属运行时层。

---

## 7. 缺陷登记册（F-01…F-25）

每项改进的完整八字段论证（当前实现/实际缺口/源码证据/修改范围/依赖关系/风险等级/测试方案/验收条件）见 `docs/aegis-v1.1-roadmap.md` 改进卡 I-01…I-10。

| ID | 缺陷 | 关键证据 | 归属改进卡 |
|---|---|---|---|
| F-01 | 6/6 checker 硬编码 zichan/RuoYi 路径 | arch:20,21,284,352 / asset:19-21 / mapper:21 / health:22-23 | I-02 |
| F-02 | 模块/表/例外模型写死且双源漂移 | MODULES arch:24-39；TABLE_OWNER 24 vs 40（16 表漂移）；EXCEPTIONS 重复键 arch:70,90；幻影 owner fixedasset | I-02 |
| F-03 | CWD 假设互相矛盾 | arch 扫描要 CWD=包根（284），输出要 CWD=项目根（644）；全部 ROOT=getcwd | I-02 |
| F-04 | 零文件扫描却 PASS | T3/T4/T6/T7b；mapper/health/baseline 无守卫 | I-03 |
| F-05 | 自测混入生产路径致 foreign 项目崩溃 | arch:462,528,624（T2）；asset:225（T5）；/tmp 写入 | I-04 |
| F-06 | gate↔checker 协议失配+截断 | arch 文本分支死（T12，gate:134-138）；asset 自测 MISSING 永触发（asset:310-323，gate:144-146）；mapper BLOCK 不可达（gate:148-153）；5000 截断（gate:34，T8） | I-05 |
| F-07 | gate 恒 exit 0 + 崩溃静默放行 | 无 sys.exit（T7b）；hook else 放行（T9/T10）；GATE_EXIT 未用（hook:80） | I-05 |
| F-08 | build 检查硬编码 npm run test | gate:70-82；Java-only FAIL（T7b）；无 npm 崩溃（T9） | I-06 |
| F-09 | SKIPPED 被总判定忽略 | gate:176-189；gitleaks 缺失→SKIPPED（gate:89） | I-05/I-06 |
| F-10 | baseline 机制失真 | JSON 装 .yaml（baseline:16-18）；死桩 22-36；无新鲜度；缺失→PASS（T13）；空→PASS（T6）；hash 变化=EXPANDED（220） | I-07 |
| F-11 | health 基线断链+语义缺陷 | phase4-scan.json 无写入方（559-574）；<500B 跳过（370,381）；BLOCK 档禁用；4 目标文件写死（432-435）；errors 未传（704,707） | I-08 |
| F-12 | mapper 无例外/baseline 接入 | 全部跨模块写=NEW_VIOLATION（395）；basic READ 约定写死（198）；裸名前缀（99-104）；top-10 打印（423） | I-08 |
| F-13 | asset 删除检测死代码+单语言 | CHANGED_FILES 恒 None（gate:20）；仅 .java（84）；MySQL 方言约定 | I-08 |
| F-14 | gate 自测 S6 出厂失败 | T1：9/10，S6_complexity_growth FAIL(got BLOCKED) | I-05 |
| F-15 | 配置/规则/执行三层脱节 | 无脚本读 registry/profiles；health 阈值与 profile 不符；UPGRADE 自定义 checker 宣称无实现 | I-01/I-10 |
| F-16 | Hook 模板项目化 | hook:12（用户名）,17,20（D:/ruoyi）,42-45,56-67；install.sh 缺失（hook:3） | I-10 |
| F-17 | CI 模板项目化+默认跳过 gate | run.sh:26（T11）,37（3307/root）,84,101,146-148,185-187,211,234 | I-10 |
| F-18 | 根文档与实态不符 | INSTALLATION 顶层目录不存在；PROJECT.md.template 缺失；v0.2.0 tag 不存在（UPGRADE:115）；README:10 宣称失实 | I-10 |
| F-19 | 版本元数据 draft 混杂 | registry/profiles 0.2.0-draft；脚本 0.2.1/0.3.0/0.5.0(-draft)；tag v1.0.0 | I-10 |
| F-20 | core 文档项目专名泄漏 | quality-gates.yaml:5-6；task-context.md:25,78；development-trace.md:43 | I-10 |
| F-21 | 无多模块支持/无发现机制 | 单 src/main/java 假设；无 aggregator 解析 | I-09 |
| F-22 | 无安装/版本锁/迁移机制 | 手工 cp；无 version.lock；hook 安装可覆盖 | I-09 |
| F-23 | 无 CLI | init/doctor/check/update 均不存在 | I-10 |
| F-24 | 超时参数偏紧 | arch/asset/mapper/baseline 30s（gate:47-62），大仓风险 | I-02/I-05 |
| F-25 | baseline 默认不入库 | .gitignore 忽略 .aegis/assessments/ → 锚点单机化 | I-07（需评审拍板） |

---

## 8. 执行纪律自查与待评审决策

### 8.1 纪律自查（任务 §8）

| 约束 | 状态 |
|---|---|
| 不增加 EQ/UER/ARCH 规则编号 | ✅ 本报告与 roadmap 未新增任何规则编号 |
| 不修改 v1.0.0 | ✅ tag/commit 未动；已跟踪文件零修改（git status 仅新增 docs/） |
| 不修改 baseline | ✅ 未触碰任何业务项目 baseline；实验 baseline 仅在 scratch |
| 不修改业务项目 | ✅ zichan/budget-server 等零写入 |
| 不修改正式 Hook 和 CI | ✅ 仅审计 templates/，未安装未接线 |
| 不执行自动安装 | ✅ |
| 不提交 Git | ✅ 无 add/commit/push |
| 不覆盖并行会话文件 | ✅ 克隆前 test -e 守卫；docs/ 为全新路径 |

### 8.2 待用户与架构评审拍板的决策点

1. **F-25 baseline 入库策略**：baseline.yaml 是否应脱离 .gitignore 成为版本化共享锚点？（推荐：入库，否则"防篡改/防漂移"跨机器无效）
2. **零文件/工具缺失的默认判定**：推荐 `zero_files_policy=BLOCKED`、`skipped_policy=BLOCKED`（保守），observe 模式项目可显式放宽——是否同意？
3. **health BLOCK 档**：当前被禁用。v1.1 是恢复 BLOCK 档还是维持 REVIEW 上限？（推荐：维持 REVIEW 上限 + enforce 模式由 gate 升级，避免 checker 各自为政）
4. **模式推进**：observe→review→enforce 按项目逐个推进，v1.1 交付默认 observe——是否同意？
5. **gate 退出码语义变更**（恒 0 → 语义化 0/1/2）会改变现有 hook/CI 行为，需与 I-05 同批交付模板更新——确认接受该破坏性变更窗口？
6. **roadmap 分阶段粒度**：P1…P6 每阶段独立验收、每改进卡独立 commit（不混阶段）——确认？

**Phase 0 到此为止：只读调查与设计已完成，等待用户与架构评审确认后再进入正式开发（每任务单独实施、测试、Gate 验收、独立 commit）。**