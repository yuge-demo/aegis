# AEGIS v1.1 — P2-D Task Context & Gate 1 报告
## Project-aware Asset Checker

- task_id: AEGIS-V11-P2D
- agent: Hermes (default profile)
- risk_tier: MEDIUM（任务卡指定）
- base_commit: 2f09da0（HEAD，远端一致，工作区干净，main=668b296 / tag aegis-v1.0.0=220e326 未动）
- branch: feature/aegis-v1.1-project-aware-governance
- 前置: P2-C.1 e713df6 已验收；P2-B.2 4ab067a
- 状态: **Gate 1 完成；发现 Schema 表达缺口，按任务卡 §3/§5/§13 暂停编码，提交最小扩展方案待批。**

## 1. 适用规则（registry 选择，MEDIUM）

| 规则 | 级别 | 适用理由 |
|---|---|---|
| EQ-04 抽象命名真实能力 | MUST | Asset Scanner / Test Reference Scanner 须命名真实能力，禁投机抽象 |
| EQ-05 业务规则单一来源 | MUST | 复用 core.loader，禁第二套配置解析器 |
| EQ-06 删除治理 | MUST | 修复 check_deletion_impact 死代码；删除/移动文件前反向依赖 grep |
| EQ-08 错误分级 | MUST | 缺目录/缺配置/零扫描分级 Tier1/2/3，禁静默 catch |
| EQ-09 测试证据 | MUST | 20 场景临时项目 fixture，区分 suite green / ad-hoc |
| EQ-10 持久化 schema | MUST | Schema 扩展属持久化契约变更，需评审批准 |
| EQ-11 安全 | MUST | 不读凭据；fixture 不依赖真实库 |
| EQ-15/16 债务登记 | MUST | 未解决问题入 technical-debt |
| ARCH-002/003 | MUST | 不新增跨模块耦合；asset 仅依赖 core（与 arch/health 同向） |

N/A：EQ-07（asset-check.py 现 370 行，重写后预计 < 800，函数 < 100，未触阈值）。

## 2. Gate 1 现状调查（实证）

### 2.1 asset-check.py（370 行，v0.2 P3-A）
- L18 `ROOT=os.getcwd()`；L19-21 硬编码 `RuoYi-Vue/ruoyi-system/src/test`、`RuoYi-Vue/sql`、`.../mapper`。
- `scan_test_file` 仅 `.java`；字面量正则 sql/json/csv/yaml + `sqlDir()` 通配 + `readModuleFile()`。
- `build_reverse_index`：`sql/` 引用按 **basename** 解析（L96，同名混淆）；`RuoYi-Vue/sql/` 前缀剥离。
- `build_ddl_ownership`/`check_seed_uniqueness`/`check_ddl_idempotency`：`os.listdir(SQL_ROOT)` **无守卫** → 缺目录 FileNotFoundError 崩溃 exit 1。
- `check_deletion_impact`：basename 兜底猜测（L137-140）；**从未接线**（gate CHANGED_FILES 恒 None，F-13 死代码）。
- MySQL 方言假设：`INSERT IGNORE`/`ON DUPLICATE KEY`/`CREATE PROCEDURE`/`DELIMITER`/`SIGNAL`（SP guard）。
- `test_matrix()` Test 7（L310-323）**每次自造** `sql/nonexistent_new_feature.sql`+`test/FakeTest.java` → 打印 `Status: MISSING` → gate asset 永久 REVIEW（F-06）。
- 无 argparse / 无配置 / 无 `--json` / 无退出码（恒 0，崩溃才 1）；工件 `p3a-scan.json`（version 0.3.0-draft）。

### 2.2 冻结消费契约（必须保留）
- **gate-check.py L144-146**：`check_name=="asset"` 且 output 含 `"NEW missing"` 或 `"MISSING"` → REVIEW。exit≠0→FAIL；status BLOCKED/UNKNOWN/SKIPPED 透传。**不修改 gate。**
- **baseline-check.py L69-81**：读 `p3a-scan.json`，消费 `reverse_index / wildcard_consumers / missing_fixtures / seed_uniqueness_issues / ddl_idempotency_issues`；`normalize_asset_findings` 遍历 `reverse_index`。**不修改 baseline → 新工件须保留这五键。**

