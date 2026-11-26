# AEGIS v1.1 — P2-D.2 交付报告：Asset Discovery Boundary & Deletion Provenance

- 任务：P2-D.2（Risk MEDIUM，用户已批准实施）
- 目标：修复 F-44 / F-45 / F-46
- 分支：`feature/aegis-v1.1-project-aware-governance`
- 基线 HEAD（提交前）：`c849b61`（P2-D.1）；main `668b296`、tag `aegis-v1.0.0`=`220e326`、remote `2f09da0` 全程未动
- 报告日期：2026-11-26
- 配套：`docs/aegis-v1.1-p2d2-task-context.md`（Task Context）、`docs/aegis-v1.1-p2d1-asset-integrity-report.md`（前序）
- 实现文件：`.aegis/scripts/asset-check.py`，VERSION `1.1.0-p2d2`，999 行，md5 `ca6e2c6ab7c03bf17c2061a968389588`
- 测试文件：`.aegis/tests/test_asset_check.py`，1145 行，md5 `ad3af20af0edc7c80721bb395e3a6a66`，75 例

---

## 1. Git 与并行会话检查（任务 §1）

| 检查项 | 结果 |
|---|---|
| HEAD（起手） | `c849b611c931d17c482c2caa2768e926458b8da6` == Base ✓ |
| branch | `feature/aegis-v1.1-project-aware-governance` ✓ |
| `git status`（起手） | 空（P2-D.1 已提交，无并行会话工作区改动） |
| main | `668b296`（未动） |
| tag `aegis-v1.0.0` | `220e326`（未动） |
| asset-check.py md5（接管基线） | `ac3deba754fafd79967e4914b6a8ed5a`（847 行，P2-D.1 提交态） |
| test_asset_check.py md5（接管基线） | `08ae73d24747ef01961bcecee30b88d4`（823 行，51 例） |

**结论：** P2-D.1 已提交（`c849b61`，parent `2f09da0`）。起手无并行会话改动，无需交接处置。实现期间 patch 工具曾报「文件自上次读取后被外部修改」告警 → 立即以 grep 标记计数 / py_compile / md5 核验，确认仍为本会话版本后继续；未见实际他会话内容写入。全程不覆盖、不清理、不 reset、不 stash。

## 2. Gate 1：修复前复现（任务 §2）

证据脚本 `${TMPDIR}/hermes-verify-p2d2-repro.py`，日志 `${TMPDIR}/hermes-verify-p2d2-prefix-evidence.log`（保留）。在 `c849b61` 提交态复现：

| 缺陷 | 复现现象（修复前） |
|---|---|
| **F-44** 外部符号链接进入资产发现 | 项目内 `sql/ext.sql` → 项目外 `evil.sql`（`CREATE TABLE t_ext_external`）；`discover_assets` 跟随链接读取外部 SQL，`ddl_ownership keys: ['t_ext_external']`——外部 DDL 参与表所有权计算，无 OUT_OF_SCOPE Finding |
| **F-45** suffix 误判同一消费者 | 引用 `a/data.sql`，项目内存在 `sql/a/data.sql` 与 `other/sql/a/data.sql` 两个不同文件；旧 suffix 逻辑判 `ambiguous_references: ['a/data.sql']`、`reverse_index: {}`——以路径后缀推断消费者，无法区分同名不同目录 |
| **F-46** 已提交删除 DDL 无法恢复历史表 | committed 删除 `sql/schema.sql`（`CREATE TABLE t_hist`）；旧 `_git_show_file` 仅试 HEAD/index（均已无文件）→ `tables: []`、`consumer_count: 1`——历史表定义丢失，默认空表而非 UNKNOWN |

三者修复前均真实存在（REPRO_EXIT=0）。

## 3. F-44 资产发现边界（任务 §3）

`discover_assets(project_root)`（asset-check.py:229）重写，返回 `(assets, out_of_scope)`：

1. **发现即查符号链接**：`os.walk(root, followlinks=True)`，对每个目录/文件用 `Path.resolve()` 取规范化真实路径。
2. **containment 判定**：真实路径必须 `relative_to(project_root.resolve())` 成功；越界 → 记 `out_of_scope`，**不进 assets**。
3. **外部链接不入正常集合**：`external_symlink`（文件/目录）逐条记 `{path, kind, reason, target}`。
4. **不读取项目外 SQL 内容**：越界链接在读取前即被拦截，`build_ddl_ownership` 只消费 assets → 外部 DDL 永不参与所有权。
5. **外部 DDL 不参与 owned_tables**：实证 `t_ext` 不在 `ddl_ownership`，`assets_scanned==0`。
6. **明确 OUT_OF_SCOPE Finding**：`scan_project` 将 out_of_scope 计入 reasons + summary `out_of_scope_assets` + `_report` 键 `out_of_scope` + `_marker_lines` 输出 `MISSING asset boundary (out-of-scope): {path} ({reason})`。
7. **不返回假 PASS**：`has_findings` 追加 `or out_of_scope` → execution_status 非 PASS（实证 FINDINGS / Gate REVIEW）。
8. **内部链接正常**：真实路径在项目内 → 按真实相对键收录，引用可解析（实证 PASS）。
9. **去重**：`assets.setdefault(real_relpath, ...)`——多个链接指向同一真实文件只计一次。
10. **循环识别**：`visited_dirs` 记录已遍历真实目录；指向**祖先**目录（`real==dp_real or dp_real.startswith(real+os.sep)`）→ 真循环，记 `symlink_loop` Finding；指向**已遍历兄弟**目录 → 交叉链接，静默去重（非循环，避免误报）。

