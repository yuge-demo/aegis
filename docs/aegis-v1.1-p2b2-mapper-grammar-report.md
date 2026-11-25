---
task_id: aegis-v1.1-p2b2
title: Mapper SQL Grammar & Include Resolution
risk: MEDIUM
base_commit: 5d36893          # P2-B.1，保留不 amend
branch: feature/aegis-v1.1-project-aware-governance
status: DONE — 等待独立验收（未进入 P2-C）
---

## 1. 目标与范围
修复 Mapper Checker 三个已复现缺陷，**冻结** Gate/Schema/Loader/Validator/Models/其他 Checker/Hook/CI/37 条治理规则：
- **F-36** MySQL 多表 DELETE form B（`DELETE FROM target_list USING table_references`）写入目标识别。
- **F-37** 跨 Namespace Include 解析（全局 `(namespace, fragment_id)` 索引，精确匹配，禁止本地同名回退）。
- **F-38** UNKNOWN 统计一致性（`unknown_count = COUNT(findings.classification == UNKNOWN)`）。

只改 `.aegis/scripts/mapper-check.py`、`.aegis/tests/test_mapper_check.py` 及本任务 Context/Report。表所有权唯一权威仍为 `modules[].owned_tables`，未新增第二套配置解析器。

## 2. 修复前复现（base 5d36893，临时 Fixture 实测）
| 缺陷 | 输入 | 修复前结果 | 期望 |
|---|---|---|---|
| F-36 真表名 | `DELETE FROM app_core, app_biz USING app_core a JOIN app_biz b ON a.id=b.id` | `rc=0` `{APP_CORE:WRITE, APP_BIZ:READ}` | 双 WRITE |
| F-36 别名 | `DELETE FROM a, b USING app_core a JOIN app_biz b ON a.id=b.id` | `rc=3` `{A:WRITE, B:READ, APP_CORE:READ, APP_BIZ:READ}` | 别名映射→双 WRITE |
| F-37 外部同名 | biz.cols=app_biz；core 本地 cols=app_core；include 完整 refid→biz.cols | `rc=0` `[(app_core, COMPLIANT)]` | app_biz CROSS_MODULE_READ |
| F-37 外部缺失 | biz 无 cols；core 本地同名 cols；include→biz.cols | `rc=0` `[(app_core, COMPLIANT)]` | UNKNOWN |
| F-38 统计 | unassigned stray mapper（BLOCKED） | `summary.unknown_count=0`，`COUNT(findings UNKNOWN)=1` | 一致 |

根因：旧 `_parse_delete` 仅 form A + 单表 FROM，无 USING 分支；`_flatten` 用单文件本地 fragments 且对完整 refid 做 `split(".")[-1]` 本地回退；`unknown_count` 手工 `+= 1` 漏计 `MAPPER_UNASSIGNED` 的 UNKNOWN finding。

## 3. 修复设计
### F-36（`_parse_delete` + 新 helper `_read_delete_target_list`）
- 复用既有 tokenizer / `_read_table` / `_collect_table_scope` / `_emit_scope`，**不做关键字猜测**。
- form B：先读 `DELETE FROM` 后的逗号目标列表（`_read_delete_target_list`，遇 `USING`∈`_STOP` 自然停止），再收 `USING` 的 table_references 建 `alias→real` 与 `name→real` 双映射；每个目标解析为真实表→WRITE，其余 scope 表→READ。
- form A（`DELETE target_list FROM refs`）与单表 `DELETE FROM t` 行为保留。
- 多目标全部 WRITE；未知别名/目标→`_emit_scope` 追加 `${...}` UNKNOWN（不降级 READ）。
- 支持多删除目标、真实表名、别名、schema-qualified、反引号标识符。

### F-37（两阶段扫描 + 全局索引）
- `parse_mapper_file` 拆为 `_read_mapper_raw`（Phase 1：解析 XML，收 fragments/statements，**不解析 include**）+ `_resolve_statements`（Phase 2：对全局索引解析 include）+ 向后兼容 wrapper（`global_fragments=None` 时退化为单文件本地索引）。
- `scan_project`：Phase 1 遍历所有单 owner Mapper XML 建 `global_fragments[(namespace, sql_id)] = elem`；Phase 2 用全局索引解析每条语句。
- `_flatten(elem, global_fragments, namespace, ...)`：短 refid 用当前 namespace；完整 refid `rsplit(".",1)` 精确匹配，**无本地同名回退**；未找到/动态 refid→`${...}` UNKNOWN；嵌套 fragment 在**其自身 namespace** 解析短 refid；保留 include 调用栈做循环检测（`INCLUDE_CYCLE`）与深度上限（`_MAX_INCLUDE_DEPTH=20`，`INCLUDE_DEPTH_EXCEEDED`）。

### F-38（单一真相源）
- `_counts(findings, ...)` 内 `unknown_count = sum(1 for f in findings if f.classification == "UNKNOWN")`，删除全部手工 `+= 1`。
- BLOCKED 不冒充 UNKNOWN（`_gate_exit_code` 先报 BLOCKED=2）；SKIPPED 无 findings→0；同一 finding 不重复计。Summary 与 Findings 结构上恒等。

## 4. SQL 语法支持范围（DELETE）
- form A：`DELETE [LOW_PRIORITY|QUICK|IGNORE] target_list FROM table_references [WHERE...]`
- form B：`DELETE [modifiers] FROM target_list USING table_references [WHERE...]`
- 单表：`DELETE FROM t [WHERE...]`
- 目标可为真实表名 / 别名 / schema-qualified / 反引号；多目标全 WRITE；JOIN 源 READ；未知目标 UNKNOWN。
- 既有 UPDATE 多表、MERGE、INSERT..SELECT、CTE、子查询、UNION 行为不退化（74 旧测试全绿）。

