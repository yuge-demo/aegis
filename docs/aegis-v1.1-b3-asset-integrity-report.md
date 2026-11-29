# AEGIS v1.1 — Batch B3 交付报告
## Asset Checker Scope, Reference Resolution & Coverage Integrity

- **task_id**: `aegis-v11-b3-asset-integrity`
- **执行角色**: Hermes Senior Engineer
- **风险档**: MEDIUM（多组件行为变更 + 加性 Schema 扩展；git 易回滚；无 auth/数据完整性/公共契约破坏硬触发）
- **分支**: `feature/aegis-v1.1-workflow-readiness`
- **基础提交**: `70c864a`（B2 报告提交，与卡片预期一致；远端无更新，未回退）
- **Task Context**: `docs/aegis-v1.1-b3-task-context.md`
- **Schema 决策**: `.aegis/governance/adr/ADR-0002-b3-asset-scan-scope.md`（Status: Accepted）
- **状态**: 实现完成，全部验证通过；**停止，交 ChatGPT 独立验收；不自动进入 B4**。

---

## 1. 修复前复现（真实缺陷坐实）

探针 `~/.hermes/cache/scratch/b3-repro.py` 以**真实 asset-check.py 子进程**跑中性 temp fixture，修复前输出 `REPRO_DEFECTS_PRESENT: True`：

| 缺陷 | 修复前实测 |
|---|---|
| B3-A 备份被扫 | `B3A_backup_scanned: true`，`assets_scanned: 2`（output 备份 SQL 进入扫描） |
| B3-B 扩展名常量误判 | `missing_refs` 含 `".sql"` |
| B3-B FQCN 误判 | `missing_refs` 含 `"com.alibaba.fastjson2.JSON"` |
| B3-C library 拉低 coverage | `B3C_library_coverage_false: true`，lib 进 `missing_test_roots`，顶层无 `coverage_complete` 键 |

修复后同一探针输出 `REPRO_DEFECTS_PRESENT: False`（备份不再扫、`.sql`/FQCN 不再假缺失、library 不再拉低 coverage、顶层键已镜像）。

---

## 2. 变更清单（file:line）

仅触碰 3 个目标文件；`gate-check.py`、Mapper/Architecture/Health Checker、afid1、Finding Lifecycle、Baseline 守卫**零改动**（`git diff --stat` 佐证）。

### B3-A 扫描范围治理 — `.aegis/scripts/asset-check.py`
- `DEFAULT_SCAN_EXCLUDE_DIRS`（:83）：`output / backups / backup / dump / release / docs / .playwright-mcp / .playwright-cli`，**精确目录名 + 路径边界**匹配，禁 `*backup*` 模糊 glob。
- `_count_asset_files`（:256）：只数名不读内容（性能瓶颈是解析大 SQL，非走目录名）。
- `_scope_roots`（:272）：解析 `asset_roots`（容器校验 + is_dir，逃逸/缺失记 `scope_issues`）；收集模块 source/test/mapper roots 为 protected；归一化 `exclude_paths`。
- `_is_protected`（:320）：含**祖先链**判定——被显式声明（asset_roots 或模块 root）保护的子树抑制默认排除，正式 Migration 不被误排。
- `_excluded_by_paths`（:328）：精确项目相对路径边界匹配（`rel == e or rel.startswith(e + "/")`）。
- `discover_assets`（:333）：返回 4 元组 `(assets, out_of_scope, scan_stats, exclusions)`；保留 F-44 符号链接边界（loop/dangling/external 计 skipped）；排除可解释（path + rule + reason + excluded_files）。

