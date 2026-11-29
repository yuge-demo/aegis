# AEGIS v1.1 — Batch B1：真实项目 Finding 身份碰撞审计与修复报告

- 执行角色：Hermes Senior Engineer
- 任务性质：真实项目适配审计 + 必要修复
- 目标仓库：`/Users/lianyu_1/GHXXB/aegis`
- 分支：`feature/aegis-v1.1-workflow-readiness`
- **Base Commit：`5ad0b9f5a81040675bb8a89e5085694795eb2659`**
- 修复 Commit：见 §11（独立 commit，不 amend、不动 main、不建 Tag、不合并）
- 结论速览：**F1/F2/F3/F4 四类语义锚点碰撞已在适配层修复并经合成 Fixture、真实 CLI Ad-hoc、真实双仓只读 A/B 扫描三重验证；Canonical 769 全绿（含 28 个新增 B1 测试），历史 afid1 基线零回归。真实双仓剩余碰撞经逐组定性，全部为「checker 无法解析表名」与「seed 语句截断」两类适配层不可解问题，按设计保留 AMBIGUOUS，列为遗留问题（§12），不在本批次 F1–F4 范围内。未声称历史 88 组被原样复现或清零。**

---

## 1. 执行前保护（Git 纪律）

```
git status --short --branch
## feature/aegis-v1.1-workflow-readiness...github/feature/aegis-v1.1-workflow-readiness
 M .aegis/core/finding/adapters.py        ← 本会话唯一 tracked 改动
?? .aegis/.aegis/                          ← CI 运行时状态 JSON，不入库
?? .aegis/tests/test_finding_collision_b1.py  ← 本会话新增测试
```

- 位于指定分支 `feature/aegis-v1.1-workflow-readiness`，tracking `github/同名分支`。
- 工作区无其他任务的未提交修改；`.aegis/.aegis/` 为 phase5 CI 生成态，按既定约定不入库。
- 全程未修改 main、未修改 Release Tag、未 amend 历史提交、未推送 main、未合并。
- 真实业务仓（budget-server / zichan-0324）**只读**：扫描配置写在 scratch，未向业务仓写入任何文件。

## 2. 修复前复现结果（Phase 1，只读）

用当前代码、按真实 checker 发射形状构造 Fixture（`asset-check.check_ddl_idempotency` /
`check_seed_idempotency`、`arch-check.scan_mapper_xmls` / `identify_modules`），修复前实测：

| Fixture | 场景 | 修复前结果 |
|---|---|---|
| F1 | 同一 SQL 文件两张不同表缺 `IF NOT EXISTS` | **IDENTITY_COLLISION**（2 成员，降级 AMBIGUOUS，finding_id=None） |
| F2 | 同一 Mapper XML 多条 SQL 访问同一跨模块表 | **IDENTITY_COLLISION**（2 成员，AMBIGUOUS，finding_id=None） |
| F3 | 两个模块同时 `MODULE_EMPTY` | **IDENTITY_COLLISION**（2 成员，AMBIGUOUS，finding_id=None） |
| F4 | 两个模块同时 `UNDECLARED_MAVEN_MODULE` | **IDENTITY_COLLISION**（2 成员，AMBIGUOUS，finding_id=None） |
| F5 | 跨 Checker 同一语义锚点（arch vs mapper） | `disjoint=True`（身份空间本就隔离，无缺陷） |
| SEED 回归 | 同文件两条不同 seed 语句 | 2 条正确区分（无缺陷，作为兼容基准） |

修复前 Canonical：`Ran 741 tests in 35.544s` / `OK (skipped=6)`，exit 0
（证据：`~/.hermes/cache/scratch/b1-prefix-canonical.log`）。

## 3. 缺陷根因（源码级）

身份算法 `identity.py` 本身正确（Identity 与 Evidence Digest 已分离，`afid1:` 仅对
EXACT/DERIVED 赋值，碰撞降级 AMBIGUOUS）。缺陷全部在 `adapters.py` 的**语义锚点构造**：

1. **F1 — Asset DDL 锚点缺 table**（`adapt_asset` seed/DDL 分支）
   原锚点 `{issue, statement}`。DDL 幂等性问题按 `CREATE TABLE` 逐表发射，携带稳定
   `table` 但**无 statement**（`asset-check.py:647-672`）。同文件多表 → 锚点退化为
   `{issue}` → 多表共用一个 logical_key → 碰撞。
