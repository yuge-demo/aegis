# AEGIS v1.1 — P2-B.1 交付报告
## Mapper Detection Completeness & SQL Target Accuracy

```yaml
task_id: aegis-v1.1-p2b1-mapper-completeness
agent: hermes
risk_tier: medium
base_commit: 0b578ec          # P2-B，保留不 amend
branch: feature/aegis-v1.1-project-aware-governance
status: DONE — 等待用户验收（未进入 P2-C）
```

## 1. 目标与范围
修复 Mapper Checker 四个已复现的静默放行漏洞（F-32~F-35），**冻结** Gate/Schema/Loader/Models/其他 Checker。
只改：`.aegis/scripts/mapper-check.py`、`.aegis/tests/test_mapper_check.py`、必要 Fixture、本任务 Context/Report。

## 2. 四缺陷修复对照

| 缺陷 | 修复前（base 0b578ec 实测） | 修复后 | 实现 |
|---|---|---|---|
| **F-32** 必需 root 缺失仍 PASS | rc=0 COMPLETED，仅记 structure | 任一必需 root 缺失 → **BLOCKED(rc2)**；部分目录正常不掩盖缺失 | scan_project 收集阶段区分必需/可选，`required_missing` 非空即 BLOCKED |
| **F-33** 未归属 Mapper XML 漏扫 | stray 跨模块 WRITE 完全不可见，rc=0 | 资源范围候选发现 → **MAPPER_UNASSIGNED BLOCKED(rc2)** | `_discover_resource_mappers`（Maven src/main/resources，排除 target/build/test）+ `_is_mapper_xml`（root==mapper 才认定） |
| **F-34** 循环 include 吞 SQL | depth>20 return "" → SQL 消失，COMPLIANT | **INCLUDE_CYCLE / INCLUDE_DEPTH_EXCEEDED → UNKNOWN(rc3)**，绝不返回空串 | `_flatten` 增 namespace+refid 调用栈 + 深度上限，异常置 `${...}` 动态标记 |
| **F-35** 多表 UPDATE/DELETE 别名误判 | `SET b.status`→{CORE:WRITE,BIZ:READ}；`DELETE b`→{B:WRITE} | SET 目标别名→真实表 WRITE，其余 READ；DELETE 目标别名列表→WRITE；不确定→UNKNOWN | `_read_table_alias`/`_collect_table_scope`/`_parse_update`/`_parse_delete`，复用既有 tokenizer |

### F-35 修复后语义实测（10 例全 OK）
- `UPDATE app_core a JOIN app_biz b … SET b.status=1` → CORE:READ / BIZ:WRITE
- `SET a.x=1, b.y=2` → CORE:WRITE / BIZ:WRITE
- `SET a.x=b.y` → A:WRITE / B:READ
- `DELETE b FROM app_core a JOIN app_biz b …` → BIZ:WRITE / CORE:READ
- `DELETE a,b FROM …` → 双 WRITE
- `DELETE FROM app_a WHERE id=1` → A:WRITE
- 反引号 + schema `` `app_core` a JOIN `biz`.`app_biz` b … SET b.x=1 `` → CORE:READ / BIZ:WRITE
- 未知别名 `SET z.x=1`（z 不在 scope）→ dynamic=True → UNKNOWN（不降级 READ）

## 3. 最小必要方案（不擅自扩 Schema）
- **F-32 可选目录**：`Module.mapper_roots` 为 `Tuple[Path]`（models.py:110），schema 冻结无 optional 标志。采用 checker 侧约定——路径尾部 `?` 标记可选（缺失 → `MAPPER_ROOT_OPTIONAL_MISSING` WARN，不阻断）；其余声明 root 一律必需。schema 级 optional 标志列为未来提案。
- **F-33 发现范围**：复用既有 `module_path` + Maven 约定 `src/main/resources`，无需新增配置字段。namespace 仅作交叉验证（NAMESPACE_CONFLICT），不替代目录所有权；多模块重复匹配 → MODULE_AMBIGUOUS，不随意选首模块。

