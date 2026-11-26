# AEGIS v1.1 — P2-D.3 Deletion Reference & Historical DDL Accuracy Report

- **task_id**: AEGIS-V11-P2-D.3
- **Base**: `c022699333096b5d7e8c2cfaec6e059d79281503` (P2-D.2)
- **Risk tier**: MEDIUM
- **Branch**: `feature/aegis-v1.1-project-aware-governance`
- **Commit message**: `fix(aegis): improve deletion reference and ddl accuracy`
- **Scope**: `.aegis/scripts/asset-check.py` + `.aegis/tests/test_asset_check.py` + 本报告 + Task Context。**未修改** Schema / Gate / 其他 Checker / Hook / CI。
- **Task Context**: `docs/aegis-v1.1-p2d3-task-context.md`

---

## 1. 缺陷与修复

### F-47 — 删除资产的相对引用消费者恢复

**根因**：`build_references` 把因资产删除而断裂的引用记入 `missing_fixtures`，但条目只存原始 `reference`（如 `../resources/sql/seed.sql`），不存规范化候选路径、不存 `module_id`。`build_deletion_impacts` 与 `scan_project` 的 missing 过滤却用「项目根相对全路径」匹配删除路径——原始相对引用永远匹配不上已删除的规范化路径，消费者丢失（`consumers: []`）。

**修复**（`asset-check.py`）：
- `_resolve_literal`（384）：MISSING 时仍返回**词法规范化内部候选键** `sorted(internal_keys)`（不依赖 `is_file()`，文件已删也保留键）。
- `build_references`（466）：LITERAL MISSING 条目新增 `module_id` 与 `candidates`；WILDCARD MISSING 条目新增 `module_id`。原始 `reference`、`test` 保留。
- `build_deletion_impacts`（730）：missing 匹配改用 `keys = set(mf["candidates"]) | {mf["reference"]}`，`any(_path_match(k, dpath))`。
- `scan_project._deleted_ref`（855）：同一「候选键 ∪ 原始 ref」口径过滤 missing，避免删除影响被重复计为普通 missing。

**路径基准**（`bases = [project_root, test_dir] + [root/module_path]`）覆盖 test-root / module-root / project-root 相对引用；全程 `_path_match` 全路径相等，**无 basename / suffix 猜测**。多合法内部候选 → AMBIGUOUS。

**修复前 → 修复后**（真实子进程，临时 Git 仓库，staged 删除 `../resources/sql/seed.sql`）：
```
consumers: []                                          → ['ruoyi-system/src/test/java/DemoTest.java']
missing entry keys: [ref_type,reference,status,test]   → 删除后重分类为 deletion impact（含 consumers）；
                                                          未删除的 missing 条目含 candidates+module_id（专项测试验证）
```

### F-48 — 历史 DDL 精确解析

**根因**：`_tables_from_content` 对**整文件**跑 `CREATE_TABLE_RE/CREATE_VIEW_RE/ALTER_TABLE_RE.finditer(content)`，注释与字符串里的 `CREATE TABLE` 被误收（`fake_comment/fake_block/fake_str`）。

