# AEGIS v1.1 — P1 / I-01 交付报告：Project Configuration Foundation

| 项 | 值 |
|---|---|
| Task ID | AEGIS-V11-P1-I01 |
| Risk | LOW（纯新增，零现有文件修改） |
| Branch | `feature/aegis-v1.1-project-aware-governance` |
| Base | `aegis-v1.0.0` = `main` = `668b296f2481a1de325319a523125721aaa2cf1e` |
| Agent | Hermes（qwen4-max），快车道判档（task-intake-gate） |
| 日期 | 2026-11-24 |
| 状态 | 实施完成，等待用户验收；未合并 main、未推送、未建 Tag |

---

## 1. 范围与严格限制合规

本次只实施 I-01（统一项目配置基座）。逐项核验：

| 限制 | 证据 |
|---|---|
| 不修改六个 Checker / gate-check.py / 正式基线 / Hook / CI / 治理规则 | `git diff HEAD --name-only -- .aegis/scripts templates/hooks templates/ci .aegis/governance .aegis/policies .aegis/workflows .aegis/standards AGENTS.md` 输出为空；`git diff --stat`（全部 tracked）为空 |
| 不修改任何业务项目 | 全部测试夹具位于 `tempfile.TemporaryDirectory`；未触碰任何业务仓库 |
| 不实现 init / doctor / update / 自动发现 | 新增代码仅 schema + core（loader/validator/models/errors）+ 模板 + 测试；无 CLI 入口、无发现逻辑 |
| 不创建项目实际 baseline | `test_15` 断言 `baseline_path.exists() == False`；P1 只声明路径，不落盘 |
| main / v1.0.0 Tag 不动 | 提交前后 `git rev-parse main` 与 `aegis-v1.0.0^{commit}` 均为 `668b296f…` |
| 不覆盖其他会话修改 | 提交前工作区仅两份未跟踪 Phase 0 文档（保留不暂存）；无 tracked 修改 |
| 只暂存 I-01 文件，禁止 git add . | 逐文件显式 `git add`（清单见 §8） |

## 2. Schema 设计

文件：`.aegis/schema/aegis-project.schema.yaml`（241 行，8157 B）。

**单一结构真源**：所有结构约束（类型、必填、枚举、pattern、min_items/min_length、
默认值、未知字段策略）只声明在该 YAML 中；`core/validator.py` 泛化遍历 schema，
Python 中不重复任何结构字面量（避免 Phase 0 发现的 TABLE_OWNER 双源漂移类缺陷）。
语义规则（唯一性、引用、自依赖、表所有权、argv  sanity、路径包含）在 validator
代码中，因为它们需要跨字段上下文，schema 无法表达。

顶层结构（`schema_version: 1`，`unknown_fields_policy: reject`）：

| 字段 | 类型 | 要点 |
|---|---|---|
| `schema_version` | integer, required | enum `[1]`；扩展必须 bump 版本并走变更评审 |
| `project.project_id` | string, required | slug pattern `^[a-z0-9][a-z0-9_-]{0,63}$`，作为稳定唯一项目键 |
| `project.project_name` | string, required | min_length 1 |
| `project.root` | path | 默认 `".."`；相对**配置文件所在目录**解析 |
| `technology.{java,frontend,python,mybatis}` | map | 各自 `enabled` 默认 false；java.build_tool ∈ maven/gradle；frontend.framework ∈ vue/react/none、language ∈ typescript/javascript、package_manager ∈ npm/pnpm/yarn；python.build_tool ∈ uv/poetry/pip；mybatis.mapper_discovery ∈ auto/explicit（默认 explicit） |
| `modules[]` | list, required, min_items 1 | 支持任意数量模块（多模块 Maven / 混合项目） |
| `modules[].module_id` | string, required | slug pattern；全配置唯一（validator） |
| `modules[].module_path` | path, required | 相对 **project root** |
| `modules[].kind` | string | enum java/frontend/python/library，默认 java |
| `modules[].source_roots / test_roots / mapper_roots` | list[path] | 相对 **module_path**；默认 `[]` |
| `modules[].package_prefix` | string | 可选 |
| `modules[].owned_tables` | list[string] | 全配置一表一主（validator） |
| `modules[].allowed_dependencies` | list[string] | 必须引用已声明 module_id；禁自依赖（原 `dependencies` 按批准更名为 `allowed_dependencies`） |
| `modules[].public_services` | list[string] | 可选 |
| `build.commands[]` | list | 命令数组（替代单条 build_command 字符串） |
| `build.commands[].id` | string, required | slug；唯一 |
| `build.commands[].argv` | list[string], required, min_items 1 | exec 风格参数向量，**绝不经过 shell**；每项非空字符串 |
| `build.commands[].working_dir` | path | 每命令独立；相对 **project root**；默认 `"."` |
| `build.commands[].timeout_seconds` | integer | 默认 600，minimum 1 |
| `governance.mode` | string | enum **observe/review/enforce**，默认 observe |
| `governance.applicable_profiles` | list[string] | 支持多个 Technology Profile（如 java-spring + vue-typescript）；禁重复 |
| `governance.baseline_path` | path | 独立声明；默认 `.aegis/assessments/architecture/baseline.yaml`；相对 project root |
| `governance.exceptions_path` | path | 独立声明；默认 `.aegis/assessments/architecture/exceptions.yaml`；相对 project root |
| `governance.checker_settings.{arch,baseline,asset,mapper,health}` | map | enabled 默认 true、timeout_seconds 默认 60（为 I-03 接线预留，P1 不消费） |
| `governance.checker_settings.gate.zero_files_policy` | string | enum BLOCKED/SKIPPED，**默认 BLOCKED**（fail-closed，Phase 0 批准决策） |
| `governance.checker_settings.gate.skipped_policy` | string | enum BLOCKED/PASS，**默认 BLOCKED** |