## 4. 测试（全部临时 Fixture，不依赖 zichan 数据库）
- **原有 43 测试全部保留**，断言不弱化。唯一 fixture 调整：project_b 补建 core/biz 声明 mapper 目录（F-32 使声明 root 必需后，原隐式容忍缺失不再成立）。
- **新增 31 测试**：
  - F-32 ×5：单 root 缺失 / 多 root 之一缺失 / 全缺失 / 可选缺失不阻断 / MyBatis 未启用 SKIPPED。
  - F-33 ×5：未归属阻断 / 普通 XML 不误报 / 多模块归属冲突 / namespace 与目录冲突 / 已配置正常识别。
  - F-34 ×5：直接循环 / 间接循环 / 深度超限 / 合法嵌套 / 合法共享 fragment。
  - F-35 ×10：UPDATE 左表/JOIN 表/多表写、DELETE 单/多目标别名、schema-qualified+反引号、未知别名 UNKNOWN（unit + 真实子进程 integration）。
  - Gate 联动 ×6：ROOT_MISSING / UNASSIGNED / INCLUDE_CYCLE / 多表 UPDATE / 多表 DELETE / >5000 截断，经冻结 classify_gate 均非 PASS。

## 5. 验证证据（suite green 与 ad-hoc 分别举证）

| 项 | 结果 |
|---|---|
| Mapper 全量 | **74/74 OK** |
| Architecture 回归 | **48/48 OK** |
| Config 回归 | **80/80 OK** |
| Gate test（10 故障注入） | 9/10（S6 health 分类 FAIL，**基线既有**） |
| Gate CI（7 checker） | OVERALL FAIL（**基线既有**） |
| 独立 ad-hoc（真实子进程→冻结 gate/baseline） | **11/11 ALL_PASS** |

**基线对照实证**（git stash 还原 base 两文件→实测→pop 恢复）：base mapper scan exit=2 `config file not found`、base gate test S6 FAIL 9/10、base gate ci mapper FAIL/OVERALL FAIL，与修复后**逐字一致**。本仓库为治理工具仓，无 `aegis-project.yaml`，mapper 在配置加载阶段即 BLOCKED，新逻辑未执行 → Gate test/CI 的 FAIL **非 P2-B.1 引入**。

**ad-hoc 11 项**：compliant→PASS、new_READ→REVIEW、new_WRITE→FAIL(rc4)、ROOT_MISSING→非PASS(rc2)、UNASSIGNED→非PASS(rc2)、INCLUDE_CYCLE→UNKNOWN 非PASS(rc3)、多表 UPDATE→BIZ WRITE/ARCH_003_VIOLATION(rc4)、多表 DELETE→BIZ WRITE(rc4)、>5000(len19111) 关键分类保留于 out[:5000]、baseline→`ARCH-003:core:biz`、SKIPPED→PASS。

## 6. Gate 联动（不改 gate-check.py）
遵循冻结退出码协议：COMPLETED 无违规=0 / 新 WRITE·过期=4 / UNKNOWN=3 / BLOCKED=2 / SKIPPED=0。gate `run_checker` exit≠0→FAIL；mapper 无独立 BLOCK 分支，硬违规经 FAIL 实现非 PASS 阻断。新增 MAPPER_ROOT_MISSING / MAPPER_UNASSIGNED / INCLUDE_CYCLE 均导向非零退出，Gate 不放行。

## 7. Diff 与修改范围核验
- tracked 改动仅 `mapper-check.py`(+428/-54) 与 `test_mapper_check.py`(+316)。
- gate-check / baseline-check / arch-check / models / config / schema / 37 规则 / Hook·CI **全未动**。
- `.aegis/state/ci/*` 运行产物已 gitignore，不入库。
- 他会话 `docs/aegis-v1.1-phase0-assessment.md`、`docs/aegis-v1.1-roadmap.md` 保持未跟踪、未清理。

## 8. 诚实自评 / 遗留
- F-33 候选范围限 Maven `src/main/resources`；非 Maven 布局或 resources 外的未归属 Mapper 不在发现范围（未扩 schema 的取舍）。
- mapper-check.py 增至 1270 LOC，scan_project 偏大（EQ-07 信号）；helper 已按职责拆分，提取 scan 子函数留待后续。
- 可选目录 `?` 约定为 checker 侧最小方案，schema 级 optional 为未来提案。

## 9. Git
独立提交 `fix(aegis): close mapper detection gaps`，只显式暂存本任务 4 文件；不 amend 0b578ec、不合并 main、不推送、不创建 Tag。**完成后停止，等待用户验收，禁止进入 P2-C。**