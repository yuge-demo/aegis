# AEGIS v1.1 — Batch B2 交付报告
# Architecture Logical Module Topology & Multi-Prefix Classification

- 分支：`feature/aegis-v1.1-workflow-readiness`
- Base Commit（执行前 GitHub HEAD）：`127514043dd05997c030bda0b79f691b6a09154a`
- 代码修复 Commit：`09c83189a507dc37ef2f280d13f3fa55cb40b12d` — `feat(aegis): support logical module topology`
- 执行角色：Hermes Senior Engineer
- 状态：完成，停止交 ChatGPT 独立验收；**未进入 B3**。

---

## 1. 修复前复现（真实执行，非推测）

构造最小拓扑：一个物理 Maven 模块 `platform/core`，两个逻辑模块 `svc`/`mapper`，
`source_roots` 不相交（`.../com/example/service` 与 `.../com/example/mapper`），各放一个真实 `.java`。
以修复前 `collect_java_files`（按 `module_path` 最长包含 + 首个命中 `break`）跑真实 `arch-check.py`：

```
execution_status: COMPLETED
owner map: {'SvcA.java': 'svc', 'MapperA.java': 'svc'}   ← MapperA 被误归 svc
MODULE_EMPTY findings: ['java module mapper has no java files under its source roots']
REPRO_DEFECT_PRESENT: True
```

根因：两个逻辑模块共享同一 `module_path`，文件归属命中第一个模块即 `break`，
后续逻辑模块永远拿不到文件 → 误报 `MODULE_EMPTY`。

修复后同一拓扑：

```
owner map: {'SvcA.java': 'svc', 'MapperA.java': 'mapper'}
MODULE_EMPTY findings: []
ambiguities: []
REPRO_DEFECT_PRESENT: False
```

---

## 2. 物理模块与逻辑模块设计

**物理层（Maven）**：`discover_maven` 保持原职——只发现物理结构（aggregator/jar、pom 路径），
作为结构证据，不再决定源码归属。

**逻辑层（配置模块）**：Java 源文件归属改由「最具特异性的已声明 `source_root`」决定：

1. 归属依据 `source_roots`，不再依据 `module_path`（B2-A1）。
2. 同一物理 `module_path` 允许声明多个逻辑模块（B2-A2）。
3. 归属由路径包含关系计算，与配置/遍历顺序无关（B2-A3）。
4. `source_roots` 重叠时确定性优先级 = 最长包含根（路径段边界感知）（B2-A4）。
5. 同等特异性（最长根长度相同）且分属不同模块 → `SOURCE_ROOT_AMBIGUOUS`，
   `execution_status=BLOCKED`、exit 2，文件不获归属，**不静默 PASS**（B2-A5）。
6. 未落在任何已声明 `source_root` 下的文件不收集、不归属最近 Maven 模块（B2-A6）。
7. Maven 物理结构信息与逻辑模块信息各自保留（B2-A7）。
8. Core 无任何 RuoYi/budget/contract 等业务名硬编码（B2-A8，已 grep 核验）。

`collect_java_files` 签名扩展为 `(files, owner, ambiguities)`；全仓唯一调用点
`arch-check.py` `run_check` 已同步，无外部消费者破坏。

---

## 3. Schema 变更（六处同步，无半接线）

新增**加性可选**字段 `modules.items.fields.package_prefixes`（list[string]，default `[]`）。
`schema_version` 保持 `1`。同步链路：

| 层 | 文件 | 变更 |
|---|---|---|
| Schema | `schema/aegis-project.schema.yaml` | `package_prefixes` 可选 list，注释 ADR-0001/并集/冲突规则 |
| Config Model | `core/models.py` | `Module.package_prefixes: Tuple[str,...]`；`effective_package_prefixes` property（单复数显式并集，去重+确定性排序）；`to_dict()` 暴露三者 |
| Loader | `core/loader.py` | 构造 Module 传 `package_prefixes=tuple(mod.get("package_prefixes", []))` |
| Validator | `core/validator.py` | 跨模块相同有效前缀 → `PACKAGE_PREFIX_CONFLICT`（嵌套前缀合法，最长胜出） |
| Errors | `core/errors.py` | 新增 `Code.PACKAGE_PREFIX_CONFLICT` |
| Architecture Checker | `scripts/arch-check.py` | `build_classifier` 用 `effective_package_prefixes`；`PACKAGE_PREFIX_MISSING` 判定改用有效集；归属/歧义见 §2 |
| Config Tests | `tests/test_module_topology_b2.py` | 单/复/并存/冲突/边界/to_dict 全覆盖 |

冻结契约扩展先落 ADR：`.aegis/governance/adr/ADR-0001-b2-module-topology.md`（Status Accepted），
记录加性扩展授权、`schema_version` 不变、并集与冲突兼容策略。

---

## 4. 向后兼容说明

- 单数 `package_prefix` 旧配置零改动仍合法、行为不变（Fixture E + 既有 769 测试全过）。
- `package_prefixes` 纯加性可选；缺省 `[]`，旧配置不触发新字段。
- 单复数并存 → **显式并集**（`effective_package_prefixes`），绝不静默覆盖（Fixture F）。
- 分类器最长段边界匹配：`com.example.service` 不匹配 `com.example.services`（Fixture G）。
- 多前缀映射同一逻辑模块（Fixture D）；跨模块相同前缀明确诊断（Fixture C-config / 真实 budget）。
- gate-check / baseline-check 冻结契约（exit code、`NEW_VIOLATION`/`WRITE` 标记、
  `phase2.1-scan.json` 字段）未变更；BLOCKED/UNKNOWN 不写 artifact 的语义保持。

