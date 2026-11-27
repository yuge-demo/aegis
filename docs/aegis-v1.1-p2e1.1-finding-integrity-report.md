# AEGIS v1.1 — P2-E.1.1 Finding Identity Integrity Hardening 实施报告

- 任务：修复 F-52～F-57，完善 Canonical Finding 的身份稳定性、路径安全、信息完整性、不可变性与状态语义。
- 风险档：MEDIUM
- 分支：`feature/aegis-v1.1-project-aware-governance`
- Base Commit：`9d02c2fb82b4f35a67e71feef4faa0eb8e12aa8f`（P2-E.1）
- 实施日期：2026-11-27
- 状态：实施完成，等待独立验收。**未进入 P2-E.2。**

---

## 0. Git 准备核查（任务卡 §1）

| 检查项 | 结果 |
|---|---|
| HEAD | `9d02c2fb82b4f35a67e71feef4faa0eb8e12aa8f` ✓ 与预期基础一致 |
| branch | `feature/aegis-v1.1-project-aware-governance` ✓ |
| main / `aegis-v1.0.0` Tag | `668b296f2481a1de325319a523125721aaa2cf1e`，本轮未触碰 |
| 9d02c2f 祖先关系 | `ANCESTOR_OK` |
| P2-E.1 提交范围 | 14 files / 3626 insertions（已交付，未 amend） |

未 amend 历史、未 reset、未 checkout 清理他会话内容、未改 main、未改正式 Tag。

---

## 1. 六项缺陷修复前证据（源码级，取自 base `9d02c2f`）

### F-52 身份混入运行期状态
`adapters.py`（base）：
- L342 `missing_fixtures` 锚点：`anchor = _drop_none({"test": test, "ref_type": mf.get("ref_type"), "status": mf.get("status")})` —— `status`/`ref_type` 进入 semantic_anchor。
- L367 `deletion_impacts` 锚点：`semantic_anchor=_drop_none({"source": di.get("source")})` —— 删除来源（staged/committed）进入身份。

后果：同一资源 MISSING→DELETED、STAGED→COMMITTED 时 finding_id 改变，违反「Identity 只描述问题是什么」。

### F-53 路径规范化无 containment
`identity.py`（base）`normalize_rel_path` 仅做词法清理：绝对路径若不匹配 `root + "/"` 前缀，直接落入 `parts = [seg for seg in p.split("/") ...]`，把外部绝对路径 `/external/x.csv` 去掉首斜杠当成项目相对路径 `external/x.csv`。无符号链接 realpath 校验、无 `..` 越界判定、无 UNC/Windows Drive 处理。**路径格式合法被误当成属于项目。**

### F-54 Asset 集合静默忽略
`adapters.py`（base）仅有 `missing_fixtures`(L334)、`deletion_impacts`(L356)、`seed_uniqueness_issues`(L394)、`wildcard_consumers`(L412)、`ambiguous_references`(L431) 分支。**无** `out_of_bounds` / `out_of_scope` / `missing_test_roots` / `unsupported_details` / `deletion_disambiguation.ambiguous` / `deletion_disambiguation.unknown` 分支 —— 这 6 类治理 Finding 被静默丢弃。

### F-55 frozen 模型可经内部容器篡改
`model.py`（base）`__post_init__` 出现次数 = **0**。dataclass 虽 `frozen=True`，但 `logical_key` / `semantic_anchor` / `evidence` / `raw` 等内部 Dict/List 未冻结，可经 `f.identity.logical_key["semantic_anchor"]["x"]=...` 篡改；`to_dict()` 经 `thaw` 返回与原对象共享的容器引用。

### F-56 SHA-256 碰撞只发记录不降级
`identity.py`（base）`resolve_collisions` 的 SHA256_COLLISION 分支仅 `collisions.append(CollisionRecord(...))`，**未**把碰撞成员降为 AMBIGUOUS / `finding_id=None` —— 两个不同 logical_key 撞出同一 finding_id 后仍以 EXACT 质量、相同 id 留在 Registry（静默身份覆盖）。且 `finding_id_from_logical_key` / `assign_identity` / `resolve_collisions` 均无 digest 形参，无法在不改生产 SHA-256 的前提下注入受控碰撞测试。

