# AEGIS v1.1 — Batch B4 交付报告
## Mapper Shared Infrastructure & SQL Semantic Classification

- **task_id**: `aegis-v11-b4-mapper-semantic`
- **执行角色**: Hermes Senior Engineer
- **风险档**: MEDIUM（Mapper 行为变更 + 加性 Schema + SQL 解析；git 易回滚；无资金/权限/状态机硬触发）
- **分支**: `feature/aegis-v1.1-workflow-readiness`
- **基础提交**: `cf3cc1c`（B3 报告；执行前 fetch github 核实 HEAD，ahead/behind 0/0，未回退）
- **Task Context**: `docs/aegis-v1.1-b4-task-context.md`
- **Schema/SQL 决策**: `.aegis/governance/adr/ADR-0003-b4-mapper-semantic.md`（Accepted）
- **状态**: 实现完成，全部验证通过；**停止，交 ChatGPT 独立验收；不自动进入 B5**。

---

## 1. 修复前复现（真实缺陷坐实）

探针 `~/.hermes/cache/scratch/b4-repro.py` / `b4-field-hunt.py`（真实 mapper-check 模块 + 真实预算/资产 mapper SQL）：

| 缺陷 | 修复前实测 |
|---|---|
| B4-A 共享基础表误报 | `biz -> system.sys_user` / `sys_dept` READ → `CROSS_MODULE_READ`（共享基础设施被当跨模块违规） |
| B4-B 系统表噪声 | `information_schema.tables` / `dual` → `UNKNOWN`（无业务 owner），repro fixture unknown_count=2 |
| B4-C 字段名误判表名 | **637 个列名形态 READ 引用**（`java_type`/`query_type`/`update_time`/`column_id`…）横跨 200 真实 mapper 文件 → UNKNOWN 噪声 |

**根因（B4-C）**：`_flatten` 展平 MyBatis `<set>`/`<where>`/`<trim>` 时只拼接文本、**丢弃标签 prefix/suffix**。
`UPDATE t <set>col=#{v},…</set>` 展平成 `UPDATE t col=? , …`（**SET 关键字丢失**）；
`_collect_table_scope` 仅在 `SET` 停，于是把列名当表读。真实 `GenTableColumnMapper.xml#updateGenTableColumn`
（`<set>`+`<if>`）即此形状；budget system 下 30 个 mapper 用 set/trim/where。

---

## 2. Schema / ADR 决策（ADR-0003）

加性可选扩展，`schema_version` 保持 **1**，`unknown_fields_policy: reject` 不变；经泛型
`_materialize_checker_settings`/`apply_defaults`/`Governance.checker_settings` 流通，**Loader/Validator/Model 零代码改**（B3 先例）。

`governance.checker_settings.mapper` 新增（schema :257-282）：
- `shared_read_tables: list<string>`（默认 []）——登记只读共享表。
- `shared_read_modules: list<string>`（默认 []）——授权读共享表的 module_id（须为已声明模块）。
- `system_tables: list<string>`（默认 []）——内置 `information_schema`/`dual` 之外的系统伪表。

**语义决策**：
- D2 共享只读：READ 豁免（`SHARED_READ`），**WRITE 永不绕过所有权**；`shared_read_modules` 非空仅限该些模块、空=全部已声明模块；未声明模块 → `SHARED_READ_MODULE_UNKNOWN` 结构发现；未登记表绝不自动共享。
- D3 系统表：`information_schema` 按 **raw schema 前缀**识别（`_norm_table` 剥 schema），`dual`/配置表按 bare 名；READ → `SYSTEM_READ`，WRITE/未知 → `UNKNOWN`（绝不静默 PASS）。
- D4 schema 隔离**显式**：所有权按 bare 名（schema 无关，config `owned_tables` 为 bare）；`schema.table` 归一到 bare owner，绝不按 schema 猜测；多 schema 同名 dedup 按 bare 名（已文档化+测试）。

---

## 3. SQL 语义分类设计 / 代码变更（`.aegis/scripts/mapper-check.py`，+129/-3）

- **B4-C 根因修复** `_apply_dynamic_tag`（:675）+ `_flatten` else 分支（:773）：恢复 MyBatis 词缀——
  `<set>`→`SET`（去尾逗号）、`<where>`→`WHERE`（去首 AND/OR）、`<trim>`→prefix/suffix/prefixOverrides/suffixOverrides、`<foreach>`→open/close；空体不贡献关键字。include 解析/unresolved 跟踪不变。