**未知字段策略**：`reject` — 任何未声明字段产生 STRUCTURE/UNKNOWN_FIELD 错误，
绝不静默忽略；扩展路径 = bump `schema_version` + 变更评审。

**密钥策略**：配置中不允许生产密钥。validator 对全树扫描：键名匹配
password/passwd/secret/token/api_key/private_key/credential/access_key（忽略大小写），
值含 PEM 私钥头或 URL 内嵌 `user:password@` → STRUCTURE/SECRET_IN_CONFIG。

**Core/Project 分离**：schema 与两份模板不含任何业务项目专名
（`grep -rniE 'zichan|ruoyi|stock'` 零命中；"contract" 仅以英文通用词
"path contract" 出现，非业务专名）。

## 3. 路径解析规范（P1 §3 逐条落实）

| 配置项 | 解析锚点 | 实现位置 |
|---|---|---|
| `project.root` | **配置文件所在目录**（`path.parent`） | `loader.load_config` Phase 3 |
| `modules[].module_path` | project root | 同上 |
| `source_roots / test_roots / mapper_roots` | 所属 module_path | 同上 |
| `build.commands[].working_dir` | project root（每命令独立） | 同上 |
| `governance.baseline_path / exceptions_path` | project root | 同上 |

- **禁 cwd**：解析全程只用 `os.path.abspath(config_path)` 与 `os.path.normpath(join(anchor, rel))`；
  core 包内无 `os.getcwd()` 调用（AST 静态测试 `test_no_cwd_no_exec_safe_yaml_only` 断言）。
  `test_10` 在加载期间把进程 cwd 切到无关临时目录，解析结果不变。
- **规范化**：全部路径词法规范化（normpath），`a/../../outside` 类折叠后越界同样被拒。
- **包含性（逃逸拒绝）**：module 必须位于 project root 内（MODULE_ESCAPE）；
  source/test/mapper roots 必须位于 module 内（ROOT_ESCAPE）；working_dir 必须位于
  project root 内（WORKING_DIR_ESCAPE）；baseline/exceptions 必须位于 project root 内
  （GOVERNANCE_PATH_ESCAPE）。判定用 `Path.is_relative_to`（纯词法）。
- **绝对路径拒绝**：path 类型字段拒绝绝对路径、`~` 前缀、Windows 盘符（可移植性）。
- **已知边界（记录为限制，非缺陷）**：规范化是词法的，不做 realpath——指向根外的
  符号链接不会被解引用检查。这是确定性/无磁盘依赖的刻意选择；如需 symlink 策略，
  在 I-02（发现）评审时决定。

## 4. Loader 接口

文件：`.aegis/core/loader.py`（222 行）。公开 API（经 `core/__init__.py` 导出）：

```python
from core import load_config, load_config_or_raise

result = load_config("<project>/.aegis/aegis-project.yaml",
                     check_environment=False)   # -> ConfigResult
# result.config: Optional[ProjectConfig]（frozen 模型，全部绝对规范化路径）
# result.issues: Tuple[ConfigIssue, ...]（分类错误，绝不静默）
# result.ok:     仅当 config 已构建且零 issue 才为 True
# result.issues_by_category(Category.PATH) / result.to_dict()（JSON 可序列化）

cfg = load_config_or_raise(path)   # 失败抛 ConfigValidationError(issues)
```