## 5. Include 解析机制
全局索引 `(namespace, fragment_id) → SQL Fragment`；两阶段（先全量收集，后解析）；短 refid 本地、完整 refid 精确；禁止跨 namespace 本地回退；未解析/动态→UNKNOWN；保留调用上下文（栈）；嵌套跨 namespace、多层、循环、深度超限均正确处理。

## 6. 测试矩阵（临时 Fixture，不依赖 zichan 数据库）
**保留原有 74 测试，新增 29，合计 103。**
- F-36 `MultiDeleteUsingTests`（9）：form B 真表名多 WRITE / 别名多 WRITE / schema-qualified / 反引号 / 单目标 / 未知目标 UNKNOWN / form A 多目标回归 / 单表回归 / 跨模块双 WRITE（rc=4）。
- F-37 `CrossNamespaceIncludeTests`（11）：本地 fragment / 外部 namespace / 外部同名不回退 / 外部缺失 UNKNOWN / 本地同名但外部缺失 UNKNOWN / 嵌套跨 namespace / 外部 fragment 内短 refid 本地解析 / 多层 / 跨 namespace 循环 / 深度超限 / MERGE+fragment 不退化。
- F-38 `UnknownCountTests`（5）：COMPLETED summary==COUNT / unassigned BLOCKED 一致(rc=2) / SKIPPED 零 UNKNOWN / 单 UNKNOWN 不重复计 / UNKNOWN 经冻结 Gate 不 PASS。
- Gate 联动 `GateLinkageP2B2Tests`（4）：form B 双跨 WRITE→FAIL / 跨 ns include→REVIEW / 未解析 include→FAIL / >5000 关键标记存活。

## 7. Gate 真实联动（不修改 gate-check.py）
真实子进程输出经冻结 `classify_gate`/`run_checker` 消费逻辑。定向 ad-hoc **8/8 ALL_PASS**：
1. 两个跨模块 DELETE 目标均 WRITE（`{app_biz, app_contract}`，rc=4）。
2. Gate 不放行真跨模块 WRITE（gate=FAIL）。
3. 跨 Namespace Include 用正确 fragment（app_biz，非本地 app_core）。
4. 未解析 Include→UNKNOWN（rc=3）。
5. UNKNOWN 不得 PASS（gate=FAIL）。
6. Summary 统计正确（BLOCKED，summary=1==COUNT=1）。
7. Baseline 正常消费工件（`normalize_arch_findings`→2 条 ARCH-003 边）。
8. >5000 字符关键标记仍有效（len=36562，`ARCH_003_VIOLATION`∈out[:5000]）。
**区分**：suite green（103/103 unittest）与 ad-hoc（8/8 独立脚本）分别举证。

## 8. 测试结果
| 项 | 结果 |
|---|---|
| Mapper 全量 | **103/103 OK**（74 旧 + 29 新），exit 0 |
| Architecture 回归 | **48/48 OK**，exit 0 |
| Config 回归 | **80/80 OK**，exit 0 |
| Gate test | 9/10（`S6_complexity_growth` FAIL，基线既有） |
| Gate CI | OVERALL FAIL（build/arch/asset/mapper FAIL，基线既有） |
| 基线对照 | stash 本任务 2 文件→base 5d36893 跑 gate test/ci→**逐字一致**（GATE_TEST_IDENTICAL / GATE_CI_IDENTICAL）→pop 干净恢复 |
| 定向 ad-hoc | 8/8 ALL_PASS |

Gate test/CI 的 FAIL 经基线对照证明**非本次引入**：工具仓无 `.aegis/aegis-project.yaml`，mapper 在真实仓 BLOCKED(CONFIG not found)；S6 为冻结复杂度场景既有失败。

## 9. Git Diff 检查
- 仅 2 文件改动：`mapper-check.py`（1357 LOC）、`test_mapper_check.py`（1255 LOC）；`2 files changed, 489 insertions(+), 82 deletions(-)`。
- 冻结件零 diff：gate-check.py / arch-check.py / baseline-check.py / health-check.py / asset-check.py。
- Schema / lib(Loader/Validator/Models) / governance 零 diff。
- `VERSION = "1.1.2-p2b2"`。
- 他会话未跟踪文件 `docs/aegis-v1.1-phase0-assessment.md`、`docs/aegis-v1.1-roadmap.md` 未触碰。

## 10. Git Commit
独立提交 `fix(aegis): harden mapper grammar and includes`，只显式暂存本任务 4 文件（mapper-check.py、test_mapper_check.py、p2b2-task-context.md、本报告）。不 amend 5d36893、不修改 main、不推送、不合并、不创建 Tag。**完成后停止，等待独立验收，禁止进入 P2-C。**

## 11. 未解决问题 / 自评
- `scan_project` 随两阶段扫描进一步增大（EQ-07 信号）；helper 已按职责拆分（`_read_mapper_raw`/`_resolve_statements`/`_read_delete_target_list`），提取 scan 子函数留待后续阶段。
- 新集成测试沿用既有 `art["findings"]` 无 None 守卫风格（与 74 旧测试一致；运行时先断言 rc/art 存在），Pyright `reportOptionalSubscript` 为文件既有类型 posture，未新增运行时风险。
- form B 目标列表与 USING 之间若出现非标准语法（如目标带别名）按真实表名解析，符合 MySQL 语义；极端非法 SQL 仍走 UNKNOWN fail-closed。
- 未扩大修改范围；如需 schema 级 optional mapper_root / 大型 SQL 解析依赖，属未来提案，先提交影响分析。