- **B4-C 纵深防御** `_at_assignment`（:442）+ `_collect_table_scope`（:466）：在赋值边界（`col =`/`alias.col =`）停，即便 SET 真丢失也不把列名当表；写目标不可定 → UNKNOWN（不降级 READ/PASS）。
- **B4-B** `_is_system_ref`（:911）：raw `information_schema` 前缀 + bare 系统表集。
- **B4-A/B 分类集成** scan_project：读取 mapper 设置 + 校验 `shared_read_modules`（:984）；引用循环在 owner 查找前插入 `SYSTEM_READ`/`SHARED_READ` 分支（:1188），WRITE 系统表 → UNKNOWN。
- 新分类 `SHARED_READ`/`SYSTEM_READ` 为 compliant 类（计 compliant_count，**不发 gate token**）；UNKNOWN 带明确 reason；冻结 fail-closed exit 不变。
- CTE/JOIN/子查询/UNION/INSERT-SELECT/多表 UPDATE/DELETE/REPLACE/MERGE/别名/动态 `${table}`/include 既有支持经电池验证保留。

**禁改件零触碰**：`gate-check.py`、`arch-check.py`（所有权助手复用 EQ-05）、`baseline-check.py`、`adapters.py`、`identity.py`(afid1)、`health-check.py`（`git diff --name-only` 佐证）。无 RuoYi/业务硬编码（共享/系统表配置驱动，内置仅通用 SQL 系统对象）。

---

## 4. 测试证据

### 新增 Fixture（`TestB4MapperSemantic`，19 测试，真实子进程）
shared read 正常查询 / shared read 写入阻断 / shared_read_modules 限制 / 未知模块结构发现 / 非共享表越权不掩盖 /
information_schema 读 / dual 读 / 系统表写不静默 PASS / system_tables 可配 /
字段名 `<set>` 不误判 / 字段名 `<trim>` 不误判 / SET-less UPDATE UNKNOWN 非字段表 / `<where>` 去首 AND /
SQL 形状电池（CTE/JOIN/UNION/INSERT-SELECT/多表 UPDATE/DELETE/REPLACE/MERGE）/ 动态表 UNKNOWN（即便配共享）/
多 schema 同名归一 bare owner / 多 Checker gate 消费（shared→PASS、跨模块写→非 PASS、跨模块读→REVIEW）。

### Canonical（独立裸命令）
```
cd /Users/lianyu_1/GHXXB/aegis/.aegis && python3 -m unittest discover -s tests -t .
→ Ran 827 tests in 41.945s
→ OK (skipped=6)        # 808（B3 后）+ 19 新增；原有 103 Mapper 测试全保留；exit 0
```

### 独立 Ad-hoc（OS temp + hermes-verify- 前缀，真实 mapper-check 子进程 + 真实冻结 gate，跑完清理）
`/private/var/folders/rz/.../T/hermes-verify-b4-adhoc.py`，16 项全 PASS：
```
HERMES_VERIFY_BASELINE_LIFECYCLE=PASS
ADHOC_EXIT=0
CLEANED / ADHOC_REMOVED
```

---

## 5. 双仓只读 A/B（DERIVED-B4，非正式配置回归）

探针 `~/.hermes/cache/scratch/b4-ab-scan.py`；OLD=`git HEAD` mapper-check，NEW=工作树；
**进程内 `scan_project(cfg)` 只读捕获 report，从不调 `write_artifact`**。派生配置置 OS temp 标记 `DERIVED-B4`，
单模块口径（真实 RuoYi 拓扑为单模块 ruoyi-system），`owned_tables` 由 NEW 解析器从真实 mapper SQL 采集
（budget 50 / zichan 207），配 `shared_read_tables: [sys_user, sys_dept, sys_dict_data, sys_config]`。
结果存 `~/.hermes/cache/scratch/b4-ab-results.json`。

| 指标 | budget OLD | budget NEW | zichan OLD | zichan NEW |
|---|---|---|---|---|
| **unknown_count** | **432** | **1** | **2512** | **1** |
| compliant_count | 641 | 641 | 1914 | 1914 |
| shared_read | 0 | 69 | 0 | 165 |
| system_read | 0 | 4 | 0 | 5 |
| CROSS_MODULE_READ | 0 | 0 | 0 | 0 |
| CROSS_MODULE_WRITE | 0 | 0 | 0 | 0 |
| scanned / parsed / failed | 47/47/0 | 47/47/0 | 153/153/0 | 153/153/0 |
| SQL 解析成功率 | 100% | 100% | 100% | 100% |
| execution_status | COMPLETED | COMPLETED | COMPLETED | COMPLETED |
| gate exit | 3 | 3 | 3 | 3 |
| 耗时 (ms) | 145.6 | 86.7 | 537.7 | 318.5 |