### 2.3 项目化范式（arch P2-A / health P2-C 已确立，可复用）
- `sys.path.insert(0, AEGIS_DIR)` → `from core.loader import ConfigResult, load_config`；`from core.models import Module, ProjectConfig`。
- argparse `--config`（默认 `.aegis/aegis-project.yaml`）；`load_config(path)`→ConfigResult；config None→BLOCKED+reasons。
- `execution_status`：PASS / COMPLETED_WITH_FINDINGS / BLOCKED / UNKNOWN；零文件 fail-closed BLOCKED（Phase 0 决议#2）。
- 工件落 `.aegis/assessments/architecture/`；stdout 关键标记前 5000 字符。

### 2.4 配置模型真实字段（core/models.py + schema）
- `Module`：module_id / module_path / kind / source_roots / test_roots / mapper_roots / package_prefix / **owned_tables** / allowed_dependencies / public_services。
- `technology`：java / frontend / python / mybatis（各自固定子字段）。
- `governance.checker_settings.asset`：仅 enabled / timeout_seconds。
- **无 asset_roots；无 database/dialect；无 shared asset roots。**
- schema `unknown_fields_policy: reject`；明文「扩展需 schema_version: 2 评审」；`schema_version` enum:[1]。

### 2.5 现有 asset 测试
- 无独立 `test_asset_check.py`；「当前资产扫描测试」= asset-check.py 内嵌 test_matrix 7 场景（含自造 MISSING）。

## 3. Schema 适配结论（核心决策点）

**缺口实证**： faithful 的项目感知资产检查需要 (a) 定位 SQL/DDL/Fixture 的资产根（真实项目如 RuoYi 的 `sql/` 在模块 source/test/mapper roots 之外，属项目级共享）；(b) 数据库方言以驱动方言专属检查。现有 Schema **无任何字段**可表达二者，新增即被 reject。

两条可行路线：

### 路线 A（推荐）：最小加性 Schema 扩展（需批准）
- `schema_version` 1→2，enum:[1,2]；loader 兼容 v1。
- `modules[].asset_roots`: list[path]，可选，default []，相对 module_path（模块级 SQL/fixture）。
- `project.shared_asset_roots`: list[path]，可选，default []，相对 project root（项目级共享 DDL/Fixture）。
- `governance.checker_settings.asset.dialect`: enum [mysql, postgresql, sqlite, generic]，可选，default generic；generic/缺省 → 方言专属检查 SKIPPED/UNKNOWN，通用检查照跑。
- 全部可选、向后兼容；v1 配置零改动。
- **影响面**：schema yaml + core/validator.py（结构走新字段 + asset_roots 路径containment语义）+ core/loader.py（materialize 三字段）+ core/models.py（Module.asset_roots、ProjectConfig.shared_asset_roots；checker_settings 已自由）。test_project_config 增补。
- 注意：任务卡 §11 默认禁改 Loader/Validator/Models/Schema —— 本路线**正是需要对这些解禁批准**的原因。

### 路线 B（零扩展兜底，无需批准）
- 资产发现 = 遍历**配置给出的 project_root**（排除 .git/.aegis/node_modules/target/dist 等）+ 各模块 source/test/mapper roots，收集 .sql/.ddl/.json/.csv/.yaml/.yml；引用统一解析为 project-root 相对路径（禁 basename）。
- 测试发现 = 各模块 test_roots（多语言）。
- 方言：无配置字段 → 通用检查照跑；MySQL 专属（SP guard / INSERT IGNORE）**恒 SKIPPED/UNKNOWN**，reason="dialect not configured"（完全符合 §5）。
- owned_tables 关联 DDL 表（现有字段）；共享 DDL/Fixture 以「被多模块引用/不在单一模块 owned 范围」识别。
- **不改 Schema/Loader/Validator/Models**，完全符合 §11。局限：不能显式声明共享 sql/ 目录与方言，依赖遍历+排除清单。

## 4. 决策记录
- 已就路线 A/B 征询用户；clarify 超时未答。
- 任务卡暂停闸仅约束「扩 Schema」。路线 B 零扩展、不改 Schema/Loader/Validator/Models，完全符合 §11，无需批准。
- **决定：按路线 B 自主实施**（MEDIUM、可逆、要求明确，符合 risk-adaptive 自主执行）。不修改 Schema。
- 路线 A 最小扩展方案存档于 §3，待用户后续批准方可作为独立增强实施（届时解禁 core 改动）。
- 路线 B 下 dialect 无配置字段 → 方言专属检查恒 SKIPPED/UNKNOWN（§5 明确允许），通用检查照跑，不伪装完整 PASS。
- **碰撞附记（2026-11-25）**：本会话写入的 asset-check.py 已被并行会话覆盖为其完整 P2-D 实现（md5 b35293…，633 行）。遵循 §1「不覆盖其他会话文件」，本会话不再改该文件，以其为被验证对象；贡献 = test_asset_check.py（32 例）+ 本报告。全量 canonical 335/335 OK、ad-hoc gate 联动 7/7。唯一真实缺口：build_deletion_impacts 的 consumers 仅取 reverse_index，资产被删后引用转 missing → consumers 明细丢失（gate 安全兜底仍在）。未提交，待用户协调两会话。详见 docs/aegis-v1.1-p2d-asset-checker-report.md §0/§12/§13。