**修复**：
- `_sql_statements`（141）：skeleton 改为与 text **严格等长**——字符串态每字符补空格（含 `\` 转义与 `''` 双引号）、dollar 开/闭标签补 `len(tag)` 个空格、dollar 内容补空格。偏移因此可用于精确定位。
- `_tables_from_content`（527）：复用 `_sql_statements`；`not reliable → ([], "UNKNOWN")`；逐语句在 **skeleton** 上用关键字探测器（`CREATE_TABLE_STMT_RE` / 新增 `CREATE_VIEW_STMT_RE` 98 / `ALTER_TABLE_STMT_RE` 99，仅定位不捕名）找真实 DDL 关键字位置，再 `name_re.match(text, km.start())` 从**等长 text** 取名（保留反引号/引号标识符）。有真实 DDL 关键字但名字不可识别 → `unknown=True`。返回 `(sorted(tables), "UNKNOWN"|"OK")`。
- `scan_sql_tables`（557）改三元组 `(tables, content, status)`；`build_ddl_ownership`（566）同步解包。
- `build_deletion_impacts`：历史 DDL `ddl_status=="UNKNOWN"` → `tables_status="UNKNOWN"` + `recovery_reason="historical DDL not reliably parseable"`；新增 `table_owners`（经 `owners_by_table` 把恢复表关联到模块所有权）。

**空集合 vs 解析失败**：注释/字符串内 DDL、纯 SELECT、无 DDL → `([], "OK")`（可靠空集）；DELIMITER / PROCEDURE / FUNCTION / TRIGGER / 未闭合 / `${dyn}` 不可识别名 → `([], "UNKNOWN")`。

**修复前 → 修复后**：
```
recovered tables: ['fake_block','fake_comment','fake_str','t_real'] → ['t_real']
```

### F-49 — 路径候选优先级

**根因**：`_resolve_literal` 旧逻辑只要任一基准产出外部候选即可能返回 OUT_OF_BOUNDS，即使另一基准存在合法内部候选——合法内部引用被无故判越界。

**修复**（`_resolve_literal` 384）：候选分为 `internal_existing`（真实存在的内部文件）、`internal_keys`（词法内部键，含已删）、`outside`（**真实存在**的外部文件）。判定优先级：
1. 唯一合法内部候选 → RESOLVED；
2. 多个合法内部候选 → AMBIGUOUS；
3. 仅外部候选（无内部存在）→ OUT_OF_BOUNDS；
4. 内外候选同时存在 → **内部优先**（RESOLVED/AMBIGUOUS），不判越界；
5. 均不存在 → MISSING + 词法内部键。

**修复前 → 修复后**（内部 `ruoyi-system/src/test/x.sql` + 外部 `../x.sql` 同时存在）：
```
ref status: OUT_OF_BOUNDS, out_of_bounds:[{targets:[/…/T/x.sql]}] → RESOLVED, out_of_bounds:[]
```

---

## 2. 测试证据（全部真实执行）

| 验证 | 命令 / 方式 | 结果 |
|---|---|---|
| Asset 套件（原 75 保留 + 22 新） | `python3 -m unittest discover -s .aegis/tests -t .aegis -p test_asset_check.py` | **Ran 97 tests … OK** |
| 全部跨模块回归 | `python3 -m unittest discover -s .aegis/tests -t .aegis` | **Ran 400 tests … OK**（Asset 97 / Health 72 / Mapper 103 / Arch 48 / Config 80） |
| 真实子进程 + 冻结 Gate | `hermes-verify-p2d3-gate.py`（临时 Git 仓库 + `gate.classify_gate("asset",…,"ci")`） | **10/10 PASS** |
| 修复前/后复现 | `hermes-verify-p2d3-prefix.py`（真实子进程） | 三缺陷修复前确证、修复后达期望 |
| skeleton 等长不变量 + DDL 语义 | importlib 直调，9 例 | `len(skeleton)==len(text)` 全过；注释/字符串/dollar 内 DDL 全忽略 |

**新增 22 例**（`TestP2D3Accuracy`，独立临时 Git 仓库 + 真实子进程 + 冻结 Gate；DDL 精度单测直调 `ac._tables_from_content`）：
- F-47（8）：staged / unstaged / committed 删除（`../resources/sql/seed.sql`）消费者恢复；module-root / project-root 相对删除；missing 条目保留 raw+test+module_id+candidates；不同目录同名文件不混淆；多候选 AMBIGUOUS。
- F-48（10）：单行注释 / 块注释 / 字符串内 CREATE TABLE 忽略；多条真实 TABLE/VIEW/ALTER；多行 DDL；引号/反引号标识符；不可识别名 UNKNOWN；空集合 vs 解析失败；历史恢复关联所有权（`table_owners={"t_real":["system"]}`）；历史不可解析 UNKNOWN（`deletion_history_unknown=1`）。
- F-49（4）：唯一内部 RESOLVED；多内部 AMBIGUOUS；仅外部 OUT_OF_BOUNDS；内外并存内部优先（`out_of_bounds=[]`）。

**冻结 Gate 验证明细**（10/10）：
```
[PASS] frozen-unchanged:.aegis/scripts/gate-check.py (diff='')
[PASS] frozen-unchanged:.aegis/schemas (diff='')
[PASS] frozen-unchanged:.aegis/hooks (diff='')
[PASS] frozen-unchanged:.github (diff='')
[PASS] clean-gate-PASS (rc=0 verdict=PASS)
[PASS] f47-consumer-recovered (consumers=['ruoyi-system/src/test/java/DemoTest.java'])
[PASS] f47-gate-REVIEW (rc=0 verdict=REVIEW)   # 经冻结 'NEW missing' 标记触发，契约未变
[PASS] f48-unknown-status (tables_status=UNKNOWN)
[PASS] f48-gate-not-PASS (verdict=REVIEW)
[PASS] f49-internal-wins (status=RESOLVED)
```

---

## 3. 变更文件

| 文件 | 变更 | 关键位置 |
|---|---|---|
| `.aegis/scripts/asset-check.py` | 修改（999→1072 行） | `CREATE_TABLE_RE` 82（+TEMPORARY）；`CREATE_VIEW_STMT_RE`/`ALTER_TABLE_STMT_RE` 98-99；`_sql_statements` 141（等长 skeleton）；`_resolve_literal` 384（F-49 优先级 + F-47 词法键）；`build_references` 466（missing +module_id/candidates）；`_tables_from_content` 527（F-48 复用语句切分）；`scan_sql_tables` 557（三元组）；`build_ddl_ownership` 566；`build_deletion_impacts` 730（候选键匹配 + UNKNOWN + table_owners）；`scan_project` 818 / `_deleted_ref` 855 |
| `.aegis/tests/test_asset_check.py` | 修改（1145→1388 行，+22 例，原 75 例零改动） | `TestP2D3Accuracy` |
| `docs/aegis-v1.1-p2d3-task-context.md` | 新增 | Gate 1 Task Context |
| `docs/aegis-v1.1-p2d3-deletion-accuracy-report.md` | 新增 | 本报告 |

`git diff --stat c022699`：asset-check.py +155/-41 区域、test_asset_check.py +243；冻结文件（gate-check.py / schemas / hooks / .github）`git diff c022699` 均为空。

---

## 4. Development Trace（MEDIUM 强制）

```yaml
task_id: AEGIS-V11-P2-D.3
agent: Hermes (default profile)
base_commit: c022699333096b5d7e8c2cfaec6e059d79281503
risk_tier: MEDIUM
applied_rules:
  - EQ-05  # 业务规则单一来源：候选键匹配口径在 build_deletion_impacts 与 _deleted_ref 统一
  - EQ-06  # 删除治理：改签名前 grep 确认无外部调用者；无文件删除
  - EQ-08  # 错误分级：UNKNOWN 显式区分可靠空集；OSError→UNKNOWN；Tier-1 scan 失败不静默
  - EQ-09  # 测试证据：97 Asset + 400 跨模块 + 10/10 冻结 Gate，全部真实执行
  - EQ-11  # 安全：无新增网络/凭据/外部写入；临时仓库隔离
  - EQ-07  # 复杂度（SHOULD）：asset-check.py 1072 行，函数均 <100 行