加载四阶段（任何一阶段有 issue 即返回，不构建模型）：

1. **读取 + 安全解析**：文件缺失 → ENVIRONMENT/CONFIG_NOT_FOUND；读失败 →
   CONFIG_READ_ERROR；`yaml.safe_load` **唯一**解析入口（YAML_PARSE_ERROR 归类
   STRUCTURE；`!!python/object/apply` 等任意标签被 safe_load 拒绝且**不执行**，
   有专门测试验证 marker 文件未被创建）。PyYAML 缺失 → ENVIRONMENT/YAML_DEPENDENCY_MISSING。
2. **结构 + 密钥 + 语义**：schema 驱动结构校验 → 密钥扫描 → 默认值填充（深拷贝，
   不改原始数据）→ 跨字段语义校验。
3. **路径解析 + 包含性**：按 §3 锚点解析并拒绝逃逸；全部通过才构建 frozen 模型。
4. **可选环境探测**（`check_environment=True`）：project root / 模块目录 /
   technology profile 存在性（仅 stat 级探测，**绝不执行命令**）。ENVIRONMENT
   issue 时 config 仍返回（供 doctor 类报告），但 `ok` 保持 False——
   **未执行/缺失绝不伪装 PASS**。

**安全不变量**：core 包内无 subprocess/eval/exec/os.system/compile 调用
（AST 测试逐文件断言）；命令只是数据（argv 向量），执行属于未来 gate/CI 层。

## 5. Validator 行为与错误分类

文件：`.aegis/core/validator.py`（308 行）+ `.aegis/core/errors.py`。

| 层 | 函数 | 覆盖 |
|---|---|---|
| 结构 | `validate_structure` | 类型、必填、未知字段(reject)、枚举、pattern、min_items/min_length、integer minimum、path 相对形式 |
| 密钥 | `scan_secrets` | 键名指标词 + PEM/URL 内嵌凭据值 |
| 语义 | `validate_semantics` | module_id/command_id/profile 唯一、allowed_dependencies 引用与自依赖、owned_tables 一表一主（跨模块+模块内）、argv 非空白 |
| 包含 | `ensure_within` | 四类逃逸（loader 解析时调用） |
| 环境 | `check_environment` | root/模块目录/profile 存在性 |

错误三分（`Category`，纯字符串常量，JSON 友好）：

- **STRUCTURE**：YAML 语法、类型、必填、未知字段、枚举/pattern、唯一性、引用、
  自依赖、表所有权、argv、密钥。
- **PATH**：绝对路径、空路径、四类越界。
- **ENVIRONMENT**：配置缺失/不可读、PyYAML 缺失、schema 缺失、root/模块目录缺失、
  profile 缺失。

issue 累积返回（非首错即抛），每条含 category/code/field/message；
`ConfigResult.ok` 语义见 §4——有 issue 即非 ok，未执行的检查绝不报 PASS。

## 6. Models 与模板

- `.aegis/core/models.py`：frozen dataclass `ProjectConfig / Module / Command / Governance`。
  所有 Path 字段为绝对、normpath 规范化路径；frozen 防消费方改写共享状态。
  `ProjectConfig.module(id)` / `.command(id)` 提供查找；`.summary()` 供 JSON 报告。
- `templates/project/aegis-project.yaml.template`（3175 B）：通用双模块示例
  （app-core Java + app-web 前端），全注释，含路径契约与规则说明；无业务专名。
- `templates/project/PROJECT.md.template`（2077 B）：项目治理入口文档模板
  （`{{...}}` 占位符），声明配置真源、模块表、profile、模式、验证与变更纪律；
  明确安装不得覆盖项目已有文档。
- **P1 不创建任何实际 baseline**（测试断言）。

## 7. 依赖决策

环境实测：`/usr/local/bin/python3` = 3.10.5，**PyYAML 6.0.1 已装**、pytest 9.1.1 已装。
现有 7 个脚本 imports 全为标准库。决策：**零新增依赖**——复用 PyYAML（safe_load）；
测试用标准库 unittest（不引入 pytest 依赖，任何 python3+pyyaml 环境可跑）。

## 8. 测试证据

独立测试：`.aegis/tests/test_project_config.py`（38 个用例，全部临时目录夹具）。

```
$ python3 -m unittest discover -s .aegis/tests -t .aegis
Ran 38 tests in 0.154s
OK
```

任务卡 15 项必测场景 → 用例映射（全部通过）：

