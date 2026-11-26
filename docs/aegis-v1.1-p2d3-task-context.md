# AEGIS v1.1 — P2-D.3 Task Context

- **task_id**: AEGIS-V11-P2-D.3
- **agent**: Hermes (default profile)
- **base_commit**: c022699333096b5d7e8c2cfaec6e059d79281503 (c022699, P2-D.2)
- **branch**: feature/aegis-v1.1-project-aware-governance
- **risk_tier**: MEDIUM
- **scope**: 仅 `.aegis/scripts/asset-check.py`、`.aegis/tests/test_asset_check.py`、本报告与上下文文档。不改 Schema / Gate / 其他 Checker / Hook / CI。

## 1. 适用规则（registry 过滤后）

| 规则 | 级别 | 适用理由 | 验证 |
|---|---|---|---|
| EQ-05 业务规则单一来源 | MUST | 路径解析/DDL 解析逻辑收敛，不重复 | 代码审查 + 测试 |
| EQ-06 删除治理 | MUST | 涉及删除资产消费者恢复语义 | 反向依赖 grep + 测试 |
| EQ-08 错误路径分级 | MUST | 解析失败必须 UNKNOWN，不静默默认空 | F-48 测试 + 真实子进程 |
| EQ-09 测试证据 | MUST | 原 75 Asset 测试保留 + 新增回归 | unittest 全绿 |
| EQ-11 安全 | MUST | 不读项目外内容、不执行历史 DDL | F-49 边界测试 |
| EQ-07 复杂度 | SHOULD | asset-check 已 >800 LOC，新增函数小而内聚 | 函数级审查 |

N/A：EQ-10（无持久化 schema 变更）、ARCH-002/003（无跨模块依赖图变更，仅 asset-check 内部）。

## 2. 缺陷根因（Gate 1 复现）

### F-47 删除资产相对引用消费者恢复
`build_references` 用 `_resolve_literal` 基于**活文件系统**解析引用；资产被删除后 `fp.is_file()` 全 False → MISSING，`missing_fixtures` 仅存 `{reference(原始如 ../resources/sql/seed.sql), test, status, ref_type}`，**无规范化候选路径、无 module_id**。`build_deletion_impacts` 用 `ref == dpath or _path_match(ref, dpath)` 匹配，原始相对引用 ≠ 项目相对删除路径（如 `ruoyi-system/src/test/resources/sql/seed.sql`）→ 消费者无法恢复。仅当引用恰为 project-root 相对（ref==dpath）时偶然恢复。

### F-48 历史 DDL 精确解析
`_tables_from_content` 对**整段原文**跑 `CREATE_TABLE_RE/VIEW/ALTER.finditer` → 注释/字符串内的 `CREATE TABLE` 被误识别；不区分空表集合与解析失败；不支持可靠解析失败→UNKNOWN。

### F-49 路径候选优先级
`_resolve_literal` 候选循环 `if outside: return OUT_OF_BOUNDS`：只要**任一**基准产生越界候选即判越界，即使另一基准存在合法内部候选。合法内部引用被无故判越界。

## 3. 设计决策

- **F-47**：`_resolve_literal` MISSING 分支返回规范化内部候选键（词法 resolve，文件可不存在）；`missing_fixtures` 增 `candidates`+`module_id`，保留原始 `reference`/`test`。`build_deletion_impacts` 与 `scan_project` missing 过滤改用 `candidates ∪ {reference}` 全路径精确匹配。支持 test-root/module-root/project-root 三基准；多合法候选→AMBIGUOUS；禁 basename/suffix。
- **F-48**：`_sql_statements` skeleton 改为**与 text 等长**（字符串/美元引用内容补空格，注释本就不入 buf），行为对关键字搜索中性。`_tables_from_content` 复用 `_sql_statements`，在 skeleton 上定位真实 DDL 关键字位置，按位置从 text 提取表名（保留反引号/引号标识符，注释/字符串内关键字不入 skeleton 故被忽略）；返回 `(tables, status)`，status∈{OK,UNKNOWN}；空表集合≠解析失败。新增 CREATE_VIEW_STMT_RE/ALTER_TABLE_STMT_RE 关键字探测；CREATE_TABLE_RE 增 TEMPORARY。
- **F-49**：候选分内部/外部，**内部优先**：有合法内部存在候选→1 RESOLVED / >1 AMBIGUOUS；仅外部存在→OUT_OF_BOUNDS；无存在候选→MISSING（携内部候选键供 F-47）。内外同时存在取内部，不判越界。
- **历史 DDL↔所有权关联**：`build_deletion_impacts` 增可选 `owners_by_table`，恢复表附 `table_owners`；scan_project 传入。默认 None 保持既有 6 参调用兼容。

## 4. 验证计划（Gate 3 证据）

- 原 75 Asset 测试全保留全绿；新增 F-47/F-48/F-49 回归（独立临时 Git 仓库 + 真实子进程）。
- 跨模块全量回归 378+ 全绿。
- 冻结 Gate（gate-check test/ci）per-checker 与基线对照，无新增 DIFF。
- 修复前/后 ad-hoc 复现脚本对照取证（$TMPDIR，hermes-verify- 前缀，跑完清理）。

## 5. 完成判据

F-47/48/49 回归全绿 + 原 75 保留 + 全量回归绿 + Gate 无新增 DIFF + 独立 commit `fix(aegis): improve deletion reference and ddl accuracy`（不 amend/push/merge/tag）。完成后停止，等待独立验收，禁止进入 P2-E。