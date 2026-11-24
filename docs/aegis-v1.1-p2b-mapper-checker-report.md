# AEGIS v1.1 — P2-B 交付报告：Project-aware Mapper Checker

```yaml
task_id: aegis-v1.1-p2b-mapper-checker
agent: hermes
risk_tier: medium
branch: feature/aegis-v1.1-project-aware-governance
parent_commit: 10b6ea8   # P2-A
version: mapper-check 1.1.0-p2b
date: 2026-11-24
final_status: implemented_verified_awaiting_acceptance
```

## 1. 现状与缺口

P2-A 的 `mapper-check.py` 是 `0.3.0-draft` 观察器：仅按 SQL 首关键字粗分类、表归属靠硬编码 RuoYi 字典、不读统一项目配置、不写机器可读工件、不参与 Gate 判定。缺口：

| 缺口 | P2-A 现状 | P2-B 目标 |
|---|---|---|
| 模块识别 | 无，按包名猜测 | 统一 Config Model + 明确 mapper_roots |
| 表所有权 | 硬编码 TABLE_OWNER | 唯一权威 `modules[].owned_tables` |
| SQL 识别 | 首关键字 | 读写分离、多表/子查询/CTE/UNION/INSERT-SELECT |
| 动态 SQL | 静默放行 | `${}` 表位 / 未解析 include → UNKNOWN（fail-closed） |
| 工件 | 无 | 稳定 JSON，gate/baseline 兼容 |
| Gate | 不参与 | 退出码 + 早发 stdout 标记，冻结 Gate 消费 |

## 2. 设计方案

**单一配置解析器（EQ-05）**：mapper 不另建解析器，通过 `_arch` 复用 P2-A `arch-check.py` 的 `load_config` / `build_table_owner` / `discover_maven` / `build_classifier` / `load_exceptions` / `match_exception`。规则常量 `RULE = "ARCH-003"`。

**扫描管线**（`scan_project`，mapper-check.py:541）：
1. `load_config` → 统一 Config Model；配置非法 → BLOCKED（exit 2）。
2. MyBatis Profile 未启用 → SKIPPED（exit 0）并说明原因。
3. `discover_maven` 解析单模块/多模块/多级 aggregator 拓扑。
4. 每模块按声明 `mapper_roots` 收集 XML；`_module_for_file`（:515）以 mapper_roots 优先归属，namespace 仅交叉验证。
5. `parse_mapper_file`（:477）展开 include / 动态标签 → `extract_tables`（:209）读写分离。
6. 表归属查 `build_table_owner`（小写键）；跨模块分类 + 例外匹配。
7. `_report`（:810）产出工件；`_gate_exit_code`（:841）定退出码；`emit_stdout`（:858）早发分类标记。

**结构异常不静默**（structure_findings）：`MAPPER_ROOT_MISSING`、`NAMESPACE_CONFLICT`、`DUPLICATE_TABLE_OWNER`、`MAPPER_UNASSIGNED`、零扫描 → BLOCKED。

## 3. SQL 识别能力边界

`extract_tables` 基于词法 token + 括号配对（`_tokenize`/`_match_parens`/`_walk`），**非首关键字分类**，同一语句可同时产出 READ 与 WRITE 表。

**已支持（READ）**：SELECT、JOIN（多表）、子查询、CTE（`WITH name AS (...)` 源表，CTE 别名不计为表）、UNION。
**已支持（WRITE）**：INSERT、UPDATE（含多表）、DELETE（含多表）、REPLACE、MERGE（INTO 目标=WRITE，USING 源=READ）。
**关键正确性**：`INSERT INTO purchase SELECT * FROM contract` → purchase=WRITE、contract=READ（test_07 / test_insert_select_write_and_read 验证）。

**规范化**（`_norm_table`:531）：取 schema-qualified 名的 bare 表部分（`split(".")[-1]`）、剥离 `` ` " [ ] `` 引用符、**小写**。与冻结 `arch-check.build_table_owner`（`tbl.lower()`，arch-check.py:640）一致。

**UNKNOWN（fail-closed，绝不转 PASS）**：
- `${identifier}` 出现在表位 → 动态表名不可确定（`_DYN` 标记）。
- 未解析 `<include refid>` → UNKNOWN（:677）。
- 表无所有者 → UNKNOWN（:706）。
- `#{parameter}` 是参数占位，**不**视为动态表名（test_parameter_not_dynamic_table）。
- 动态条件 `<if>/<where>/<foreach>` 等不影响表识别（test_09）。