### B3-B 资源引用识别 — `.aegis/scripts/asset-check.py`
- `_classify_literal`（:554）：区分 `RESOURCE / EXTENSION_CONSTANT / CLASS_NAME / UNKNOWN / NOT_RESOURCE`。纯扩展名（`.sql`）→ 常量；Java FQCN（无分隔符 + 点分标识符 + 末段大写，如 `com.alibaba.fastjson2.JSON`）→ 类名；无分隔符多点 FQCN-like → UNKNOWN；**大小写敏感**扩展名闸（`data.SQL` → UNKNOWN，遵循真实文件系统语义）。
- `extract_references`（:589）：重写，保留 quoted/wildcard/read-call 提取，**不忽略字符串引用**；不确定字面量保留为 UNKNOWN。
- `build_references` UNKNOWN 分支（:771）+ 返回 `unknown_references`（:812）：UNKNOWN 从不解析、从不制造假 MISSING，不确定 Finding 不丢弃。

### B3-C Coverage Completeness — `.aegis/scripts/asset-check.py`
- `COVERAGE_*` 四态常量（:92）。
- `discover_tests`（:459，无 test_roots 分支 :470）：未声明 test_roots **不再**进 `missing_roots`（仅「声明但缺失」才是 finding，保留 test_12 守卫）。
- `classify_module_coverage`（:503）：逐模块 `COMPLETE / INCOMPLETE / NOT_APPLICABLE / UNKNOWN`。`kind=library` 且无 test_roots → NOT_APPLICABLE（显式能力，不阻断他模块）；非 library 无 test_roots → UNKNOWN（绝不假定完整）；声明 root 缺失/不支持语言 → INCOMPLETE。
- `scan_project`（:1323）：全局 `coverage_complete = all(status ∈ {COMPLETE, NOT_APPLICABLE})`；**顶层镜像键**（:1463）与 `summary.coverage_complete` 一致；UNKNOWN 模块纳入 `has_findings`。

### B3-D 性能统计 — `.aegis/scripts/asset-check.py`
- `scan_stats` 八字段：`discovered_files / scanned_files / excluded_files / skipped_files`（discover_assets）+ `bytes_scanned / elapsed_ms / unknown_references / resolved_references`（scan_project，`import time` :35）。`bytes_scanned` 只计 SQL 文本 + 测试文件；默认排除的备份树**贡献 0 字节**（从不读取）。

### Schema 加性扩展 — `.aegis/schema/aegis-project.schema.yaml`（:226-250）
- `governance.checker_settings.asset` 新增 `exclude_paths` / `asset_roots`：`type: list, required: false, default: [], items: {type: path}`。`schema_version` 保持 **1**，`unknown_fields_policy: reject` 不变。
- 经泛型 `_materialize_checker_settings` / `apply_defaults` / `Governance.checker_settings: Mapping` 流通，**Loader/Validator/Model 零代码改**（测试坐实，见 §4）。

### 测试 — `.aegis/tests/test_asset_check.py`（+282 行）
- 新增 `TestB3AssetIntegrity`（21 测试）：Fixture A–N + scan_stats 八字段 + coverage 镜像一致性（complete/incomplete）+ Schema 接线（加载应用 / 空列表 / 未知字段拒绝）。**原有 138 个 Asset 测试全保留**。

---

## 3. Fixture A–N 覆盖（全部真实子进程）

| Fixture | 断言要点 | 结果 |
|---|---|---|
| A | 正常业务 SQL 不被排除（excluded_files=0，PASS） | ok |
| B | output 备份 SQL 默认排除（rule=default_generated_backup，可解释） | ok |
| C | 显式 asset_roots 限定走根（data/ 外不扫） | ok |
| D1 | 显式 asset_root 覆盖默认排除（backup/migration.sql 被扫） | ok |
| D2 | 模块 root 保护 backup 下正式 Migration（祖先链，不按名无条件排除） | ok |
| E | `".sql"` 不误判（非 missing 非 unknown） | ok |
| F | `com.alibaba.fastjson2.JSON` 不误判 | ok |
| G | 正常相对资源路径仍解析（RESOLVED，PASS） | ok |
| H | 真实缺失资源仍产 Finding（NEW missing → REVIEW） | ok |
| I | 无 test_roots 的 library = NOT_APPLICABLE（不阻断，coverage True） | ok |
| J | 有 test_roots 模块正常统计 COMPLETE | ok |
| K | 部分模块 INCOMPLETE 不被 COMPLETE 兄弟掩盖 | ok |
| L | **真实 ~1.9MB 备份 SQL** 不进入扫描（bytes_scanned < 200K，非 mock） | ok |
| M | 大小写边界（data/SEED.SQL → UNKNOWN）+ 路径边界（backups_extra 不被模糊排除） | ok |
| N | 未知资源引用保持 UNKNOWN（保留，不丢弃） | ok |