**四类链接全覆盖**：文件链接 / 目录链接 / 嵌套链接（walk 跟随 + visited_dirs）/ 悬空链接（resolve 失败或目标不存在 → `dangling_symlink`，不入 assets）。

**边界保护落在资产自动发现路径本身**，而非仅资源引用解析函数（满足 §3 末条禁令）。

## 4. F-45 消费者路径精确匹配（任务 §4）

- **废弃 suffix/basename 推断**。`_path_match(a, b)`（:114）只做完整项目相对路径相等：`bool(a) and bool(b) and a == b`。禁 basename、禁 suffix。
- `_resolve_literal(ref, test, assets, project_root)`（:378）：以 `root` / `test_dir` / `root+module_path` 三基的真实文件存在性解析引用 → 规范化项目内真实相对路径作为比较键；`_rel` 折叠合法 `../`；多候选 → **AMBIGUOUS**；越界 → OUT_OF_BOUNDS；不存在 → MISSING；**绝不猜测消费者**。
- **重点场景实证**：`sql/a/data.sql` 与 `other/sql/a/data.sql` 视为两个不同文件——引用 `sql/a/data.sql` 只命中前者，后者不入 reverse_index，无 ambiguous。
- 同时覆盖：测试目录相对引用、项目根相对引用、嵌套相对引用、同名不同目录、合法内部符号链接引用（真实路径语义一致）、不存在目标（MISSING）、路径大小写与 `./` 规范化。

## 5. F-46 Git 删除历史溯源（任务 §5）

`_git_show_file(project_root, relpath, source=None)`（:635）→ `(content, provenance)`，按 source 分派恢复顺序；新增 `_find_delete_commit(root, relpath)`（:622，`git log --diff-filter=D --format=%H -n 1 -- <path>`，timeout 15）。

| 状态 | 判定 | 恢复源 | provenance |
|---|---|---|---|
| **A. Staged** | Index 已删、HEAD 仍有 | `git show HEAD:<path>` | `recovered_from="HEAD"` |
| **B. Unstaged** | 工作区无、Index 仍有 | `git show :<path>` | `recovered_from="index"` |
| **C. Committed** | HEAD 无 | 定位删除 commit C → `git show C^:<path>` | `delete_commit=C`、`recovered_from="C^"` |

`build_deletion_impacts`（:683）表恢复块：
- 有 ownership tables → `tables_status="RECOVERED"`，`recovered_from="ownership"`。
- 非 SQL/DDL → `NOT_APPLICABLE`。
- SQL/DDL 无 ownership → 读历史文本 `_tables_from_content`（**只读解析，不执行 SQL**）；成功 → RECOVERED + 原始表名 + 关联 owned_tables；失败 → **`tables_status="UNKNOWN"` + `recovery_reason`**，绝不默认 `tables=[]`。
- `scan_project` 汇总 `deletion_history_unknown` 计数 + reasons + `_marker_lines` 输出 `MISSING deletion history (UNKNOWN): {path}`。
- **全部 subprocess argv**，不拼 shell；路径作为独立参数传入。

**父提交识别实证**：`provenance.delete_commit == git rev-parse HEAD`（删除 commit），`recovered_from == f"{del_commit}^"`，历史表名 `t_p` 正确恢复。

## 6. 测试临时目录清理（任务 §6）

- 头部新增 `atexit` / `shutil` + 全局 `_PROJECT_TMP_DIRS` 注册表 + `_cleanup_project_tmp_dirs()`（`shutil.rmtree(ignore_errors=True)`）+ `atexit.register`。
- `Project.__init__` 登记自建 tmp；新增 `Project.cleanup()` 供 `addCleanup`。
- 新测试一律 `self.addCleanup(p.cleanup)` / `addCleanup(shutil.rmtree, d, ignore_errors=True)`；每测试独立目录。
- **只清理本套件自建目录**（`tempfile.mkdtemp(prefix="p2d_"+pid+"_")` / `p2d2_ext_` / `p2d2_gate_ext_`）；绝不触碰他会话 `hermes-verify-*` / `hermes-verify-p2d-proj_*` 残留。