2. **F2 — Arch XML 跨模块依赖过度发射**（`adapt_arch` findings 循环）
   `arch-check.scan_mapper_xmls`（`:578-632`）对每条 SQL 表引用正则
   `(?:INSERT\s+INTO|UPDATE|DELETE\s+FROM|FROM|JOIN)\s+(\w+)` **逐条发射** finding，
   无 `sql_id`。同一跨模块依赖被 N 条 SQL 实现 → N 个同 logical_key 草稿 → 碰撞。
   语义上这是**一个依赖被观测 N 次**，不是 N 个独立违规。
3. **F3/F4 — Arch Structure 锚点缺 module_id/detail**（`adapt_arch` structure 分支）
   原锚点仅 `{code}`。`MODULE_EMPTY` / `UNDECLARED_MAVEN_MODULE` 只携带
   `{code, severity, detail}`（`arch-check.py:727-729` / `:258-260`），区分主体的模块名
   只在 `detail` 散文里。两模块同 code → 锚点相同 → 碰撞。
4. **其他 Adapter 审计**：mapper / health 适配器的锚点均含稳定语义对象
   （mapper 含 `sql_id`/`table`/`operation`，health 含结构化主体），未发现同型缺陷；
   F5 跨 checker 身份空间隔离正确。Java 依赖边保持 per-edge 身份（同键不同证据仍碰撞，
   符合 §9-G 既有语义，未改动）。

## 4. 修复设计（Phase 2，满足全部 9 条约束）

| 约束 | 落实 |
|---|---|
| 1 Identity/Evidence 分离 | 不改 `identity.py`/`evidence.py`；afid1 仍由 logical_key 决定，证据摘要独立 |
| 2 行号非唯一身份依据 | 新锚点均不含 line；line 仅入 evidence/occurrences |
| 3 整文件 Hash 非无条件兜底 | 未引入任何整文件 hash 兜底 |
| 4 不用随机数/时间戳 | 聚合代表元取「canonical raw 最小者」，occurrences 排序，完全确定性 |
| 5 跨扫描 afid1 稳定 | 锚点用稳定语义字段（table/detail/code），跨扫描/行号变化/无关编辑稳定（测试证实） |
| 6 不同语义不碰撞 | F1 加 table、F3/F4 加 module_id+detail、F2 聚合，消除同键 |
| 7 不可确认保留 AMBIGUOUS | 无 statement/table 的 DDL 仍 AMBIGUOUS；真正同键不同证据仍碰撞降级 |
| 8 afid1 算法不得无说明改变 | `IDENTITY_VERSION="aegis-finding-id/1"` 与算法零改动 |
| 9 兼容历史 Baseline/Finding | seed 锚点保持 `{issue, statement}` 不变 → 历史 seed afid1 不变；单条 XML 字节级透传 |

**F1**：锚点改 `{issue, statement, table}`（经 `_drop_none`）。DDL 得 `{issue, table}`
消除多表碰撞；Seed 仍 `{issue, statement}`（无 table）→ **历史 seed afid1 不变**。
`target_entity=table`，evidence 增 table。

**F2（聚合策略，任务卡明确允许）**：XML_SQL_DEPENDENCY 草稿按 `canonical_json(logical_key)`
分组，多成员合并为 1 个 Finding（afid1 不变），全部 occurrence 的
line/detail/operation/classification/raw 保留于 evidence `sql_occurrences`，重算
evidence_digest/status。代表元 = canonical raw 最小者，occurrences 排序 → 确定性、
顺序无关。单成员组字节级原样透传。**Java 依赖边不聚合**（保留 per-edge 碰撞语义）。
未采用 `sql_id` 作锚点：XML finding 无 sql_id，且改名/移动会破坏稳定性。

**F3/F4**：锚点改 `{code, module_id, detail}`。`_structure_module_id` 仅从两条冻结
checker 散文格式解析模块名（`MODULE_EMPTY`: `^java module (\S+) has no`；
`UNDECLARED_MAVEN_MODULE`: `^Maven leaf (\S+) \(`）；未知 code 仍靠 `detail`
（checker 生成的稳定散文）区分，不静默碰撞。`module_id` 同时入 logical_key。
F-53 路径不可确认仍降 UNKNOWN（保留）。

## 5. 修改文件

| 文件 | 改动 |
|---|---|
| `.aegis/core/finding/adapters.py` | +111 / −15。导入增 `re`/`dataclasses.replace`/`Mapping`/`thaw`/`canonical_json`；新增 `_STRUCT_MODULE_RE`/`_structure_module_id`/`_aggregate_xml_dependencies`；`adapt_arch` XML 聚合 + structure 锚点；`adapt_asset` seed/DDL 锚点加 table；`_ASSET_SEED_MAPPED` 加 `"table"` |
| `.aegis/tests/test_finding_collision_b1.py` | 新增，337 行，28 个测试 |