### F-57 `ok` 语义含糊
`model.py`（base）L213–214：`def ok(self): return not self.errors`。UNKNOWN / IDENTITY_COLLISION / INCOMPLETE Provenance 均被判为 `ok=True`，冒充成功。

---

## 2. 修复设计总览

| 缺陷 | 修复文件 | 核心手段 |
|---|---|---|
| F-52 | `adapters.py` | 锚点去状态：missing_fixtures 锚点=`{test}`+目标`rp`；deletion_impacts 锚点=排序`tables`/`consumers`；status/ref_type/source 移入 Classification/Evidence |
| F-53 | `identity.py` | 严格 containment：realpath 校验、`..`越界→None、UNC→None、Drive 同盘符、NFC、保留大小写；adapter 路径不可确认→QUALITY_UNKNOWN |
| F-54 | `adapters.py` | 补齐 6 类集合分支 + 5 个 `_ASSET_*_MAPPED`；不可确认落 UnknownRecord；不虚构 rule_id；raw 无损 |
| F-55 | `model.py` | 各 dataclass `__post_init__`→`_freeze_container_fields` 递归冻结；`_plain()` 递归纯数据 `to_dict()` 独立副本 |
| F-56 | `identity.py`/`normalizer.py` | 两阶段注册 + 可注入 `digest`（默认生产 SHA-256 不变）；语义/Digest 碰撞全员降级 |
| F-57 | `model.py` | `has_errors`/`has_unknowns`/`has_collisions`/`is_successful`/`is_complete`/`ok` 属性族，定义关系链 |

修改范围严格限于 `.aegis/core/finding/`、`.aegis/tests/test_finding_normalizer.py`、必要 Fixture、本报告。**未改**四 Checker、Schema、Loader/Validator/Models、gate-check.py、baseline-check.py 业务行为、.gitignore、Hook/CI、37 条规则、正式 Baseline。

---

## 3. Identity 算法（F-52/F-53）

### 3.1 身份与状态分离
`logical_key` 白名单分量（`IDENTITY_COMPONENTS`）：identity_version, project_id, checker_id, rule_id, finding_kind, module_id, resource_path, semantic_anchor, target_entity, operation。

- `missing_fixtures`：身份 = 消费者 `test` + 规范化目标 `rp`（`adapters.py:362` anchor=`{test}`，target_entity=`rp`）。`status`/`ref_type` 仅存 Classification/Evidence。
- `deletion_impacts`：身份 = 删除资产 `rp` + **排序后**的 `tables`/`consumers` 元组（`adapters.py:484`）。排序保证顺序无关；`source` 移入 Evidence。

不变式（测试坐实）：
1. MISSING→DELETED id 不变；2. STAGED→COMMITTED id 不变；3. 同引用不同写法（`./data/x.csv` vs `data/x.csv`）规范化后 id 一致；4. 不同消费者 id 不同；5. 不同目标资产 id 不同；6. 不同业务语义不合并。

### 3.2 严格路径规范化（`identity.py:100` `normalize_rel_path`）
返回「保留大小写、NFC、项目根相对 POSIX 路径」或 `None`(UNKNOWN)：
- 项目内绝对路径 → 相对路径（realpath containment 确认）。
- 项目外绝对路径 → None（绝不剥离首斜杠冒充相对）。
- `../` 越过根 → None。
- 符号链接：以 `os.path.realpath` 校验真实路径 containment；内部链接接受（返回项目相对引用），外部链接 → None。
- UNC `//server/share` → None（外部命名空间）。
- Windows Drive：仅同盘符且根下才转换，否则 None。
- Unicode NFC；文件系统大小写保留。
- 路径格式合法 ≠ 属于项目；无法确认 → `identity_quality=UNKNOWN`，不猜测。