## 7. 测试矩阵（任务 §7）

**保留原 51 项 + 新增 24 项 = 75 项，全绿。** 全部独立临时目录 + 独立临时 Git 仓库，无真实业务数据库。

| 组 | 新增测试 | 数 |
|---|---|---|
| F-44 | external_file_symlink / external_dir_symlink / internal_file_symlink / internal_dir_symlink / symlink_loop / dangling_symlink / external_ddl_not_owned | 7 |
| F-45 | nested_same_suffix_distinct / same_name_different_dirs / legal_internal_dotdot / test_dir_relative / project_root_relative / internal_symlink_reference / ambiguous_path / nonexistent_missing / dot_normalization | 9 |
| F-46 | staged_deletion / unstaged_deletion / committed_deletion / history_table_name_recovery / multi_table_recovery / history_not_exist_unknown / delete_commit_parent_identified / unrecoverable_history_unknown_subprocess | 8 |

**原 51 项保全说明**：`test_04_same_name_different_dirs` 原断言依赖 suffix 产生的 AMBIGUOUS；F-45 废弃 suffix 后，裸 basename `seed.sql` 的正确行为是 MISSING（不猜测）。按新语义校正断言为「不入 reverse_index + 标记 MISSING」，**保留原测试意图（同名不同目录不得静默解析）与总数 51**，非删除/弱化。其余 50 项断言未改。

## 8. Gate 联动（任务 §8，真实 Asset Checker 子进程）

**不修改 `gate-check.py`。** ad-hoc 脚本 `${TMPDIR}/hermes-verify-p2d2-gate.py` 复用夹具 `Project`（真实 `subprocess.run([sys.executable, asset-check.py, scan, ...])`）+ `gate.classify_gate`，日志 `${TMPDIR}/p2d2_gate.log`：

| # | 验证项 | 结果 |
|---|---|---|
| 1 | 外部符号链接 → 非 PASS | PASS（status=FINDINGS, classify=REVIEW） |
| 2 | 外部 DDL 不进入正常资产索引 | PASS（assets_scanned=0, ownership=[]） |
| 3 | 内部符号链接 → 正常识别 | PASS（status=PASS, real 路径入 reverse_index） |
| 4 | 不同路径后缀相同 → 不错误匹配 | PASS（仅 sql/a/data.sql 命中） |
| 5 | 合法相对引用 → 正常匹配 | PASS（../resources/sql/x.sql 解析） |
| 6 | staged deletion → 消费者可恢复 | PASS（RECOVERED, tables=[t_s], consumers 非空） |
| 7 | unstaged deletion → 消费者可恢复 | PASS（RECOVERED, tables=[t_u]） |
| 8 | committed deletion → 历史表信息可恢复 | PASS（RECOVERED, tables=[t_hist], delete_commit 记录） |
| 9 | 历史信息无法恢复 → UNKNOWN | PASS（父提交 blob 对象缺失 → tables_status=UNKNOWN + recovery_reason） |
| 10 | stdout 前 5000 字符保留关键状态 | PASS（head 含 MISSING + out-of-scope 标记） |
| 11 | 工件与 Summary 统计一致 | PASS（summary↔art 各计数 + legacy 四键一致） |

**GATE_LINKAGE 11/11 PASS。** item 9 以「父提交树完整但 blob 对象缺失」构造真实不可恢复历史（删除检测仍成功、内容恢复失败），并固化为常驻测试 `test_f46_unrecoverable_history_unknown_subprocess`。

## 9. 回归测试（任务 §9）

| 套件 | 结果 | 分类 |
|---|---|---|
| Asset 全量 | **75/75 OK**（8.8s） | Canonical suite green |
| Health | **72/72 OK** | Canonical suite green |
| Mapper | **103/103 OK** | Canonical suite green |
| Architecture（`test_arch_check.py`） | **48/48 OK** | Canonical suite green |
| Config | **80/80 OK** | Canonical suite green |
| canonical 全量 | **378/378 OK**（20.5s，=354 基线 + 24 新） | Canonical suite green |
| Gate test | 9/10（S6_complexity_growth BLOCKED） | **历史基线差异**（既有，非回归） |
| Gate CI | OVERALL BLOCKED（build/arch/asset/mapper FAIL、health BLOCKED、gitleaks/baseline PASS） | **历史基线差异**（见下对照） |
| Diff Check（baseline-check test） | **8/8 PASS** + `git diff --check` 干净 | Canonical suite green |
| 真实子进程 ad-hoc（§8） | 11/11 PASS | Ad-hoc |