**未改动**：`identity.py` / `normalizer.py` / `model.py` / `evidence.py` / 任何 checker /
Baseline 生命周期 / Gate。

## 6. 新增测试（28 个，`tests/test_finding_collision_b1.py`）

- F1 DDL 多表：区分/无碰撞、table 为主体且 line 不入锚点、行号变化稳定、无关编辑稳定、
  跨扫描稳定、project_id 隔离、真正不可区分降级 AMBIGUOUS（7）
- Seed 历史兼容：afid1 == 历史公式、锚点无 table、两条语句仍区分（3）
- F2 XML 聚合：聚合为 1、保留全部 raw、不同表区分、不同 operation 区分、顺序无关、
  行号变化稳定、单条字节级透传、Java 重复仍碰撞（8）
- F3/F4 Structure：MODULE_EMPTY 双模块区分+module_id、UNDECLARED 双模块区分+module_id、
  其他 code 靠 detail 区分、跨扫描稳定、project_id 隔离、同模块同 detail 去重非碰撞（6）
- F5 跨 checker 隔离 + 历史依赖 afid1 锁定 + IDENTITY_VERSION 不变 + Identity/Evidence 分离（4）

## 7. 历史 ID 兼容结果

- `test_f58_id_matches_94f840a_baseline` 等历史 afid1 断言**修复后仍全绿**。
- 依赖 fixture 首条（project_id=`fixture-project`）仍为
  `afid1:5c469bfb04b32af23602118b432db571d4cfe122182bd5fbf730113b8207e5bf`（新增测试锁定）。
- seed 锚点未变 → 历史 seed afid1 不变（新增测试用 `build_logical_key` 历史公式逐字比对）。
- `IDENTITY_VERSION` 保持 `aegis-finding-id/1`。

## 8. Canonical 测试

命令：`cd .aegis && python3 -m unittest discover -s tests -t .`（项目 python3 + PyYAML）

| 阶段 | 结果 | 证据 |
|---|---|---|
| 修复前 | `Ran 741 tests in 35.544s` / `OK (skipped=6)` / exit 0 | `b1-prefix-canonical.log` |
| 修复后（旧测试） | `Ran 741 tests in 35.809s` / `OK (skipped=6)` / exit 0 | `b1-postfix-canonical.log` |
| 全量（含 28 新增） | `Ran 769 tests in 36.792s` / `OK (skipped=6)` / exit 0 | `b1-full-canonical.log` |

零回归。日志目录：`~/.hermes/cache/scratch/`。

## 9. Ad-hoc 测试（独立门禁，真实子进程）

OS 临时目录 `hermes-verify-` 前缀脚本，驱动**真实** `arch-check.py` / `asset-check.py`
CLI 子进程扫描一个真实临时多模块 Maven 项目（core/biz/common + 未声明 extra 模块 +
空 empty_mod + 双 INSERT app_biz 的 Mapper + 双 CREATE TABLE 的 SQL），再独立断言 Core API：

```
[F1] real DDL findings=2 distinct_ids=2 asset_collisions=0
[F2] real app_biz XML dependency findings=1 (expect 1 aggregated)
[F3/F4] real structure codes={'MODULE_EMPTY': 1, 'UNDECLARED_MAVEN_MODULE': 1, 'EXCEPTIONS_FILE_MISSING': 1} arch_collisions=0
[stability] cross-scan arch ids equal=True
HERMES_VERIFY_B1_FINDING_COLLISION=PASS
```

脚本跑完已删除。注：本批次无既有 tracker 标签，采用聚焦标签
`HERMES_VERIFY_B1_FINDING_COLLISION`；此为 Ad-hoc 验证，不等同于套件绿。

## 10. 真实项目扫描结果（只读 A/B，诚实标注）

两仓源码可用，执行了真实只读扫描。**两仓均无 AEGIS 扫描配置**（仅空
`project-contract.yaml` 模板，`modules: []`），故用**派生配置**（按真实 RuoYi Maven
模块声明，`owned_tables: []`）扫描；派生配置 ≠ 历史配置，结果为本版本重扫值，
**不得当作历史 88 组**。checker 拒绝绝对 root，配置 root 用相对路径，业务仓零写入。

A/B：同一真实工件分别用**基线版 adapters**（隔离包副本，工作区不动）与**当前修复版**归一化。

