# AEGIS v1.1 — P2-B.2 Task Context
# Mapper SQL Grammar & Include Resolution

- task_id: aegis-v1.1-p2b2
- agent: Hermes (default profile)
- risk_tier: MEDIUM（单模块可逆修复；冻结 Gate/Schema/其他 Checker；不触外部系统）
- base_commit: 5d36893（P2-B.1）
- branch: feature/aegis-v1.1-project-aware-governance
- 批准: 用户正式批准实施（任务卡 §0）

## 1. Git 基线核验（§1）

| 项 | 值 |
|---|---|
| HEAD | 5d368934a812f0195b4b60e5a8d9b40d13c2c714（= 任务基线）|
| branch | feature/aegis-v1.1-project-aware-governance |
| HEAD~1 | 0b578ec（P2-B）|
| main | 668b296（不动）|
| tag aegis-v1.0.0 | 220e326（不动）|
| git status | 仅 2 份他会话未跟踪 docs（phase0-assessment / roadmap），保留不清理 |

保留 5d36893，不 amend。

## 2. 适用规则选择（registry 过滤）

- EQ-05（业务规则唯一权威）：表所有权唯一权威 = `modules[].owned_tables`；不建第二套配置解析器。
- EQ-08（错误路径分级）：UNKNOWN/BLOCKED 为 fail-closed Tier-1，不得静默降级 READ/PASS。
- EQ-09（测试证据）：74 旧测试全保留 + 新增矩阵；PASS 须实跑。
- EQ-06（删除治理）：本次不删除任何文件/符号对外契约；`parse_mapper_file` 签名保留（向后兼容 wrapper）。
- EQ-07（复杂度）：mapper-check.py 现 1271 行，新增控制在最小；不引入大型 SQL 解析依赖。
- ARCH-003（跨模块访问）：冻结分类口径不变（COMPLIANT/CROSS_MODULE_READ/ARCH_003_VIOLATION/EXISTING/EXPIRED/UNKNOWN）。
- 冻结契约（p2b-mapper-frozen-contract）：退出码 0/2/3/4、工件键集、stdout 标记、5000 截断、表名小写归一 —— 全部不改。
- N/A：Schema/Loader/Validator/Models、Architecture/Health/Asset/Baseline Checker、Gate、Hook/CI、37 条规则正文（任务卡 §9 禁改）。

## 3. Gate 1 — 修复前实复现（base 5d36893，临时 Fixture，无 zichan 依赖）

### F-36 DELETE FROM ... USING（form B）未被支持
core mapper（owns app_core），biz owns app_biz/app_contract：

| SQL | 修复前 rc | 修复前 ops | 期望 |
|---|---|---|---|
| `DELETE FROM app_core, app_biz USING app_core a JOIN app_biz b ON a.id=b.id` | **0** | `{APP_CORE:WRITE, APP_BIZ:READ}` | 两者均 WRITE（跨模块 WRITE 应 rc4）|
| `DELETE FROM a, b USING app_core a JOIN app_biz b ON a.id=b.id` | **3** | `{A:WRITE, B:READ, APP_CORE:READ, APP_BIZ:READ}` | CORE/BIZ 均 WRITE |

根因：`_parse_delete`(:578) 仅识别 `DELETE alias FROM refs`（form A）与单表 `DELETE FROM t`。
form B 中 FROM 后目标列表被当首表 WRITE，USING 后源表被 `_collect_table_scope` 当 READ scope；
别名目标（a,b）被 `_read_table` 当真实表名 → 垃圾 finding。**跨模块 WRITE 被静默放行 rc=0**。

### F-37 跨 Namespace 同名 Fragment 退回本地
biz.cols=`app_biz`，core 本地 cols=`app_core`，core select include 完整 refid `com.demo.biz.BizMapper.cols`：

| 场景 | 修复前 rc | 修复前 findings | 期望 |
|---|---|---|---|
| biz 文件存在（外部 cols=app_biz）| **0** | `[(app_core, COMPLIANT)]` | `(app_biz, CROSS_MODULE_READ)` |
| biz 文件不存在（外部目标缺失）| **0** | `[(app_core, COMPLIANT)]` | UNKNOWN（不得静默 PASS）|