---

## 4. 验证证据

### Canonical（独立运行，非链式）
```
cd /Users/lianyu_1/GHXXB/aegis/.aegis
python3 -m unittest discover -s tests -t .
→ Ran 808 tests in 39.865s
→ OK (skipped=6)        # 787 基线 + 21 新增；exit 0
```
修复前基线 `Ran 787 tests / OK (skipped=6)`；现有 138 Asset 测试模块单独跑亦 `OK`，零回归。

### 独立 Ad-hoc（OS temp + hermes-verify- 前缀，真实子进程 + 真实未改 freshness 守卫，跑完清理）
脚本 `/private/var/folders/rz/.../T/hermes-verify-b3-adhoc.py`，15 项全 PASS：
```
HERMES_VERIFY_BASELINE_LIFECYCLE=PASS
ADHOC_EXIT=0
CLEANED / SCRIPT_REMOVED / NO_RESIDUE
```
端到端证明 **Lifecycle Core coverage 证据一致**（freshness `_checker_completeness` :185-189，未修改）：
- 顶层 `coverage_complete=True` → 无 `COVERAGE_INCOMPLETE`；
- `False` → 有 `COVERAGE_INCOMPLETE`；
- **artifact 级 False 覆盖 bundle True**（镜像守卫原样生效）。

### Schema 接线坐实（此前 UNVERIFIED 假设已验证）
- `test_schema_b3_settings_load_and_apply`：exclude_paths/asset_roots 经泛型 loader/validator/model 流通并应用。
- `test_schema_b3_unknown_field_rejected`：`asset: {bogus_field: 1}` → BLOCKED（reject 策略 intact）。
- `test_schema_b3_empty_lists_accepted`：空列表 → PASS（default [] 复现旧范围）。

---

## 5. 真实项目只读 A/B（DERIVED-B3，非正式配置回归）

探针 `~/.hermes/cache/scratch/b3-ab-scan.py`；OLD=`git HEAD` 检查器，NEW=工作树检查器；**进程内 `scan_project(cfg)` 只读捕获 report，从不调 `write_artifacts`**。派生配置置 OS temp 并标记 `DERIVED-B3`，单模块（ruoyi-system）口径，**不设 B3 settings**（OLD 全树走、NEW 应用默认排除 + 硬化分类器，隔离 B3 效应）。结果存 `~/.hermes/cache/scratch/b3-ab-results.json`。

| 指标 | budget-server OLD | budget-server NEW | zichan-0324 OLD | zichan-0324 NEW |
|---|---|---|---|---|
| 扫描耗时 (ms) | **25309.8** | **194.3** | 1821.3 | 1554.4 |
| execution_status | COMPLETED_WITH_FINDINGS | PASS | COMPLETED_WITH_FINDINGS | COMPLETED_WITH_FINDINGS |
| assets_scanned | 513 | 48 | 340 | 213 |
| test_files_scanned | 56 | 56 | 216 | 216 |
| excluded_files | —（无统计） | **465** | —（无统计） | 127 |
| missing_fixtures | 0 | 0 | **219** | **169** |
| unknown_references | —（无统计） | 1 | —（无统计） | **39** |
| coverage_complete | true(summary) | true(顶层+summary) | true(summary) | true(顶层+summary) |