**解读**：
- UNKNOWN 噪声 **budget 432→1（−431）、zichan 2512→1（−2511）**——字段名误判修复 + 系统表识别消除几乎全部噪声；compliant 不变（真实所有权访问不受影响）。
- CROSS_MODULE_READ/WRITE 双仓均 0：真实 RuoYi 为**单模块拓扑**（ruoyi-system 承载全部 mapper），无跨模块；共享只读跨模块豁免由中性 Fixture/ad-hoc 演示（多模块 system/biz/common）。
- gate exit 仍 3：各剩 1 条**真实** UNKNOWN（见 §6），fail-closed 未放宽。
- **只读核实**：`write_artifact` 仅在 `main()` 调用，`scan_project` 不写；`artifact_preexisting_untouched=true`（前后存在性一致），业务仓未写入。

---

## 6. UNKNOWN 分类（残留）

双仓各剩 **1 条** UNKNOWN，均为：
```
ruoyi-generator/.../GenTableMapper.xml:174 sql_id=createTable
:: dynamic SQL (${...}) prevents table identification
```
即代码生成器以动态 `${tableName}` 建表的 DDL——**真实动态表，静态不可识别**，正确保留 UNKNOWN（fail-closed，绝不降级 PASS）。非噪声，非本轮可消除（消除需猜测动态表名，违反卡片）。

---

## 7. 架构约束核验

| 约束 | 状态 |
|---|---|
| 不硬编码 RuoYi / 不针对业务项目特例 | ✓ 共享/系统表配置驱动；内置仅 information_schema/dual |
| 不修改 afid1 / Finding Lifecycle / gate-check / arch-check / baseline / health | ✓ diff 仅 3 文件 |
| 共享表只读；写入仍正常所有权校验 | ✓ test_shared_read_write_still_blocked（rc 4） |
| shared_read_modules 明确模块语义 | ✓ 校验已声明模块，未知 → 结构发现 |
| 未登记表不自动共享 | ✓ test_non_shared_table_cross_module_not_masked |
| 表名规范化 + schema 隔离明确 | ✓ _norm_table bare；ADR D4 文档化 + 多 schema 测试 |
| 共享规则可解释可测试 | ✓ SHARED_READ evidence + 19 测试 |
| 不全局白名单掩盖跨模块写入 | ✓ WRITE 永不豁免 |
| 系统表写/未知/不偏方不静默 PASS | ✓ test_system_write_not_silent_pass（rc 3） |
| 解析失败不降级 PASS | ✓ SET-less/动态 → UNKNOWN fail-closed |
| Schema 扩展先 ADR + 同步 | ✓ ADR-0003；泛型接线零代码改 |
| 保留原有全部 Mapper 测试 | ✓ 103 全保留 |

---

## 8. 遗留问题

- **DERIVED-B4 非正式配置回归**：两仓正式 `aegis-project.yaml` 未建（B2/B3 遗留），A/B 用派生单模块配置，明确标记，不冒充正式回归。
- **单模块拓扑限制**：真实 RuoYi 单模块，跨模块共享只读豁免无法在真实仓体现，由中性多模块 Fixture 演示；正式多模块归属配置留待项目侧。
- **残留动态 DDL UNKNOWN**：GenTableMapper#createTable 动态 `${}` 建表，静态不可识别，正确 fail-closed（非缺陷）。
- **EQ-07 信号**：`_apply_dynamic_tag` 新增 ~48 LOC 独立助手（内聚，命名真实能力）；scan_project 引用循环增长但分类分支清晰；103+19 测试全绿。

---

## 9. Git

- 代码提交：`feat(aegis): support shared mapper infrastructure`
- 独立报告提交：`docs(aegis): B4 mapper semantic delivery report`
- 推送当前功能分支；**不 amend、不修改 main、不合并、不建 Tag**。他会话 `.aegis/.aegis/` 保留不提交。

## 10. 后续

完成后**停止**，交 ChatGPT 独立验收。**禁止自动进入 B5**。