根因：`parse_mapper_file`(:707) 每文件本地 fragments；`_flatten`(:658-662) 对完整 namespace refid
`fragments.get(refid)` 未命中后 **退回本地同名** `fragments.get(refid.split('.')[-1])` → 误用本地 fragment。

### F-38 UNKNOWN 统计不一致
unassigned mapper（BLOCKED）`--json` 完整 report：

```
execution_status = BLOCKED
summary.unknown_count = 0
COUNT(findings where classification==UNKNOWN) = 1   (MAPPER_UNASSIGNED)
→ 不一致: True
```

根因：`unknown_count` 多处手工 `+=1`，但 F-33 `MAPPER_UNASSIGNED` 的 UNKNOWN finding(:905) 未计入。
应统一为 `unknown_count = COUNT(findings==UNKNOWN)`（单一真源）。

## 4. 修复设计（Gate 1 授权）

### F-36
- 新增 `_read_delete_target_list`（复用 `_read_table`，逗号分隔，遇 `_STOP` 止）。
- 重写 `_parse_delete`：
  - FROM 紧跟 DELETE → 读 FROM 目标列表；若后随 `USING` → form B：targets=FROM 列表，scope=USING table_references；
    否则 targets=FROM 列表自身，scope=FROM 列表 + 后续 JOIN 源（READ）。
  - 否则 form A：targets=DELETE 后目标列表，scope=FROM table_references。
  - alias→real / name→real 映射取自 scope；多目标全部 WRITE；未解析目标 → UNKNOWN（`_emit_scope` unknown）。
- 禁止关键字猜测；复用既有 tokenizer/`_collect_table_scope`/`_emit_scope`。

### F-37
- 两阶段扫描：Phase 1 `_read_mapper_raw` 收集所有单归属 Mapper 的 (namespace, sql_id)→elem 全局索引；
  Phase 2 `_resolve_statements` 用全局索引解析 include。
- `_flatten(elem, global_fragments, namespace, ...)`：
  - 短 refid（无点）→ `(current_namespace, refid)`；完整 refid（有点）→ `rsplit('.',1)` 精确 `(ns,id)`。
  - **仅精确匹配，无本地同名退回**；未找到 → unresolved → UNKNOWN。
  - 动态 refid（含 `${`/`#{`）→ unresolved → UNKNOWN。
  - 递归进入 fragment 时以其自身 namespace 为 current（嵌套短 refid 正确归属）。
  - cycle/depth 键 = `(ns,id)` 元组；保留 INCLUDE_CYCLE / INCLUDE_DEPTH_EXCEEDED。
- `parse_mapper_file(path, global_fragments=None)` 保留旧签名（None→本地索引 wrapper），不破坏对外契约。

### F-38
- `_counts` 改为从 findings 派生 `unknown_count = sum(classification==UNKNOWN)`；删除所有手工 `+=1` 与 init。
- BLOCKED/SKIPPED 状态不变（`_gate_exit_code` 先判 BLOCKED→2，不冒充 UNKNOWN）；SKIPPED 无 findings→0。
- 新增 `UnknownCountTests`：多场景断言 `summary.unknown_count == COUNT(findings==UNKNOWN)`（自动断言防回归）。

## 5. 验证计划（Gate 3）
- Mapper 全量（74 旧 + 新增 F-36/F-37/F-38 + Gate 联动）；Architecture 48；Config 80。
- Gate test / Gate CI（基线对照法证明既有 FAIL 非本次引入）。
- 真实子进程 → 冻结 `classify_gate` / `normalize_arch_findings`；>5000 截断标记存活。
- Git Diff 仅本任务文件；提交态定向 ad-hoc。
- 独立提交 `fix(aegis): harden mapper grammar and includes`；不 amend/main/push/merge/tag。

## 6. 修改范围
仅 `.aegis/scripts/mapper-check.py`、`.aegis/tests/test_mapper_check.py`、本 Context/Report。
冻结件零改动。