**解读**：
- budget-server：`output/` 实测 **170M / 17 SQL**（含 `backup-140-*.sql`），OLD ~25.3s 与卡片历史问题吻合；NEW **194.3ms（≈130× 提速）**，排除 465 文件，状态由 FINDINGS 转 PASS。
- zichan-0324：missing_fixtures **219 → 169（−50）**，39 条 FQCN-like/大小写不确定引用**保留为 UNKNOWN**（不丢弃）；卡片已知误判（`.sql`、`com.alibaba.fastjson2.JSON`、无分隔符 FQCN）已消除。

**只读核实**：`write_artifacts` 仅在 `main()`（asset-check.py:1593）调用，`scan_project` 不写文件；两仓工件 mtime 均为 `2026-11-29 09:36`（早于探针运行 ~10:2x），**预存且未被触碰**（探针 `read_only_verified:false` 系判定式缺陷——误要求工件不存在；mtime + 调用点分析证伪）。两仓 `.aegis` 树为前序会话预存，本轮未写入。

---

## 6. 架构约束核验

| 约束 | 状态 |
|---|---|
| 不硬编码 RuoYi / 不为两业务项目写特例 | ✓ 分类器用通用 Java FQCN 约定；默认排除为通用目录名 |
| 不修改 afid1 / Finding Lifecycle / gate-check.py | ✓ diff 仅 3 文件 |
| 不修改 Mapper / Architecture / Health Checker | ✓ |
| Schema 扩展先落 ADR + 同步 Schema/Loader/Validator/Model/测试 | ✓ ADR-0002；泛型接线零代码改 + 测试坐实 |
| 不为减少误报丢弃不确定 Finding | ✓ UNKNOWN 保留（zichan 39 条） |
| 不修改 Baseline Lifecycle 安全守卫迁就 Asset | ✓ freshness 原样，仅补顶层镜像键 |
| 保留原有全部 Asset 测试 | ✓ 138 全保留 |
| 排除遵守路径边界，禁 basename 模糊 | ✓ Fixture M（backups_extra 不误排） |
| 显式 asset_roots 优先 + 正式 Migration 保护 | ✓ Fixture C/D1/D2 |

---

## 7. 诚实局限与债务

- **zichan 剩余 169 条 missing_fixtures 未逐条裁定**：本轮为 DERIVED 单模块测量，已消除卡片已知误判模式并将不确定引用转 UNKNOWN；剩余 missing 可能含真实缺失或单模块口径下的范围外引用，**未强行清零**（卡片禁止丢弃不确定 Finding）。正式多模块配置回归留待项目侧建正式 `aegis-project.yaml`。
- **DERIVED-B3 非正式配置回归**：两仓正式 `aegis-project.yaml` 未建（B2 遗留），A/B 用派生单模块配置，明确标记，不冒充正式回归。
- **EQ-07 复杂度信号**：`discover_assets`（:333-456，~124 LOC）超 100 LOC 函数审查阈值；内嵌闭包保持 F-44 符号链接契约内聚，138 测试全绿。本轮按「最小完整变更」不拆分（拆分有回归冻结契约风险），记为已审查信号。
- budget-server `com.ruoyi.system` 跨物理模块前缀重叠（B2 遗留）需项目侧定归属，非本轮阻塞。

---

## 8. Git

- 代码提交：`fix(aegis): harden asset scanning scope and coverage`
- 独立报告提交：`docs(aegis): B3 asset integrity delivery report`
- 推送当前功能分支 `feature/aegis-v1.1-workflow-readiness`。
- **不 amend、不修改 main、不合并、不创建 Tag**。他会话未跟踪文件 `.aegis/.aegis/` 保留不提交。

## 9. 后续

完成后**停止**，交 ChatGPT 独立验收。**禁止自动进入 B4**。