**边界外（已知限制，见 §8）**：MERGE 仅支持标准 INTO/USING 子句形态；复杂方言特有语法（如 Oracle MERGE 的 WHEN MATCHED 子查询嵌套表）按 token 通用规则尽力识别，无法确定时落 UNKNOWN。

## 4. 模块和表所有权规则

- **模块归属**：优先明确 `mapper_roots`（支持每模块多根）；namespace 与配置模块冲突 → `NAMESPACE_CONFLICT`；XML 不属任何模块 → `MAPPER_UNASSIGNED`；多模块同时匹配 → 结构告警。**不**按 RuoYi 包名猜测。
- **表所有权唯一权威**：`modules[].owned_tables`。禁止独立 TABLE_OWNER 字典、禁止硬编码 RuoYi 归属、禁止表名前缀猜测、禁止把 namespace 当表所有者。
- **重复所有权**：同表被多模块声明 → `DUPLICATE_TABLE_OWNER`。
- **无法确定所有者** → UNKNOWN，不猜测。
- **大小写约定（冻结）**：所有权键与例外 `target_class` 均小写。Schema 无需扩展——现有 `owned_tables` + 小写规范化已覆盖普通表名/schema-qualified/引用符/大小写/重复检测，**未擅自扩大 Schema**。

## 5. 测试矩阵（43 测试，临时 Fixture，不依赖 zichan 数据库）

三套独立项目：A 单模块 MyBatis、B 多模块 Maven+MyBatis、C Java+Vue 混合。

| # | 要求场景 | 测试 |
|---|---|---|
| 1 | 模块内 SELECT | test_01_own_select_compliant |
| 2 | 跨模块 SELECT | test_02_cross_select_review |
| 3 | 跨模块 UPDATE | test_03_cross_update_block |
| 4 | 多表 JOIN | test_04_multi_join_own_and_cross / test_join_reads_both |
| 5 | 子查询 | test_05_subquery_cross / test_subquery_table |
| 6 | CTE | test_06_cte_cross / test_cte_source_not_alias |
| 7 | INSERT SELECT | test_07_insert_select_write_violation_and_read / test_insert_select_write_and_read |
| 8 | 多表写入 | test_08_multi_table_write / test_multi_table_update |
| 9 | MyBatis 动态条件 | test_09_dynamic_condition_still_identified |
| 10 | 动态表名 UNKNOWN | test_10_dynamic_table_unknown_not_pass / test_full_dynamic_table_flagged |
| 11 | include 解析 | test_11_include_resolved |
| 12 | 未解析 include | test_12_unresolved_include_not_silent |
| 13 | namespace 冲突 | test_13_namespace_conflict |
| 14 | Mapper 路径不存在 | test_14_mapper_root_missing |
| 15 | 未知表所有者 | test_15_unknown_table_owner_unknown |
| 16 | 重复 owned_tables | test_16_duplicate_owned_tables |
| 17 | 历史例外 | test_17_active_exception_existing |
| 18 | 过期例外 | test_18_expired_exception_block |
| 19 | 零扫描 BLOCKED | test_19_zero_scan_blocked |
| 20 | 多级 Maven 识别 | test_20_multilevel_maven |

补充：SqlExtractionTests（13 单元，含 REPLACE/MERGE/schema-qualified/backtick/参数非动态）、FixtureC mixed_vue_ignored_java_scanned、ProtocolTests（SKIPPED/finding 11 字段/summary 9 字段/工件身份/大输出标记）、GateIntegrationTests（4，见 §6）。

**Suite green**：`python3 .aegis/tests/test_mapper_check.py` → `Ran 43 tests … OK`。
**无回归**：test_arch_check.py 48 OK、test_project_config.py 80 OK（合计 171 绿）。

## 6. Gate 联动验证（§10，不修改 gate-check.py）

**冻结契约**（gate-check.py:104 `classify_gate`）：`run_checker` 将 exit≠0 映射为 `status FAIL`（:33），`classify_gate` 在检查输出文本**之前**先判 FAIL（:130）。mapper 文本分支只产出 REVIEW（:148-153），无 BLOCK 分支。因此 mapper 硬违规经退出码 → **FAIL（阻断、非 PASS 等价）**。