---

## 5. P2-D.1 Task Context（Asset Integrity & Deletion Impact，Risk MEDIUM）

- 授权：用户已批准最小修复方案；交接确认（2026-11-26）：asset-check.py 为并行会话**未提交**工作区版（md5 b35293…），无并行提交可覆盖；本会话接管并在其基线上叠加修复，统一提交 `fix(aegis): harden asset integrity and deletion analysis`。
- 目标：F-40 路径边界 / F-41 逐条 INSERT 幂等 / F-42 逐条 CREATE TABLE 幂等 / F-43 删除影响消费者恢复。
- 适用规则：EQ-08（错误路径分级：越界/UNKNOWN 不得假 PASS）、EQ-09（测试证据）、EQ-05（不重复业务规则）、EQ-11（安全：路径越界）。冻结 Gate/baseline 契约不变；不改 gate-check/schema/loader/validator/models/其余五 checker/hook/CI/37 规则。
- 验证判据：保留原 32 测试 + 新增 ≥10；Asset/Health72/Mapper103/Arch48/Config80/Gate test/Gate CI 全绿 + 独立 ad-hoc；越界/不安全 INSERT/不安全 DDL/UNKNOWN → 非 PASS（冻结 classify_gate 真实子进程验证）。
- 修改边界：asset-check.py、test_asset_check.py、三份 docs。不删原 32 测试。

## 5. 验证计划（批准后）
- 20 场景临时项目 fixture（A Java+MyBatis / B JS·TS / C Python / D 多模块混合），不依赖真实库。
- 冻结 classify_gate 子进程联动：正常→PASS / 真实缺失→REVIEW / 缺配置·缺路径→非PASS / 空扫描→非PASS / 自测不造 MISSING / stdout 截断不丢标记 / 工件独立可读。
- canonical：`python3 -m unittest discover -s .aegis/tests -t .aegis`（suite green）；另跑 OS 临时目录 ad-hoc（非 suite green）。
- 独立提交 `feat(aegis): make asset checker project-aware`；不 amend / 不动 main / 不合并 / 不推送 / 不 Tag。

---

## 6. P2-D.1 完成记录（Development Trace，2026-11-26）

- task_id: AEGIS-V11-P2D1 ｜ agent: Hermes (default) ｜ risk_tier: MEDIUM
- 交接：asset-check.py 为并行会话未提交工作区版（无并行提交可覆盖）；用户批准 + P2-D.1 卡 = 明确交接；叠加修复非覆盖。漂移三次按「停手→md5/mtime 取证→重读→精确 patch」处置。
- applied_rules: EQ-08（越界/UNKNOWN 非假 PASS）、EQ-09（51 测试 + ad-hoc）、EQ-05（复用 core.loader、_sql_statements 单一分割源）、EQ-11（路径越界防护）。
- design_decisions: F-40 真实路径 `_within_root` + OUT_OF_BOUNDS 新状态；F-41/42 状态机 `_sql_statements` 逐条 + 行号 + UNKNOWN fail-closed；F-43 三源删除 + missing_fixtures 消费者恢复 + 历史表 + consumer_count + missing 去重。
- changed_files: `.aegis/scripts/asset-check.py`（847 行 md5 ac3deba7…）、`.aegis/tests/test_asset_check.py`（823 行 51 例）、`docs/aegis-v1.1-p2d1-asset-integrity-report.md`（新增）、本报告 §14 增补、task-context §6。
- verification_evidence: Asset 51/51；canonical 354/354；Health 72 / Mapper 103 / Arch 48 / Config 80；ad-hoc 8/8（独立、已删）；gate test 9/10 + CI BLOCKED 经 HEAD worktree 对照证明既有非回归。
- exceptions: Schema 路线 A 待批（路线 B 方言恒 SKIPPED/UNKNOWN）；本仓库无配置 CI asset BLOCKED 为结构性既有状态。
- final_status: **实现 + 验证完成，独立提交 `fix(aegis): harden asset integrity and deletion analysis`（parent 2f09da0），停止等待独立验收，不进入 P2-E。**