na_rules:
  - EQ-10      # 无持久化 schema 变更
  - ARCH-002/003  # 无跨模块依赖图变更（仅 asset-check 内部）
design_decisions:
  - F-48 采用「skeleton 定位关键字 + 等长 text 取名」，而非文件级正则；为此把 _sql_statements skeleton 改为与 text 严格等长
  - UNKNOWN 语义：reliable=False 或「有真实 DDL 关键字但名不可识别」→ UNKNOWN；空集+OK 与失败严格区分
  - F-49 优先级：内部存在候选 > 外部候选；外部候选须真实存在才记录
  - F-47：MISSING 保留词法内部键（不依赖 is_file），候选键∪原始 ref 全路径相等匹配，无 basename/suffix 猜测
  - 所有权关联用新增 table_owners 字段 + owners_by_table 可选参数，保持旧调用兼容，不改 tables/tables_status 既有语义
changed_files:
  - .aegis/scripts/asset-check.py
  - .aegis/tests/test_asset_check.py
  - docs/aegis-v1.1-p2d3-task-context.md
  - docs/aegis-v1.1-p2d3-deletion-accuracy-report.md
verification_evidence:
  asset_suite: "Ran 97 tests in 12.179s — OK"
  cross_module: "Ran 400 tests in 26.070s — OK"
  frozen_gate: "10/10 PASS（含冻结文件 git diff c022699 为空）"
  reproduction: "修复前 consumers:[] / fake_* 误收 / OUT_OF_BOUNDS；修复后消费者恢复 / ['t_real'] / RESOLVED"
  skeleton_invariant: "9 例 len(skeleton)==len(text) 全过"
exceptions: []   # 无技术债新增（EQ-16）；标识符字符集仍 [\w.]+，`my-t` 截为 my 属已覆盖格式范围，非新增缺陷
git_discipline:
  preserve_base: true      # c022699 保留为 parent
  amend: false
  push: false
  merge: false
  tag: false
  main_untouched: "668b296f2481a1de325319a523125721aaa2cf1e"
  tag_untouched: "aegis-v1.0.0 = 220e326492ba634846e19f3be83fe0023587a3a7"
final_status: IMPLEMENTED_VERIFIED_AWAITING_ACCEPTANCE
```

---

## 5. 质量门

- **Gate 1（设计授权）**：MEDIUM 分级、模块放置（仅 asset-check 内部）、依赖分析（grep 无外部调用者）、EQ-06 无删除 — PASS（Task Context）。
- **Gate 2（实现评审）**：EQ-08 UNKNOWN/空集分级、EQ-05 匹配口径统一、EQ-07 函数复杂度 — PASS。
- **Gate 3（质量授权）**：diff 审查（仅 2 代码文件 + 2 文档）、测试证据（97/400/10）、冻结文件未改、无新增债 — PASS。

## 6. 状态

实施与验证完成，**停止，等待独立验收**。未进入 P2-E。未 push / merge / tag / amend；main 与 `aegis-v1.0.0` Tag 未动。