| 仓库 | checker | OLD 碰撞组 | NEW 碰撞组 | NEW findings | 说明 |
|---|---|---|---|---|---|
| budget-server | asset | 10 | 10 | 466（DDL 261） | 6 DDL 组表名均为 `(unknown)` + 4 seed 截断 |
| budget-server | arch | 0 | 0 | 844 | 派生配置 owned_tables 空，未发射 XML 跨模块（历史 Arch 3 需归属配置） |
| zichan-0324 | asset | 72 | 67 | 1495（DDL 85） | **消除 5 个可解析表名 DDL 组**；剩 1 DDL `(unknown)` + 66 seed 截断 |
| zichan-0324 | arch | 1 | 0 | 2556 | **历史 Arch 1 组消除**（F3/F4/XML 修复生效） |

按类型分组（OLD→NEW）证据 `b1-oldnew-compare.out`：
- budget asset：DDL `table=None`(旧锚点无 table) 6 → `table=(unknown)` 6；seed 4 → 4。
- zichan asset：DDL 6 → 1（**5 个可解析表名组被 F1 消除**）；seed 66 → 66。

**关键定性（逐组核实，`b1-collision-analysis.out`）**：真实剩余碰撞全部为两类——
1. **DDL `table="(unknown)"`**（budget 6 + zichan 1）：checker 无法从这些备份/复杂方言
   SQL 解析出表名，发射占位符 `(unknown)`。多张不同表同映射到 `(unknown)` → 适配层
   ** genuinely 不可区分**，按约束 7 正确保留碰撞/AMBIGUOUS。非 F1 可解（F1 仅在
   checker 给出真实表名时生效，已在 zichan 实证消除 5 组）。
2. **Seed 语句截断**（budget 4 + zichan 66）：`asset-check.py:625-644` 把 statement
   截断为 `[:120]`，不同长 INSERT 共享前 120 字符 → 同锚点碰撞。适配层只拿到截断串，
   **无法在不改 checker、不破坏历史 seed afid1（约束 9）的前提下区分** → 正确 AMBIGUOUS。

**诚实结论**：未声称「真实双仓回归通过/88 组清零」。F1–F4 修复在真实源码上对**可解部分**
生效（zichan DDL 5 组 + arch 1 组消除）；历史 Asset 碰撞的主体实为 seed 截断与不可解析
表名，属适配层不可解的独立缺陷类，列为遗留问题。历史 budget Arch 3 在派生配置下为 0
（缺 owned_tables 归属），不可原样复现。

## 11. Commit SHA

- 修复 commit：`fix(aegis): eliminate finding identity collisions`
  （`.aegis/core/finding/adapters.py` + `.aegis/tests/test_finding_collision_b1.py`）
- 报告 commit：`docs(aegis): add v1.1 B1 finding collision audit report`（本文件）
- 具体 SHA 见交付摘要与 `git log`（独立 commit，不 amend）。

## 12. 遗留问题（EQ-16 技术债，建议后续批次）

1. **Seed 语句截断碰撞（真实主体，~70 组）**：根因在 checker `statement[:120]`。
   建议 checker 发射完整语句或稳定 `sql_id`/语句序号；适配层随之加稳定区分锚点
   （需配套历史 afid1 迁移说明，约束 8/9）。**本批次不改 checker、不动 seed 历史锚点。**
2. **DDL 不可解析表名 `(unknown)`（~7 组）**：根因在 checker SQL 方言解析能力。
   建议增强 `scan_sql_tables` 对备份/复杂方言的表名提取；适配层对 `(unknown)` 正确
   保留 AMBIGUOUS，不伪造身份。
3. **XML 跨模块真实复现需归属配置**：历史 Arch 组依赖 `owned_tables` 模块归属；
   两仓无扫描配置，派生配置 owned_tables 空无法发射 XML 跨模块 finding。建议为真实
   项目建立权威扫描配置（模块归属 + owned_tables）后再做 XML 维度真实回归。
4. 两仓 `.aegis/project-contract.yaml` 仍为空模板（`project.id: replace-me`），
   真实治理落地需先补全项目契约与扫描配置。

## 13. 范围与停止

- 仅修复真实复现的 F1–F4 适配层缺陷；未修改无关 checker / Baseline 生命周期 / Gate。
- 未因相邻改进（seed 截断、checker 解析）扩大范围，记为遗留问题。
- **完成后停止，不自动进入 B2。** 本报告与终端证据交 ChatGPT 独立验收。

### 证据文件清单（`~/.hermes/cache/scratch/`）
- `b1-prefix-canonical.log` / `b1-postfix-canonical.log` / `b1-full-canonical.log`
- `b1-real-scan-summary.json` / `b1-real-{budget-server,zichan-0324}-{asset,arch}.json`
- `b1-collision-analysis.out` / `b1-oldnew-compare.out`