**ad-hoc 验证**（真实 mapper 子进程输出 → 冻结 `classify_gate`，独立于 suite）：

| 场景 | exit | gate | 结论 |
|---|---|---|---|
| 合规 SQL | 0 | PASS | ✓ |
| 新跨模块 READ | 0 | REVIEW | ✓ |
| 新跨模块 WRITE | 4 | FAIL | ✓ 非 PASS（阻断） |
| 过期例外 | 4 | FAIL | ✓ 非 PASS（阻断） |
| UNKNOWN | 3 | FAIL | ✓ 不得 PASS |
| BLOCKED 零扫描 | 2 | FAIL | ✓ 不得 PASS |
| Profile 未启用 | 0 | PASS(SKIPPED) | ✓ |

- **>5000 字符截断**：80 条 READ 输出 25061 字符，`CROSS_MODULE` 分类标记位于前 5000 字符内（早发），gate 仍判 REVIEW，关键分类不丢失。
- **baseline 消费**：`baseline-check.normalize_arch_findings` 正常读取 mapper findings → 稳定 edge（`ARCH-003:core:biz`，含 rule/source/target/classification）。
- 上述已固化为 `GateIntegrationTests`（test_gate_classification_matrix / test_unknown_and_blocked_never_pass / test_baseline_consumes_mapper_findings / test_large_read_marker_survives_gate_truncation），suite 与 ad-hoc 双重覆盖。

> 说明：任务卡 §7「建议」WRITE/过期 → BLOCK；冻结 Gate 实际映射为 FAIL（§7「具体动作以现有 Gate 协议为准，不修改 Gate」）。FAIL 在 `compute_overall` 中同样阻断提交，满足「不得 PASS」。未为迎合建议而改 Gate。

## 7. Git Commit

```
feat(aegis): make mapper checker project-aware
branch: feature/aegis-v1.1-project-aware-governance
parent: 10b6ea8 (P2-A)
```

仅暂存本次改动文件（`git add` 显式列举，禁止 `git add .`）：
- `.aegis/scripts/mapper-check.py`（+931 / −414，draft → 1.1.0-p2b）
- `.aegis/tests/test_mapper_check.py`（新增，43 测试，fixtures 内联临时目录）
- `docs/aegis-v1.1-p2b-task-context.md`（MEDIUM Task Context）
- `docs/aegis-v1.1-p2b-mapper-checker-report.md`（本报告）

未触碰：main、aegis-v1.0.0 Tag、P1/P1.1/P1.1.1/P2-A 历史提交；未合并 main、未推送、未建 Tag。其他会话的未跟踪文档（phase0-assessment / roadmap）未纳入暂存。提交哈希见 `git log -1`。

## 8. 未解决问题

1. **MERGE 方言深度**：标准 INTO/USING 已覆盖；方言特有嵌套（Oracle WHEN MATCHED 子查询）按通用 token 规则尽力识别，不确定落 UNKNOWN。如需精确方言支持，需后续按数据库 profile 扩展（不在 P2-B 范围）。
2. **schema-qualified 所有权**：`_norm_table` 取 bare 表名匹配 `owned_tables`，跨 schema 同名表视为同一所有权键。若未来需 schema 级隔离，需最小 Schema 扩展（先提案，不擅自扩大）。
3. **Gate WRITE→FAIL 而非 BLOCK**：冻结 Gate 无 mapper BLOCK 分支，硬违规以 FAIL 阻断。若治理要求语义级 BLOCK，需另立任务修改 Gate（P2-B 禁止）。
4. **工件仅在 COMPLETED/UNKNOWN 写出**：与冻结 arch-check 一致；BLOCKED/SKIPPED 经 stdout+退出码传达，baseline 不消费其工件。已对齐冻结契约，非缺陷。

## 9. 执行范围合规（§11）

仅修改 mapper-check.py + Mapper 专项测试 + 内联 fixtures + P2-B 文档。**未修改** schema / Loader / Validator / Models / arch-check / health-check / asset-check / baseline-check / gate-check / Git Hook / CI / 37 条治理规则。无需修改公共接口（复用而非改动冻结 helper）。

**完成，停止等待用户验收。未进入 P2-C。**