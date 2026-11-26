# AEGIS v1.1 — P2-D 交付报告：Project-aware Asset Checker

- 任务：P2-D（Risk MEDIUM）
- 分支：`feature/aegis-v1.1-project-aware-governance`
- 基线 HEAD：`2f09da0`（P2-C.1 `e713df6` 为其 parent，未动；main `668b296`、tag `aegis-v1.0.0` 未动）
- 报告日期：2026-11-25
- 配套：`docs/aegis-v1.1-p2d-task-context.md`（Gate 1 调查 + 路线 A/B 决策）、`.aegis/tests/test_asset_check.py`（32 例专项测试）

---

## 0. 重要披露：并行会话碰撞（影响交付形态）

本会话开始 P2-D 时按任务卡重写了一版 `asset-check.py`。实施过程中发现该文件已被**另一并行会话**覆盖为它自己的完整 P2-D 实现：

| 项 | 本会话写入版 | 磁盘现状（并行会话版，被验证对象） |
|---|---|---|
| 字节 / 行数 | 29151 B | 28919 B / 633 行 |
| md5 | — | `b35293b082f164a3dfdb5b73bb80bb71` |
| mtime | 早于 15:27 | Nov 25 15:27 |
| 引用提取 | `extract_references(tests, assets, root)` | `extract_references(text)` + `build_references(...)` |
| 删除影响 | `scan_project` 内联 | 独立 `build_deletion_impacts(...)` |
| 路径解析 | `resolve_reference(...)` | `_resolve_literal / _resolve_wildcard` |

两版设计取向一致（路线 B 零 Schema 扩展、冻结 Gate/baseline 契约、方言 SKIPPED、生产纯净）。磁盘版 docstring 第 28 行亦引用 `test_asset_check.py`，与本会话交付结构收敛。

**处置（遵循任务 §1「不覆盖其他会话文件」+ 记忆「并行会话改同仓库」教训）：**
- 本会话**未再修改、未覆盖** `asset-check.py`；以磁盘并行会话版为被验证实现。
- 本会话贡献 = 专项测试套件 `test_asset_check.py` + Task Context + 本报告。
- 两次询问用户如何协调均超时；按 AGENTS.md「MEDIUM 可逆本地工作自主、覆盖他会话文件须暂停」采取最保守合规路径。
- **未提交**（见 §12）：对方实现尚未提交，单独提交本会话测试会形成「测试依赖未提交实现」的断裂提交；提交对方文件又等于接管其 git 工作。两者均需用户协调后再定。

---

## 1. 现状调查（Gate 1）

旧 v0.2 P3-A `asset-check.py`（370 行）实证缺陷：
- `ROOT = os.getcwd()`；写死 `RuoYi-Vue/ruoyi-system/src/test`、`RuoYi-Vue/sql`、`.../resources/mapper`。
- 仅扫 `.java`；引用解析 `os.path.join(SQL_ROOT, os.path.basename(ref))` → basename 混淆。
- MySQL 方言布尔（SP guard / INSERT IGNORE / ON DUPLICATE / REPLACE / SIGNAL）硬套所有 SQL。
- 无守卫 `os.listdir(SQL_ROOT)` → 目录缺失即 `FileNotFoundError` exit 1（Phase 0 T5）。
- `check_deletion_impact` 死代码；入口即 `test_matrix()`，Test 7 注入 `sql/nonexistent_new_feature.sql` → 正常扫描也输出 MISSING（生产污染）。

冻结消费契约（只读核实，未改）：
- `gate-check.run_asset_check()` = `run_checker("asset-check.py", timeout=30)`：**无参、无 --json、cwd=项目根**。`run_checker` 退出码 0→PASS、≠0→FAIL；`classify_gate("asset")` 文本匹配 `stdout[:5000]` 的 `"NEW missing"`/`"MISSING"`→REVIEW，否则 PASS。
- `baseline-check.build_baseline_snapshot()` 读 `p3a-scan.json`，消费 `reverse_index / wildcard_consumers / missing_fixtures / seed_uniqueness_issues / ddl_idempotency_issues` 五键。

## 2. Schema 适配结论

现有 `.aegis/schema/aegis-project.schema.yaml`：`schema_version enum [1]`、`unknown_fields_policy: reject`；module 仅 `source_roots/test_roots/mapper_roots`，无 `asset_roots`、无共享资产根、无 dialect 字段。