`finding_id = "afid1:" + digest(canonical_json(logical_key))`，`canonical_json` 为 NFC+排序键+紧凑 JSON（结构化序列化，字段值含 `:`/`|` 不会混淆边界）。机器绝对路径只进 Evidence/raw，绝不进 logical_key。

---

## 4. Asset Adapter 完整性（F-54）

12 类集合全部有归一化出口（`adapters.py`）：

| 集合 | finding_kind / 出口 | 身份质量 |
|---|---|---|
| missing_fixtures | ASSET_MISSING_FIXTURE | EXACT/DERIVED/UNKNOWN |
| deletion_impacts | ASSET_DELETION_IMPACT | 同上 |
| seed_uniqueness_issues | ASSET_SEED_UNIQUENESS | DERIVED |
| ddl_idempotency_issues | ASSET_DDL_IDEMPOTENCY | DERIVED |
| wildcard_consumers | ASSET_WILDCARD_CONSUMER | DERIVED |
| ambiguous_references | ASSET_AMBIGUOUS_REFERENCE | AMBIGUOUS |
| out_of_bounds | ASSET_OUT_OF_BOUNDS（:489） | UNKNOWN（外部真实路径） |
| out_of_scope | ASSET_OUT_OF_SCOPE（:512） | DERIVED；机器绝对 target 仅入 Evidence |
| missing_test_roots | ASSET_MISSING_TEST_ROOT | DERIVED |
| unsupported_details | ASSET_UNSUPPORTED_LANGUAGE | DERIVED |
| deletion_disambiguation.ambiguous | ASSET_DELETION_AMBIGUOUS | AMBIGUOUS |
| deletion_disambiguation.unknown | UnknownRecord(source_code=DELETION_HISTORY_UNKNOWN) | UNKNOWN |

原则：不虚构 rule_id（非规则型 rule_id=None）；原始 Finding 完整保留于 `raw`，`source_artifact` 保留；id-less 集合条目 `source_finding_id=None`（诚实，不伪造）；非 dict 条目落 UnknownRecord 不崩溃。

**真实非空夹具验证**：`tests/fixtures/finding/asset_full.json` 由真实 `asset-check.py scan` 子进程对临时多模块项目产出，9 个集合非空（missing_fixtures=2, deletion_impacts=1, seed=1, ddl=1, wildcard=1, out_of_bounds=1, out_of_scope=2, missing_test_roots=2, unsupported_details=1）。机器特定外部绝对路径净化为稳定 `/external` 前缀以保证可移植（字段形状不变）。ambiguous_references / deletion_disambiguation 两子集以临时夹具单测覆盖（任务卡 §8 允许）。**未以空集合证明 Adapter 通过。**

### 4.1 Architecture / Mapper / Health 非规则型同类风险审计（§4 末项）
- Architecture findings/structure、Mapper findings/structure：本轮加入 F-53 UNKNOWN 传播——原始 `file` 非空但规范化为 None 时 `quality=UNKNOWN` + basis 标注，Finding 保留不丢失。
- Health：`adapt_health` 既有逻辑 `file = normalize_rel_path(...)`，`if not file: unknowns.append(...)` —— 路径不可确认即落 UnknownRecord，**无静默丢失风险**，无需改动。
- 结论：三 Checker 非规则型 Finding 均无同类丢失风险（arch/mapper 经 UNKNOWN 传播保留，health 经 UnknownRecord 路由保留）。

---

## 5. 深度不可变（F-55，`model.py`）

- `FindingIdentity` / `FindingEvidence` / `CanonicalFinding` / `CollisionRecord` / `UnknownRecord` 各加 `__post_init__ → _freeze_container_fields(self)`（复用禁改的 `core/models.deep_freeze/thaw`）。
- 嵌套 Dict → `mappingproxy`，List → tuple，Set → frozenset，递归冻结。`logical_key.semantic_anchor`、`evidence` 内 list、`raw`/`extensions`、`CollisionRecord.members`/`logical_key` 均不可经内部容器篡改。
- `_plain(value)`（:184）递归重建纯数据：dataclass→dict、Mapping→dict、list/tuple→list、set/frozenset→按 `repr` 排序 list、其余 thaw。各 `to_dict()` 返回**可独立修改**的普通副本；修改返回值不影响原对象；JSON 序列化兼容（frozenset→确定性 list）。
- 不为不可变丢失原始字段：`raw` 全量保留。

