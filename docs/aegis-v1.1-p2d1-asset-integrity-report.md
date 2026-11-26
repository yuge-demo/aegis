# AEGIS v1.1 — P2-D.1 交付报告：Asset Integrity & Deletion Impact

- 任务：P2-D.1（Risk MEDIUM，用户已批准最小修复方案）
- 目标：修复 F-40 / F-41 / F-42 / F-43
- 分支：`feature/aegis-v1.1-project-aware-governance`
- 基线 HEAD（提交前）：`2f09da0`；main `668b296`、tag `aegis-v1.0.0`=`220e326` 全程未动
- 报告日期：2026-11-26
- 配套：`docs/aegis-v1.1-p2d-task-context.md`（§5 P2-D.1 Task Context + §6 完成记录）、`docs/aegis-v1.1-p2d-asset-checker-report.md`（§14 增补）、`.aegis/tests/test_asset_check.py`（51 例）
- 实现文件：`.aegis/scripts/asset-check.py`，VERSION `1.1.0-p2d1`，847 行，md5 `ac3deba754fafd79967e4914b6a8ed5a`

---

## 1. 并行会话交接（任务 §1）

**交接成立，依据实证：**

| 检查项 | 结果 |
|---|---|
| `git status` | `M .aegis/scripts/asset-check.py`（并行会话工作区改动）+ 3 个未跟踪文件（测试 + 两份 P2-D 文档） |
| HEAD | `2f09da08b3dbc6b9983e5f1af6bed157e6ea34a5`（P2-C.1 `e713df6` 的文档提交） |
| `git log` | 无任何并行会话提交——对方实现仅存在于**未提交工作区** |
| asset-check.py md5（接管前基线） | `b35293b082f164a3dfdb5b73bb80bb71`（633 行）→ 漂移 `4da31b8c…`(737) → `7327970b…`(824) |
| test_asset_check.py | 32 例（接管时已存在，全绿） |
| 两份 P2-D 文档 | 未跟踪，本会话先前交付 |

**结论：** 「不覆盖并行会话提交」天然满足（对方无提交）。用户批准最小修复方案 + 下发 P2-D.1 任务卡 = 明确交接。本会话在并行基线上**叠加**四项修复，而非重写或覆盖；最终统一提交。

**漂移处置准则（本轮三次失配均按此处理）：** patch 失配 → 停手 → md5/mtime/行数/签名稳定性取证（sleep 后 md5 恒定）→ 完整重读现状 → 按真实文本精确 patch。绝不盲目 `write_file` 覆盖。接管后 md5 `ac3deba7…` 复跑稳定。

## 2. 四项修复证据

### F-40 路径边界（`_resolve_literal` / `_resolve_wildcard` / `_within_root`）
- 新增 `_within_root(path, root)`：`Path(path).resolve().relative_to(root.resolve())`，捕获 `(ValueError, OSError, RuntimeError)` → False。**以规范化真实路径判定**，覆盖符号链接/嵌套链接。
- `_resolve_literal`：绝对路径分支 `Path(ref).exists()` + `_within_root` → RESOLVED / **OUT_OF_BOUNDS** / MISSING；exact-relpath 分支校验 `assets[r]` 真实路径；`bases=[root, test_dir]` 保留 `..`，越界收集 `outside` → OUT_OF_BOUNDS；后缀匹配加 `_within_root` 过滤。`while r.startswith("./")` 替代误剥的 `lstrip("./")`。
- `_resolve_wildcard(ref, assets, project_root)`：新增 project_root 参数 + `_within_root` 过滤。
- `build_references` 新增 `out_of_bounds` 收集与返回键；`scan_project` summary 新增 `out_of_bounds_refs`；`_report` base 新增 `out_of_bounds: []`；`_marker_lines` 新增 `MISSING path boundary (out-of-bounds): {ref} ...`。
- **越界绝不 RESOLVED**：新状态 OUT_OF_BOUNDS → 明确 Finding + stdout 标记 → 冻结 gate REVIEW（非 PASS）。不存在文件的词法路径 → MISSING（非 OUT_OF_BOUNDS、非 RESOLVED）。