| # | 场景 | 用例 |
|---|---|---|
| 1 | 单模块 Maven | `test_01_single_module_maven` |
| 2 | 多模块 Maven | `test_02_multi_module_maven` |
| 3 | Java + Vue 混合 | `test_03_java_vue_mixed` |
| 4 | Python 项目 | `test_04_python_project` |
| 5 | 缺少配置 | `test_05_missing_config` |
| 6 | YAML 解析错误 | `test_06_yaml_parse_error` |
| 7 | 重复 module_id | `test_07_duplicate_module_id` |
| 8 | 未知依赖 | `test_08_unknown_dependency` |
| 9 | 自我依赖 | `test_09_self_dependency` |
| 10 | project.root 解析 | `test_10_project_root_resolution_and_cwd_independence`（含敌意 cwd、自定义 root、嵌套配置） |
| 11 | 模块路径越界 | `test_11_module_path_escape`（含 `a/../../outside` 规范化越界） |
| 12 | 重复表所有权 | `test_12_duplicate_owned_tables_across_modules` + `test_duplicate_owned_tables_within_module` |
| 13 | 未知字段 | `test_13_unknown_fields_rejected`（顶层+嵌套） |
| 14 | argv 结构 | `test_14_argv_structure`（空/字符串/非字符串/空白项/含空格参数保持单元素） |
| 15 | 不同 governance mode | `test_15_governance_paths_and_modes`（三模式+非法值+默认/自定义/越界路径） |

扩展 23 例：safe_load 不执行 python 标签（marker 验证）、密钥键/值拒绝、
绝对路径/`~` 拒绝、source_root/working_dir/governance 越界、重复 command_id/profile、
project_id pattern、必填缺失、schema_version 枚举、默认值物化（gate fail-closed
BLOCKED）、technology enabled 默认 false、JSON 可序列化、环境缺失分类
（模块目录/root/profile/PyYAML）、`load_config_or_raise`、AST 静态安全
（禁 cwd/禁执行/safe_load-only）、schema 与 validator 模式一致性。

## 9. Gate 结果

### Gate 1 — 设计授权（Schema 与批准决策一致）

P1 §4 明列约束逐条映射：schema_version ✓（enum[1]）；多模块 ✓（modules min_items 1，
无上限）；多 Profile ✓（applicable_profiles 列表）；allowed_dependencies 更名 ✓；
commands 数组 ✓；argv 数组 ✓；每命令独立 working_dir ✓；governance.mode 三值 ✓；
独立 baseline_path/exceptions_path ✓；未知字段 reject ✓；禁密钥 ✓；加载零执行 ✓。
Phase 0 fail-closed 决策落入 `gate.zero_files_policy/skipped_policy` 默认 BLOCKED
（schema 237-241 行注释引用该批准决策）。模块放置：新增 `.aegis/core/`（内核共享能力）
+ `.aegis/schema/` + `.aegis/tests/` + `templates/project/`，无跨模块边界变更
（ARCH-001/002/003 N/A）；无删除（EQ-06 N/A，仍做了 reverse-dependency 确认：
新包无现有消费方，纯增量）。**PASS**。

### Gate 2 — 实施审查（加载/路径/错误/职责分离）

职责分离：schema=结构真源；validator=结构遍历+语义+密钥+环境；loader=编排+解析+
包含性；models=frozen 数据；errors=分类学。无重复结构约束（单一真源）。
错误三分类且累积报告；ok 语义禁止未执行伪装 PASS（EQ-08）。
函数均 <100 行（EQ-07）；无静默 catch（所有 except 路径产 issue）。
Pyright 诊断已清零（测试 Optional 收窄辅助函数）。**PASS**。

### Gate 3 — 质量授权（执行证据）

| 检查 | 结果 | 证据 |
|---|---|---|
| I-01 配置测试 | **38/38 OK**（0.154s） | `python3 -m unittest discover -s .aegis/tests -t .aegis` |
| 产品自测（v1.0.0 行为回归） | **9/10 PASS，与 main 基线逐项一致**（S6_complexity_growth FAIL 为 Phase 0 已记录的既有缺陷，非本次引入） | `gate-check.py test` |
| AEGIS 门禁 ci | gitleaks PASS / build FAIL / arch FAIL / baseline PASS / asset FAIL / mapper PASS / health PASS / OVERALL FAIL — **与 main 基线（gate-baseline-main.txt）逐项状态完全一致**；FAIL 项均为 v1.0.0 既有问题（仓库无 npm 工程、arch/asset 写死 zichan 路径），P1 未改变任何 Checker 行为 | `gate-p1-i01.txt` vs `gate-baseline-main.txt`（scratch/aegis-phase0/） |
| 安全扫描（EQ-11） | gitleaks PASS（门禁内执行，覆盖新增文件）；core AST 断言无执行类调用；密钥入配置被拒 | 同上 |
| Diff 检查 | `git diff --stat` 空；v1.0.0 关键路径 `git diff HEAD --name-only` 空 | §1 表 |
| 分支/Tag 完整性 | HEAD=main=tag=`668b296f…`（提交前）；提交后 main/tag 复核不变 | §10 |