---

## 6. 碰撞处理（F-56，`identity.py:245` 两阶段 `resolve_collisions`）

- **阶段一（语义锚点冲突）**：按 `canonical_json(logical_key)` 分组。同 key 同 raw → 重复输入折叠为一；同 key 不同 raw → SEMANTIC_ANCHOR_COLLISION，**全员**降 AMBIGUOUS、finding_id=None、保留所有 raw、发 CollisionRecord。
- **阶段二（Digest 冲突）**：按 finding_id 分组；不同 logical_key 撞同 id → SHA256_COLLISION，**全员**降 AMBIGUOUS、finding_id=None（修复 base 只发记录不降级的缺陷）。
- 无 logical_key 的 Finding 保留不合并；输出顺序无关（按 checker/key/raw 签名排序）。
- **可注入 digest**：`finding_id_from_logical_key(...,digest=_sha256)` / `assign_identity(...,digest)` / `resolve_collisions(...,digest)`，`normalize_artifact(...,digest=_sha256)` 一路透传。生产默认 SHA-256 **算法不变**，测试以 `digest=lambda s:"CONST"` 强制受控碰撞。

---

## 7. NormalizationResult 状态语义（F-57，`model.py:271+`）

定义关系链：`is_complete ⇒ is_successful ⇒ (normalization_status == OK)`。

- `has_errors` / `has_unknowns` / `has_collisions`：结构化错误/未知/碰撞是否存在。
- `is_successful = (status==OK) ∧ ¬has_errors ∧ ¬has_unknowns ∧ ¬has_collisions`。
- `is_complete = is_successful ∧ provenance==COMPLETE`。
- `ok = is_successful`（保留旧属性名，语义精确化；旧兼容调用方 `assertFalse(res.ok)` 对畸形输入仍成立）。

不变式：UNKNOWN≠成功；COLLISION≠成功；INCOMPLETE Provenance 不冒充完整成功（`is_complete=False`）；结构化错误信息保留。`_result_status` 优先级 ERROR>COLLISION>UNKNOWN>OK 未动。

---

## 8. 测试矩阵

原有 **37 测试全部保留**，新增 **45 测试**，合计 **82/82 PASS**（`python3 -m unittest tests.test_finding_normalizer`，EXIT=0，0.437s）。全部使用临时夹具/真实夹具，不依赖业务数据库。

| 组 | 覆盖 | 数 |
|---|---|---|
| F-52 IdentityStateSeparation | MISSING→DELETED、STAGED→COMMITTED、不同消费者、不同目标资产、不同写法同 id、不同语义不合并 | 6 |
| F-53 PathNormalization | 项目内绝对、项目外绝对、`../`越界、合法嵌套相对、内部符号链接、外部符号链接、Windows Drive、UNC、NFC、大小写保留、adapter 外部路径 UNKNOWN | 11 |
| F-54 AssetCompleteness | 真实非空夹具全集合、out_of_bounds、out_of_scope 无机器路径、missing_test_roots、unsupported_details、deletion_disambiguation.ambiguous/.unknown、ambiguous_references、raw 无损+source_artifact、非 dict 不崩溃 | 10 |
| F-55 DeepImmutability | logical_key/anchor 深冻、evidence list 冻、raw/extensions 冻、provenance frozen、CollisionRecord 冻、to_dict 独立副本、JSON 兼容 | 7 |
| F-56 CollisionHardening | 注入 digest 全员降级、语义碰撞全员降级、顺序无关、生产 SHA-256 不变 | 4 |
| F-57 ResultStatusSemantics | OK/UNKNOWN/COLLISION/ERROR/INCOMPLETE→COMPLETE、关系链、旧 ok 兼容 | 7 |