### F-41 逐条 INSERT 幂等（`check_seed_idempotency` + `_sql_statements`）
- **取消文件级 `SEED_GUARD_RE` 判断**。新增状态机 `_sql_statements(text)` → `(stmts, reliable)`，每条 `{text, skeleton, line}`；skeleton 屏蔽字符串/注释（状态 `' " \` -- # /* $`，支持 `\` 转义与 `''` 双写、dollar-quote）。
- 前置 `DELIMITER` 或 `CREATE PROCEDURE|FUNCTION|TRIGGER` 或未闭合构造 → `reliable=False` → **UNKNOWN_STATEMENT_SPLIT**（`dialect_check: UNKNOWN`），不猜测 PASS。
- 逐条 skeleton 匹配新增 `SEED_STMT_RE`（INSERT / REPLACE INTO / MERGE INTO）且无 `SEED_GUARD_RE` → `NO_IDEMPOTENCY_GENERIC`，**保留 line + statement（前 120 字符）**。一条安全语句不掩盖其他语句。
- 实证：`INSERT IGNORE INTO t_a VALUES(1);` + `INSERT INTO t_b VALUES(2);` → 仅第二条 flagged，line=2。

### F-42 逐条 CREATE TABLE 幂等（`check_ddl_idempotency`）
- **取消固定 120 字符窗口**。逐条 skeleton 匹配新增 `CREATE_TABLE_STMT_RE`（CREATE [TEMPORARY] TABLE）且无 `IF_NOT_EXISTS_RE` → `NO_IF_NOT_EXISTS_GENERIC`，带 `table` + `line`。
- 注释/字符串中的 `IF NOT EXISTS` 被 skeleton 屏蔽，不掩盖真实 plain CREATE；后续安全语句不掩盖前面 plain；多行 CREATE 正确识别；不可靠分割 → UNKNOWN。
- 保留文件级 `MYSQL_SP_GUARD_PRESENT`（verdict SKIPPED）兼容 test_11；marker 输出跳过它避免噪声。

### F-43 删除影响消费者恢复（`git_deletions` / `_git_show_file` / `build_deletion_impacts`）
- `git_deletions` 三源：staged（`git diff --cached --diff-filter=D`）/ unstaged（`git diff --diff-filter=D`）/ committed（`git show HEAD --diff-filter=D`）；`deleted.setdefault(p, source)` 保持首见来源，**三态不混淆**。
- 新增 `_git_show_file(project_root, relpath)`：依次 `git show HEAD:{relpath}` / `:{relpath}`（timeout 15），供已删除文件历史资产恢复。
- `build_deletion_impacts(deleted, reverse_index, missing_fixtures, ownership, assets, project_root)` 六参：consumers **同时来自 reverse_index 与 missing_fixtures**（`ref == dpath or _path_match(ref, dpath)`，项目根相对规范化，**禁 basename**）；新增 `consumer_count`；`is_asset` 按 `ASSET_EXTS` 后缀判定（文件已删时 assets 必不含）；tables 缺失且 `.sql/.ddl` 时从历史内容 `_tables_from_content` 恢复。
- `scan_project`：missing 去重——删除记录已覆盖的 missing 引用不再重复计入，防双计。
- **修复 P2-D §13.1 历史缺口**：`deletion_impacts[].consumers` 不再为空。实证 staged 删除 `sql/seed.sql` → consumers=`['ruoyi-system/src/test/java/DemoTest.java']`，consumer_count=1，source=staged，stdout `NEW missing (deleted)`。

## 3. 测试（任务 §6）

**保留原 32 项 + 新增 19 项 = 51 项，全绿。** 全部临时目录 + 临时 Git 仓库，无真实业务数据库。

新增 `TestP2D1Integrity`（19 例）：

| 场景 | 测试 | 结果 |
|---|---|---|
| 外部绝对路径 | test_f40_external_absolute_path_non_pass | PASS |
| ../ 越界 | test_f40_dotdot_escape_non_pass | PASS |
| 外部符号链接 | test_f40_external_symlink_non_pass | PASS |
| 内部符号链接 | test_f40_internal_symlink_resolved_pass | PASS |
| 嵌套符号链接（内/外） | test_f40_nested_symlinks | PASS |
| 不存在词法路径 | test_f40_nonexistent_lexical_path_missing_not_resolved | PASS |
| 多条 INSERT 混合 | test_f41_mixed_insert_flags_only_unsafe_with_line | PASS |
| 全守卫 INSERT | test_f41_all_guarded_insert_no_issue | PASS |
| 多条 CREATE 混合 | test_f42_mixed_create_flags_only_plain_with_line | PASS |
| 注释/字符串干扰 | test_f42_comment_and_string_if_not_exists_no_mask | PASS |
| 后续安全不掩盖前面 | test_f42_later_safe_create_does_not_mask_earlier | PASS |
| 多行 CREATE | test_f42_multiline_create_detected | PASS |
| UNKNOWN 复杂 SQL | test_unknown_complex_sql_non_pass | PASS |
| 删除消费者恢复 | test_f43_deleted_consumer_recovery | PASS |
| 删除资产类型+历史表 | test_f43_deleted_asset_type_and_historical_tables | PASS |
| 同名不同目录 | test_f43_same_name_different_dirs_no_basename_guess | PASS |
| staged vs unstaged | test_f43_staged_vs_unstaged_distinction | PASS |
| committed 删除 | test_f43_committed_deletion_distinct | PASS |
| JSON 工件统计一致 | test_gate_json_artifact_consistency | PASS |

运行：`python3 -m unittest discover -s .aegis/tests -t .aegis -p 'test_asset_check.py'` → **Ran 51 tests OK**（exit 0）。

## 4. 回归（任务 §8，suite green）

| 套件 | 命令 pattern | 结果 |
|---|---|---|
| Asset 全量 | test_asset_check.py | **51/51 OK** |
| Health | test_health_check.py | **72/72 OK** |
| Mapper | test_mapper_check.py | **103/103 OK** |
| Architecture | test_arch_check.py | **48/48 OK** |
| Config | test_project_config.py | **80/80 OK** |
| Canonical 全量 | discover -s .aegis/tests -t .aegis | **354/354 OK**（335 + 19 新增） |

## 5. Gate 验证（任务 §7/§8，不修改 gate-check.py）

### 5.1 冻结 Gate 消费（真实子进程 + classify_gate）
独立 ad-hoc（OS 临时目录，跑完已删）经 `Project.classify → gate.classify_gate("asset", cr, "ci")` 验证八项：**8/8 PASS** —
1. 正常资产 → PASS
2. 越界路径 → REVIEW（非 PASS）
3. 不安全 INSERT → REVIEW（非 PASS）
4. 不安全 DDL → REVIEW（非 PASS）
5. 删除资源有消费者明细（consumers 非空 + `NEW missing (deleted)`）
6. UNKNOWN → REVIEW（非 PASS，不假 PASS）
7. stdout 截断不丢标记（60 缺失，`NEW missing` 仍在 stdout[:5000]，工件含全 60）
8. JSON 工件统计一致（summary 计数 == 列表长度；legacy 五键 + execution_status 一致）

### 5.2 Gate test / Gate CI（既有状态，前后对照硬证据）
- `gate-check.py test`（10 故障注入）：**9/10 PASS**，S6_complexity_growth=BLOCKED。
- `gate-check.py ci`（全 7 checker）：**OVERALL BLOCKED**（build/arch/asset/mapper FAIL、health BLOCKED、gitleaks/baseline PASS）。

**证明非本任务回归：** 用 `git worktree add --detach <tmp> HEAD` 取**纯 HEAD（接管前）**独立运行，结果**完全相同**（S6 BLOCKED、9/10；CI OVERALL BLOCKED 同分布）。worktree 已 `remove --force` 清除，仅余主工作区。
- 根因：本仓库（AEGIS 框架自身）**无 `.aegis/aegis-project.yaml`** → asset 自扫 `CONFIG_NOT_FOUND` BLOCKED exit 2（结构性，与 F-40~43 逻辑无关）；S6 属 arch 复杂度场景（gate/arch 脚本，本任务未触碰）；build/mapper/health 同为配置/工具缺失。

**suite green 与 ad-hoc 明确区分：** §4 为 unittest suite green；§5.1 为独立 ad-hoc（非 suite）；§5.2 为冻结 gate 脚本既有行为（前后对照证明无回归）。

## 6. 修改边界（任务 §9，全部遵守）

仅改：`.aegis/scripts/asset-check.py`、`.aegis/tests/test_asset_check.py`、三份 docs。
**未触碰：** gate-check.py / schema / core.loader·validator·models / 其余五 checker（health/mapper/arch/config/baseline）/ hook / CI / 37 条治理规则。原 32 测试零删除。

## 7. Git Commit（任务 §10）

- 独立提交 message：`fix(aegis): harden asset integrity and deletion analysis`
- parent：`2f09da0`；分支 `feature/aegis-v1.1-project-aware-governance`（commit hash 见 `git log` HEAD / 交付会话）。
- 显式暂存本任务 5 文件：asset-check.py、test_asset_check.py、三份 docs。
- **不 amend / 不覆盖并行会话提交（对方无提交）/ 不修改 main / 不合并 / 不推送 / 不创建 Tag。**

## 8. 未解决 / 后续（不阻断本任务验收）

1. Schema 路线 A（asset_roots / shared_asset_roots / dialect）仍存档待批；当前路线 B 下方言专属检查恒 SKIPPED/UNKNOWN（非完整方言裁决）。
2. unknown_owner / ambiguous 计入 has_findings 但无 MISSING 标记 → gate 仍 PASS；是否升级为阻断信号留待 P2-F 结构化消费裁定。
3. 本仓库自身无配置 → CI asset BLOCKED 为结构性既有状态（非缺陷）；如需框架自扫绿，需另行配置（超出本任务边界）。

**完成后停止，等待独立验收。不提前进入 P2-E。**