**采用路线 B（零 Schema 扩展）**：遍历配置给出的 `project_root` + 各模块 roots 发现资产（排除清单见 §3），方言专属检查恒 SKIPPED/UNKNOWN，通用检查照跑。完全符合 §11「未批准不得改 Schema」，未触碰 schema/validator/loader/models。
路线 A 最小扩展方案（`modules[].asset_roots` + `project.shared_asset_roots` + `checker_settings.asset.dialect`，schema_version 1→2，全可选向后兼容）已存档于 Task Context §3，待批准方可作为独立增强。

## 3. 资产发现范围（磁盘版实证）

- `discover_assets(project_root)`：`os.walk` 配置项目根，`ASSET_EXTS = {.sql,.ddl,.json,.csv,.yaml,.yml}`，按 realpath 去重，路径统一项目根相对（`_rel`）。
- `EXCLUDE_DIRS`：`.git/.aegis/node_modules/target/dist/build/out/.venv/venv/env/__pycache__/.idea/.gradle/.mvn/coverage/.next/.nuxt/.pytest_cache/.mypy_cache/.tox/bower_components`。
- 共享 DDL/Fixture：项目根全遍历自然覆盖共享目录；表所有权经 `owned_tables` 关联（§5）。
- 测试发现 `discover_tests`：优先各模块 `test_roots`；无 test_roots / 目录缺失 → `missing_roots`（覆盖缺口，非静默）；realpath 去重（多模块/嵌套 root 重叠只计一次）。

## 4. 多语言引用提取

- `TEST_LANG`：Java `.java`；JS `.js/.jsx/.mjs/.cjs`；TS `.ts/.tsx/.mts/.cts`；Python `.py`。
- 非代码资源（`RESOURCE_EXTS`：xml/properties/txt/md/html/css/图片/字体/lock 等）置于 test_roots 下**不**误报为未支持语言。
- 其它扩展 → `unsupported_details` 能力缺口（绝不静默忽略）。
- 提取：`READ_CALL_RE`（readModuleFile/getResourceAsStream/newDirectoryStream/Files.list/readFileSync/readFile/createReadStream/open/Path/read_csv/read_sql/glob/loadFixture/fixture）+ `QUOTED_RE` 引号字面量（结尾资产扩展名或资产 glob）。
- 解析 `_resolve_literal`：项目内绝对 → 精确项目相对 → base/ref 存在性（项目根、测试目录）→ 目录边界后缀匹配；同名多匹配按测试模块路径上下文消歧，仍多义 → **AMBIGUOUS（不猜测）**。`_path_match`/`_resolve_wildcard` 仅全路径或目录边界后缀，**禁裸 basename**。
- 通配符 → `wildcard_consumers`（pattern + matches），展开命中入 reverse_index；零命中 → MISSING。

## 5. DDL / Seed 分析边界

- 表识别：`CREATE_TABLE_RE / CREATE_VIEW_RE / ALTER_TABLE_RE`，`_norm_table` 去引号/取末段/小写。
- 所有权 `build_ddl_ownership`：`owned_tables` → owners；无 owner → `unknown_owner=True`（记入 reasons + summary， informational）。
- Seed 通用幂等：有 `INSERT INTO` 且无 `SEED_GUARD_RE`（INSERT IGNORE / ON DUPLICATE KEY / REPLACE INTO / ON CONFLICT / INSERT OR IGNORE / INSERT OR REPLACE / MERGE INTO）→ `NO_IDEMPOTENCY_GENERIC`。跨方言通用识别（PostgreSQL ON CONFLICT、SQLite INSERT OR IGNORE 均认）。
- DDL 通用幂等：`CREATE TABLE` 无 `IF NOT EXISTS` → `NO_IF_NOT_EXISTS_GENERIC`。
- **方言边界**：无 dialect 配置 → 所有方言专属判定 `dialect_check: SKIPPED`；MySQL SP guard（CREATE PROCEDURE/DELIMITER/SIGNAL）记 `MYSQL_SP_GUARD_PRESENT` 且 SKIPPED，**不伪装 PASS、也不伪造违规**。`dialect_check_status` 全局 SKIPPED + reason。

## 6. 删除影响分析

- `git_deletions(project_root)`：`git diff --cached --name-only --diff-filter=D`（staged）+ `git show --pretty=format: --name-only --diff-filter=D HEAD`（当前提交），项目根相对；无 git → UNKNOWN + reason。
- `build_deletion_impacts`：按全路径 `_path_match` 关联 reverse_index 消费者与受影响表；`is_asset` 标记。
- **已知缺口（未解决，见 §13）**：consumers 仅取自 `reverse_index`。资产被删后，对其引用转入 `missing_fixtures`（不再 resolve）→ `deletion_impacts[].consumers` 为空，丢失「删此文件断哪些测试」明细。Gate 安全兜底仍在（broken ref → missing → `NEW missing` 标记 → REVIEW）。