---

## 5. 测试矩阵

Canonical：`python3 -m unittest discover -s tests -t .` → **Ran 787 tests / OK (skipped=6) / exit 0**
（B1 基线 769 + B2 新增 18，原有全部保留）。

| Fixture | 场景 | 断言 | 结果 |
|---|---|---|---|
| A | 1 物理 path / 2 source_roots / 2 逻辑模块 | 归属正确、无 MODULE_EMPTY、modules_scanned=2 | PASS |
| B | 1 物理 path / 3 业务子域 | 3 模块全扫描、files=3 | PASS |
| C | 2 模块 source_roots 等特异性重叠 | BLOCKED + SOURCE_ROOT_AMBIGUOUS、owner={} | PASS |
| C-nested | 重叠但不同特异性 | 最长根确定性归属、无歧义 | PASS |
| D | 多 package_prefixes 最长段匹配 | 4 前缀同归 svc、嵌套最长胜出 | PASS |
| E | 单数 package_prefix 旧配置 | 兼容、effective=(单数)、COMPLETED | PASS |
| F | 单复数并存 | 并集、配置加载、files_mapped=2 | PASS |
| G | 前缀边界误匹配 | service≠services、mapper≠mappers | PASS |
| H | 未声明源码 | stray 文件不收集/不归属；未声明 Maven 叶不扫描 | PASS |
| I | 同物理模块多逻辑模块均有源码 | 无 MODULE_EMPTY；真实 CLI 子进程一致 | PASS |
| J | 跨模块正常/反向/公共库依赖 | COMPLIANT/NEW_VIOLATION/NEW_VIOLATION 分类正确 | PASS |
| Config | plural-only / 跨模块冲突 / 嵌套合法 / to_dict | PACKAGE_PREFIX_CONFLICT、并集暴露 | PASS |

Ad-hoc（OS tempfile + `hermes-verify-` 前缀 + 真实 `arch-check.py` 子进程，跑完清理）：

```
[PASS] two_logical_no_empty
[PASS] singular_compat
[PASS] overlap_blocked
HERMES_VERIFY_B2_TOPOLOGY=PASS   (exit 0)
```

---

## 6. 真实项目结果（只读扫描，派生配置明确标记 DERIVED-B2，非正式项目配置回归）

派生配置置于 OS temp，`project.root` 以相对路径指向真实仓，**真实仓源码零写入**；
扫描 artifact 落在 temp。`project_id` 均带 `derived-b2-*` 标记。

| 派生配置 | 结果 | modules/files | MODULE_EMPTY | 歧义 |
|---|---|---|---|---|
| zichan mirror（每物理模块一逻辑模块，plural 前缀） | COMPLETED rc0 | 6 / 1116 | 无 | 无 |
| zichan system-split（`ruoyi-system` 拆 service/mapper/domain 三逻辑域，共享 module_path） | COMPLETED rc0 | 8 / 1116 | **无** | 无 |
| budget naive mirror | BLOCKED rc2 | — | — | `PACKAGE_PREFIX_CONFLICT`（正确诊断） |
| budget dedup mirror（前缀按模块去重） | COMPLETED rc0 | 6 / 417 | 无 | 无 |

要点：
- zichan `ruoyi-system`（domain=258/mapper=149/service=368，共 775）拆成 3 个共享 `module_path`
  的逻辑模块后全部正确扫描、零 MODULE_EMPTY——B2 核心缺陷场景在真实源码上确证修复。
- budget naive mirror 触发 `PACKAGE_PREFIX_CONFLICT`：`ruoyi-framework` 与 `ruoyi-system`
  物理上都含 `com.ruoyi.system` 源码，新冲突诊断在真实数据上正确 fail-closed（B2-B7 实证）；
  去重派生配置后 COMPLETED。此为派生探针结果，不代表正式项目配置回归。

---

## 7. Commit SHA 与 Git 纪律

- 代码修复：`09c83189a507dc37ef2f280d13f3fa55cb40b12d` `feat(aegis): support logical module topology`
  （含 ADR-0001 + Schema + Loader + Validator + Model + Errors + Checker + B2 测试）。
- 本报告：独立 docs commit（见下方提交后回读）。
- 不 amend；main 未修改（仍 `39626a0`）；Release Tag 仅 `aegis-v1.0.0` 未动；不合并。
- 他会话未跟踪文件 `.aegis/.aegis/` 保留不动。
- 功能分支推送 github 后回读 ahead/behind 见交付末尾。

---

## 8. 未解决问题 / 范围边界

- 真实双仓扫描使用**派生配置**（DERIVED-B2），非正式项目配置回归；正式 `aegis-project.yaml`
  尚未在双仓建立，留待后续批次。
- budget 真实仓存在 `com.ruoyi.system` 跨物理模块重叠（framework 与 system 均含），
  属真实拓扑歧义，需项目侧决定归属后方可形成正式配置；本批次仅以诊断暴露，不擅自改真实仓。
- `arch-check.py` 模块 docstring 第 4 行既有「zichan-hardcoded」历史描述未改动（非本次硬编码，属范围外）。
- 未进入 B3；交 ChatGPT 独立验收。