**Gate CI BLOCKED 非回归之实证**：`git worktree add --detach $TMPDIR/p2d2_head_wt HEAD`（HEAD=`c849b61` pristine，不含本任务改动）跑同一 `gate-check.py ci`，输出与工作区**逐项一致**：gitleaks PASS / build FAIL / arch FAIL / baseline PASS / asset FAIL / mapper FAIL / health BLOCKED / OVERALL BLOCKED。根因：本仓库根无 `.aegis/aegis-project.yaml`（CONFIG_NOT_FOUND，exit 2）→ 各 checker 结构性 FAIL/BLOCKED。完毕 `git worktree remove --force`。**Gate test S6 与 Gate CI BLOCKED 均为仓库既有状态，与本任务无关。**

状态分类口径：Canonical suite green（执行成功）/ Ad-hoc（真实子进程联动）/ 历史基线差异（HEAD worktree 对照证明既有）/ UNKNOWN·BLOCKED·SKIPPED（明确标注，不冒充 PASS）。

## 10. Git Commit（任务 §11）

- 提交信息：`fix(aegis): harden asset discovery and deletion provenance`
- parent：`c849b61`（不 amend）
- 显式暂存本任务 4 文件：`.aegis/scripts/asset-check.py`、`.aegis/tests/test_asset_check.py`、`docs/aegis-v1.1-p2d2-task-context.md`、`docs/aegis-v1.1-p2d2-asset-discovery-report.md`
- 不覆盖并行会话提交、不修改 main、不合并、不推送、不创建 Tag。
- 提交哈希：见验收时 `git log -1`（本报告与该提交同体，哈希于提交后确定）。

## 11. 未解决问题（登记，不在本任务扩大修改）

1. **UNKNOWN_OWNER → Gate PASS**：无主表当前不阻断 Gate。按任务 §10 登记 **P2-F** 处理。
2. **Schema 缺口**：`asset_roots` / `shared_asset_roots` / dialect 字段未获批扩展；继续路线 B（零 Schema 扩展），方言检查恒 SKIPPED/UNKNOWN，不伪装 PASS。
3. **Gate CI 结构性 BLOCKED**：本仓库根缺 `.aegis/aegis-project.yaml`，属仓库既有状态（HEAD worktree 已举证），非本任务引入；如需真实 CI 绿，须另行提供项目配置（超出本任务范围）。
4. **Gate test S6_complexity_growth BLOCKED**：既有基线，非回归。

## 12. 完成状态

实现 + 测试 + 回归 + 真实子进程联动验证全部完成并独立提交。**完成后停止，等待独立验收。禁止提前进入 P2-E。**

## 13. Development Trace（AGENTS.md MEDIUM 强制）

```yaml
task_id: AEGIS-V11-P2-D.2
agent: Hermes (default profile)
risk_tier: MEDIUM
base_commit: c849b61
applied_rules: [EQ-05, EQ-06, EQ-08, EQ-09, EQ-11, EQ-15, EQ-16]
na_rules:
  ARCH-002/003: 无跨模块依赖变更
design_decisions:
  - F-44 边界保护落在 discover_assets 自动发现路径本身（非仅引用解析）
  - 目录链接区分祖先回环(报 symlink_loop)与兄弟交叉链接(静默去重)
  - F-45 _path_match 仅完整相对路径相等，废 basename/suffix
  - F-46 按 source 分派恢复源，失败标 UNKNOWN+reason，不默认 tables=[]
  - 原 test_04 按 F-45 新语义校正断言(AMBIGUOUS→MISSING)，保留意图与总数51
changed_files:
  - .aegis/scripts/asset-check.py        # VERSION 1.1.0-p2d2, 999 行
  - .aegis/tests/test_asset_check.py     # 75 例, 1145 行
  - docs/aegis-v1.1-p2d2-task-context.md
  - docs/aegis-v1.1-p2d2-asset-discovery-report.md
verification_evidence:
  asset_suite: 75/75 OK
  canonical: 378/378 OK
  health: 72/72 OK
  mapper: 103/103 OK
  arch: 48/48 OK
  config: 80/80 OK
  gate_linkage_adhoc: 11/11 PASS (real subprocess)
  diff_check: baseline-check 8/8 PASS + git diff --check clean
  gate_test: 9/10 (S6 BLOCKED 既有基线)
  gate_ci: OVERALL BLOCKED (HEAD c849b61 worktree 逐项一致, 非回归)
exceptions:
  - UNKNOWN_OWNER→Gate PASS 登记 P2-F
  - Schema asset_roots/dialect 缺口未获批, 路线 B 方言恒 SKIPPED/UNKNOWN
final_status: IMPLEMENTED_VERIFIED_COMMITTED_AWAITING_ACCEPTANCE
git_constraints_honored: [no-amend, no-push, no-merge, no-tag, main-untouched, explicit-stage]
```