## 7. 生产纯净

- 默认子命令 `scan` 为生产扫描；自测移到独立 `test` 模式（纯临时项目）。
- 生产扫描不注入合成引用、不篡改索引、不伪造 MISSING；`sql/nonexistent_new_feature.sql` 污染已移除（ad-hoc 验证 self-test 输出不含该串）。

## 8. 输出协议

- 新工件 `.aegis/assessments/architecture/phase3-asset-gate.json`，含 §8 全部键：checker/version/execution_status/summary/scanned_modules/test_files_scanned/assets_scanned/references_found/missing_fixtures/deletion_impacts/ddl_ownership/seed_issues/ddl_issues/unsupported_details/reasons（另含 dialect_check_status/ambiguous_references/reverse_index/wildcard_consumers/missing_test_roots/references）。
- 旧工件 `p3a-scan.json` 保留 baseline 五键，独立可读。
- 关键标记（`NEW missing`/`MISSING`/`MISSING test_root`/`MISSING test-language coverage`）置于 stdout 前 5000 字符；markers 上限 40 行 + 「N more」，完整 Findings 入工件。
- 退出码：PASS/FINDINGS→0；BLOCKED/零扫描→非 0（冻结 gate 得 FAIL，非 PASS）；SKIPPED→0。

## 9. 测试矩阵（`.aegis/tests/test_asset_check.py`，32 例）

Fixture：A Java+MyBatis / B JS·TS / C Python / D 多模块混合。全部临时项目，不依赖 zichan 数据库。

| §9 场景 | 测试 | 结果 |
|---|---|---|
| 1 引用存在 SQL | test_01_reference_existing_sql_pass | PASS |
| 2 引用不存在 SQL | test_02_reference_missing_sql_review | PASS |
| 3 多测试同资源 | test_03_multiple_tests_same_resource | PASS |
| 4 同名不同目录 | test_04_same_name_different_dirs | PASS |
| 5 通配符 | test_05_wildcard_reference / test_tsx_wildcard_csv | PASS |
| 6 DDL 表识别 | test_06_ddl_table_identification | PASS |
| 7 owned_tables 对应 | test_07_owned_tables_correspondence | PASS |
| 8 未知表所有者 | test_08_unknown_table_owner | PASS |
| 9 Seed 幂等 | test_09_seed_idempotency | PASS |
| 10 DDL 幂等 | test_10_ddl_idempotency | PASS |
| 11 不同方言 | test_11_dialect_specific_skipped_generic_runs / test_py_read_csv_guard_sqlite | PASS |
| 12 缺失 test_root | test_12_missing_test_root_non_pass | PASS |
| 13 零扫描 | test_13_zero_scan_blocked | PASS |
| 14 资源目录缺失 | test_14_resource_dir_missing_no_crash | PASS |
| 15 删除影响 | test_15_deletion_impact_real_git | PASS（consumers 明细缺口入 §13） |
| 16 未支持语言 | test_16_unsupported_test_language_gap | PASS |
| 17 不同 cwd | test_17_different_cwd_execution | PASS |
| 18 无自造 MISSING | test_18_production_no_self_fabricated_missing | PASS |
| 19 多模块去重 | test_19_multi_module_path_dedup | PASS |
| 20 工件完整性 | test_20_artifact_completeness_and_baseline_keys | PASS |

另：JS/TS/Python 引用、混合多模块、gate 无参调用、config 缺失、stdout 截断、self-test 纯净、disabled SKIPPED 等共 32 例。

## 10. Gate 联动（不修改 gate-check.py）

- **Suite green**：全量 canonical `python3 -m unittest discover -s .aegis/tests -t .aegis` → **335/335 OK**（303 原有 + 32 asset）。测试以真实子进程输出喂冻结 `classify_gate("asset", ...)`。
- **Ad-hoc（独立于 suite，临时目录跑完已删）**：7/7 ALL_PASS —
  normal→PASS / missing→REVIEW / config-missing→非PASS / zero-scan→非PASS / selftest-no-fake-MISSING / truncation-keeps-markers（60 缺失，标记仍在 stdout[:5000]，工件含全 60）/ artifact-independent+baseline-keys。

## 11. 修改范围