---

## 9. 回归与 Gate 兼容（§9，三类证据明确区分）

### Canonical suite green（真实执行）
| 套件 | 结果 |
|---|---|
| Finding Normalizer 专项 | **82/82 OK** |
| Architecture | **48/48 OK** |
| Mapper | **103/103 OK** |
| Health | **72/72 OK** |
| Asset | **138/138 OK** |
| Config | **80/80 OK** |

合计 523 项全绿。未删除/弱化/跳过任何旧测试。

### Gate
- `gate-check.py test`：**9/10 PASS**，10 个故障注入项与基线逐项相同（`TEST_ITEMS_IDENTICAL=True`；S6_complexity_growth 历史即 FAIL(got BLOCKED)）。
- `gate-check.py ci`：**OVERALL BLOCKED**。

### 历史基线差异（诚实陈述）
P2-E.1 时点 CI 快照为 arch/asset/mapper=FAIL、baseline=PASS；本轮当前为 arch/baseline/asset/mapper=BLOCKED。**为判定是否本轮引入**，在 base `9d02c2f` 干净 detached worktree（无本轮改动）重跑 gate ci：

`CI_BASECOMMIT_VS_CURRENT_IDENTICAL=True` —— base 与当前逐项完全一致（gitleaks PASS、build FAIL、arch/baseline/asset/mapper/health BLOCKED、OVERALL BLOCKED）。

**结论：CI 状态漂移属环境态（gate ci 对未配置目标项目的 checker 运行态），非本轮代码引入。** 本轮未改任何 Checker / gate-check.py / baseline-check.py 业务行为，base-commit 对照已坐实 Gate 兼容。worktree 已清理。

### Ad-hoc（独立真实子进程）
`p2e11_adhoc.py` 在独立 python3 子进程对真实夹具 + 新生成临时资产项目端到端验证：**23/23 PASS**（含 F-52～F-57 全项 + 真实 asset-check 子进程产物可消费）。与 Canonical suite 分开陈述。

---

## 10. Git Commit

- 提交信息：`fix(aegis): harden canonical finding integrity`
- 仅显式暂存本任务文件：`core/finding/{identity,model,normalizer,adapters}.py`、`tests/test_finding_normalizer.py`、`tests/fixtures/finding/asset_full.json`、本报告。
- 未 amend `9d02c2f`；未改 main；未合并；未推送；未创建 Tag。
- gate 运行态产物 `.aegis/.aegis/state/` 与 P2-E 遗留 `docs/aegis-v1.1-p2e-gate1-baseline-assessment.md` **不纳入**本提交。

---

## 11. 未解决问题 / 验收注意

1. **CI OVERALL BLOCKED 为历史环境态**：gate ci 需要一个已配置的目标项目才能跑出 FAIL/PASS 而非 BLOCKED；本仓库根非配置目标。base-commit 对照已证明与本轮无关，但若独立验收期望 CI 全绿，需另行提供配置化目标项目（超出本任务范围）。
2. **ambiguous_references / deletion_disambiguation 两子集**在真实 asset_full 夹具中计数为 0（临时项目未触发），以临时夹具单测覆盖其真实字段形状；如需真实非空样本可在后续阶段补触发场景。
3. **符号链接身份策略**：内部符号链接返回词法项目相对引用（containment 经 realpath 确认），未解析为真实路径别名；满足任务卡「真实路径必须检查 containment」要求。若后续要求「同一真实文件经不同链接引用身份合并」，属新决策，不在本轮。
4. 本轮未进入 P2-E.2；Baseline 存储/审批/MOVED 人工确认等已批准决议（AD-1～AD-8）未推翻、未实现，留待后续阶段。

---

*报告基于真实工具执行证据；所有 PASS 均有已执行成功检查支撑，SKIP/BLOCKED/UNKNOWN 不冒充 PASS。*