**v1.0.0 Checker 无行为变化：验证通过**（自测与门禁双基线逐项一致 + 零 tracked diff）。
门禁 OVERALL FAIL 为既有状态，按证据政策如实记录，不伪装 PASS。**PASS（含既有 FAIL 如实披露）**。

## 10. Git Commit

- 提交信息：`feat(aegis): add project configuration foundation`
- 分支：`feature/aegis-v1.1-project-aware-governance`（parent = `668b296f…` = aegis-v1.0.0）
- 暂存方式：逐文件显式 `git add`（11 个文件），未用 `git add .`
- 新增文件清单：
  1. `.aegis/schema/aegis-project.schema.yaml`
  2. `.aegis/core/__init__.py`
  3. `.aegis/core/errors.py`
  4. `.aegis/core/models.py`
  5. `.aegis/core/validator.py`
  6. `.aegis/core/loader.py`
  7. `.aegis/tests/__init__.py`
  8. `.aegis/tests/test_project_config.py`
  9. `templates/project/aegis-project.yaml.template`
  10. `templates/project/PROJECT.md.template`
  11. `docs/aegis-v1.1-p1-config-foundation.md`（本文件）
- Commit SHA：本文件与代码同批入库，无法自引最终 SHA；**最终 SHA 以
  `git log -1 --format=%H` 为准**，并在交付对话中同步给出。
- Hook 结果：**N/A（未安装）**——本克隆 `.git/hooks/` 仅 sample，无活动 Hook；
  按证据政策不写 PASS。门禁证据由 §9 手动执行提供。
- 未合并 main、未推送远端、未创建 Tag。Phase 0 两份文档
  （assessment/roadmap）保持未跟踪，留待单独验收提交，不混入本次。

## 11. 未解决问题（如实记录）

1. **既有门禁 FAIL**（build/arch/asset）与 **S6 自测 FAIL**：v1.0.0 固有
   （写死业务路径/无 npm 工程），属 I-03/I-04 范围，P1 不修。
2. **checker_settings 尚未被消费**：P1 只声明与物化默认值；六个 Checker 仍不读
   配置（接线属 I-03+，本次严禁改动）。
3. **符号链接词法边界**：见 §3 已知边界，I-02 评审决定。
4. **project_id 跨项目唯一性**：单配置内由 slug+唯一键保证；跨项目注册表唯一性
   属 I-02 发现层。
5. **Phase 0 文档未提交**：等待用户单独验收。
6. 用户 P1 卡称「37 条治理规则」，registry 实测 35 条（EQ16/UER16/ARCH3）；
   无论数字，P1 未改任何规则。差异来源待用户确认（不阻塞）。

## 12. Development Trace（LOW 紧凑版）

```yaml
task_id: AEGIS-V11-P1-I01
agent: hermes/qwen4-max
risk_tier: LOW
applied_rules: [EQ-02, EQ-04, EQ-05, EQ-07, EQ-08, EQ-09, EQ-11, EQ-14]
na_rules: {EQ-06: 无删除, ARCH-001/002/003: 无模块边界变更}
design_decisions:
  - schema YAML 单一结构真源，validator 泛化遍历（防双源漂移）
  - 未知字段 reject；扩展走 schema_version bump
  - 错误三分 STRUCTURE/PATH/ENVIRONMENT；ok 语义禁伪装 PASS
  - 路径锚定配置文件目录，词法规范化+包含性，零 cwd
  - argv+独立 working_dir；safe_load-only；零新增依赖（复用 PyYAML）
changed_files: 11 个纯新增（见 §10）
verification_evidence:
  - unittest 38/38 OK
  - gate-check.py test 9/10（与基线一致）
  - gate-check.py ci 逐项状态与 main 基线一致
  - tracked diff 空；main/tag 未动；gitleaks PASS
exceptions: 既有 build/arch/asset FAIL 与 S6 FAIL 如实披露（非本次引入）
final_status: IMPLEMENTED_AWAITING_ACCEPTANCE
```