本会话实际改动（均未跟踪/未提交）：
- 新增 `.aegis/tests/test_asset_check.py`
- 新增 `docs/aegis-v1.1-p2d-task-context.md`
- 新增 `docs/aegis-v1.1-p2d-asset-checker-report.md`（本文件）

`asset-check.py` 由并行会话拥有，本会话**未改**。Gate/Schema/Loader/Validator/Models/Arch/Mapper/Health/Baseline/Hook/CI/37 条规则均未触碰。

## 12. Git Commit

**本会话未创建提交。** 原因：`asset-check.py`（实现）是并行会话的未提交工作区改动；本会话测试依赖该实现。
- 若仅提交本会话测试+文档 → HEAD 处 `asset-check.py` 仍为旧 v0.2，测试将红（断裂提交）。
- 若一并提交对方 `asset-check.py` → 等于接管/固化对方未完成工作，违反 §1 与「不覆盖其他会话文件」。

故暂停提交，待用户协调两个会话后，按 §12 以 `feat(aegis): make asset checker project-aware` 显式暂存本任务文件统一提交（不 amend / 不改 main / 不合并 / 不推送 / 不建 Tag）。

当前工作区：`M .aegis/scripts/asset-check.py`（对方）、`?? .aegis/tests/test_asset_check.py`、`?? docs/aegis-v1.1-p2d-task-context.md`、`?? docs/aegis-v1.1-p2d-asset-checker-report.md`（本会话）。

## 13. 未解决问题

1. **删除影响 consumers 明细缺口**（任务 §6）：~~`build_deletion_impacts` 仅从 `reverse_index` 取消费者；资产被删后引用转入 missing，consumers 丢失。~~ **已在 P2-D.1 修复**（见 §14 与 `docs/aegis-v1.1-p2d1-asset-integrity-report.md`）：consumers 并入 `missing_fixtures`，三源 Git 删除记录 + 历史资产恢复，consumer_count 实证非空。Gate 安全兜底不受影响。
2. **并行会话协调**：P2-D 实现归属与提交时序需用户拍板（保留对方版+最小修复 / 完全保留 / 覆盖 / 暂停）。
3. **Schema 路线 A**（asset_roots / shared_asset_roots / dialect）存档待批；当前路线 B 下方言专属检查恒 SKIPPED，非完整方言裁决。
4. **unknown_owner / ambiguous 的状态语义**：磁盘版将其计入 `has_findings`（execution_status=FINDINGS），但无 MISSING 标记故 gate 仍 PASS。是否应升级为 gate 阻断信号，留待 P2-F 结构化消费时统一裁定。

## 验证证据汇总

- canonical suite：**335/335 OK**（exit 0）。
- ad-hoc gate 联动：**7/7 ALL_PASS**（exit 0，探针已删）。
- `asset-check.py` md5 复跑稳定：`b35293b082f164a3dfdb5b73bb80bb71`。
- 本仓库无 `.aegis/aegis-project.yaml` → 自扫 fail-closed BLOCKED exit 2（实证）。

---

## 14. P2-D.1 增补（Asset Integrity & Deletion Impact，2026-11-26）

P2-D 的并行会话碰撞已按用户批准 + P2-D.1 任务卡完成交接：本会话在并行基线上**叠加**四项修复（F-40 路径边界 / F-41 逐条 INSERT 幂等 / F-42 逐条 CREATE TABLE 幂等 / F-43 删除影响消费者恢复），统一提交 `fix(aegis): harden asset integrity and deletion analysis`。

- **§13.1 consumers 缺口已修复**：`build_deletion_impacts` 六参，consumers 同时取自 reverse_index + missing_fixtures，三源 Git 删除（staged/unstaged/committed）不混淆，历史资产经 `git show HEAD:` 恢复，新增 consumer_count。
- **实现**：asset-check.py VERSION `1.1.0-p2d1`，847 行，md5 `ac3deba754fafd79967e4914b6a8ed5a`。
- **测试**：原 32 + 新增 19 = **51/51 OK**；canonical **354/354 OK**；Health 72 / Mapper 103 / Arch 48 / Config 80 全绿。
- **Gate**：独立 ad-hoc **8/8 PASS**（真实子进程 + 冻结 classify_gate）；gate test 9/10、gate CI OVERALL BLOCKED 经 HEAD pristine worktree 前后对照证明为**仓库既有状态，非本任务回归**。
- **边界**：未改 gate/schema/loader/validator/models/其余五 checker/hook/CI/37 规则；原 32 测试零删除。
- 完整证据见 `docs/aegis-v1.1-p2d1-asset-integrity-report.md`。
