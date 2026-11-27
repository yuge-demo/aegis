# AEGIS v1.1 — P2-E.1 交付报告：Finding Normalization & Stable Identity

- 任务：P2-E.1 Finding Normalization & Stable Identity
- 风险档：MEDIUM（纯增量基础模块）
- Base Commit：`3a18c0018d0562b5b72a814973b4991c334f5aec`
- 分支：`feature/aegis-v1.1-project-aware-governance`
- 提交信息：`feat(aegis): add canonical finding identity`
- 日期：2026-11-27
- 架构决议：AD-1～AD-8 + 三条补充约束全部 ACCEPTED，见
  `docs/aegis-v1.1-p2e-architecture-decisions.md`

---

## 1. 范围与限制合规表（任务卡 §12）

| 约束 | 状态 | 证据 |
|---|---|---|
| 不修改四个 Checker | ✅ | `git diff HEAD -- .aegis/scripts/{arch,mapper,health,asset}-check.py` 空 |
| 不修改 Schema | ✅ | tracked diff 空 |
| 不修改 Loader / Validator / Models | ✅ | `core/{loader,validator,models,errors}.py` 未改 |
| 不修改 gate-check.py | ✅ | md5 `f5b3726f17878199ffa4eb9827b7354f` 与冻结值一致 |
| 不修改 .gitignore / Hook / CI | ✅ | tracked diff 空 |
| 不修改 37 条治理规则 / 现有 Baseline 正式数据 | ✅ | tracked diff 空 |
| 不实现生命周期状态机 | ✅ | 模型无 NEW/EXISTING/MODIFIED/RESOLVED/REOPENED 字段 |
| 不实现 Baseline YAML / init / propose / approve / apply | ✅ | 无正式 Baseline 写入 |
| 不实现 Legacy 迁移 / Gate 顺序 / 退出码 / Exception 生命周期 | ✅ | 未触及 |
| 不 amend / 不改 main / 不 push / 不合并 / 不建 Tag | ✅ | 单次独立提交，显式暂存 |
| 测试用临时项目与 Fixture，不依赖 zichan | ✅ | 夹具 `com.example.*`，tempfile 临时目录 |

全 tracked diff 为空（纯增量）；新增文件全部 untracked，仅显式暂存本任务文件。

## 2. 实证基础（任务卡 §2）

Adapter 设计**以真实落盘工件与源码为依据**，非报告字段摘要。用独立临时多模块夹具
（core/biz/common/web，`com.example.*`）运行四 Checker，捕获落盘完整工件
（`write_artifact` 产物）与 `--json` stdout 精简版双份对照：

**关键实证发现：**
- **stdout ≠ 落盘工件**：health `--json` 走 `gate_stdout()`（≤5000 chars 精简），丢
  `signals`/`type`/coverage；baseline-check 读的是落盘文件。故 Adapter 消费**落盘完整工件**。
- **arch finding 无 `evidence` 键**：语义证据由 `target_class_fqn`/`target_type`/`reason`/
  `detail`/`operation` 重构；`structure_findings` 为独立非规则集合。
- **mapper finding 无 `namespace` 键**：锚点用 `file`+`sql_id`+`table`+`operation`；
  动态表 `${...}` → DERIVED（可解释推导），具体表 → EXACT。
- **health/asset 非规则型**：`rule_id=None`，以 `finding_kind` 区分（HEALTH_SIGNAL /
  ASSET_*），不虚构 EQ/UER 编号。
- **asset 别名集合**：`seed_uniqueness_issues`/`ddl_idempotency_issues` 是
  `seed_issues`/`ddl_issues` 的别名（asset-check.py:1169），只归一化规范集合避免重复。
- **四工件均无 scan_id/source_commit**：provenance 只能标 INCOMPLETE，不伪造。

夹具固化于 `.aegis/tests/fixtures/finding/{arch,mapper,health,asset}.json`
（arch 28,840 B / asset 7,506 B / health 4,486 B / mapper 3,480 B），测试可复现，不依赖 $TMPDIR。

## 3. 模块设计（`.aegis/core/finding/`，纯增量 1,348 LOC）

| 文件 | LOC | 职责 |
|---|---|---|
| `model.py` | 226 | Canonical Finding 五分组冻结 dataclass + 常量 |
| `identity.py` | 292 | 确定性身份算法 + 质量分级 + 碰撞检测 + relocation |
| `evidence.py` | 89 | 语义 Evidence Digest（与 ID 分离） |
| `adapters.py` | 446 | 四 Checker Adapter（无损保留扩展字段） |
| `normalizer.py` | 136 | 统一入口 + provenance + 碰撞解析编排 |
| `compat.py` | 99 | baseline-check 旧接口行为一致副本（root 可注入） |
| `__init__.py` | 60 | 公共 API 导出 |

### 3.1 Canonical Finding 五分组（§3，约束 1）
Identity（finding_id / identity_version / identity_quality / logical_key / checker_id /
project_id）、Classification（rule_id 可空 / finding_kind / classification / severity /
module_id / target_module）、Location（file / language / symbol / method / sql_id / line /
column）、Evidence（evidence_digest / evidence / source_finding_id / source_artifact）、
Provenance（scan_id / source_commit / checker_version / artifact_digest / provenance_status）。
**Classification 与 Severity 分离**；tier/READ/WRITE/UNKNOWN 不混字段；**无生命周期字段**。
原始 finding 全量保留在 `raw`，未映射键进 `extensions`（无损）。

### 3.2 稳定身份算法（§4，11 条保证）
`identity_version="aegis-finding-id/1"`；参与字段 = project_id / checker_id /
rule_id|finding_kind / module_id / 项目根相对 POSIX 路径 / semantic_anchor / target_entity /
operation。**禁止**：line / column / timestamp / cwd / 机器绝对路径 / 整文件 Hash /
evidence_digest / 运行耗时。
1. 确定性规范化序列化：sorted-key compact JSON（`canonical_json`，防分隔符歧义，非拼接 Hash）
2. 明确 identity_version（前缀 `afid1:`）
3. SHA-256
4. Unicode NFC 规范化
5. 项目根相对 POSIX 路径
6. 保留文件系统大小写语义（不 lowercase）
7. 输入顺序无关（碰撞解析按 raw 签名 + quality 排序分组，不用数组下标）
8. 无关代码修改不影响（证据/行号不入身份）
9. 扫描运行目录无关（rel 路径，无 cwd）
10. 同项目同问题同 ID
11. 不同 project_id 隔离

### 3.3 Semantic Anchor（§5）
- Architecture：模块依赖方向 + 源/目标类型 + 实际依赖符号（target_class_fqn）
- Mapper：file + sql_id + 目标表 + operation（无 namespace 键，以 file 锚定）
- Health：模块 + 文件 + signal 类型 + 类/方法符号
- Asset：资产路径 + finding kind + consumer + reference + 目标资源
同文件多同规则 Finding 以语义对象区分；无法可靠区分 → AMBIGUOUS/UNKNOWN，不强行用行号/下标。

### 3.4 Evidence Digest（§6，AD-4）
`evidence_digest()` 前缀 `aev1:`，基于语义证据，NFC + 空白折叠 + 剥离行号前缀；
无可靠证据 → `evidence_status=UNKNOWN`、`evidence_digest=None`，**无整文件 Hash 兜底**。
与 finding_id 完全分离（证据变化改 Digest 不改 ID）。

### 3.5 Identity Quality（§8）
EXACT（字段完整锚点可靠）/ DERIVED（可解释推导，记录 derivation_basis）/
AMBIGUOUS（多候选）/ UNKNOWN（缺可靠身份）。仅 EXACT/DERIVED 生成 finding_id；
AMBIGUOUS/UNKNOWN 保留 logical_key 供人工审查但 `finding_id=None`，不自动匹配，不当作不存在。

### 3.6 Collision Detection（§9）
按 logical_key 分组：完全相同 raw → 去重；同 key 不同 raw → `SEMANTIC_ANCHOR_COLLISION`，
双方降为 AMBIGUOUS、finding_id=None、**全部保留不合并**，输出 `IDENTITY_COLLISION`。
SHA-256 碰撞（`SHA256_COLLISION`）与语义锚点碰撞分类区分；不同 logical_key 永不共享 ID（单射）。

### 3.7 MOVED 候选（§7，AD-3）
`relocation_fingerprint`（前缀 `areloc1:`，排除路径）+ `relocation_candidates()` 仅产出
`CANDIDATE_UNCONFIRMED` 候选证据；不作 finding_id、不自动合并、不改旧 ID。审批留 E.2/E.3。

### 3.8 Provenance（§11，约束 2）
记录 project_id / scan_id（实存时）/ source_commit（实存时）/ checker_version /
artifact_digest / artifact timestamp / execution_status / coverage_complete /
normalization_status。缺信息标 INCOMPLETE，**不伪造 scan_id/source_commit**。
不做跨 Checker 同轮编排（留 E.2/F）。

## 4. 四 Checker 字段对照表（§2，源码为准）

### Architecture（`phase2.1-scan.json`）
| 卡片字段 | 实际工件键 | Canonical 映射 |
|---|---|---|
| rule | `rule` | classification.rule_id |
| classification | `classification` | classification.classification |
| source_module | `source_module` | classification.module_id |
| target_module | `target_module` | classification.target_module |
| file | `file` | location.file |
| line | `line` | location.line（不入身份） |
| target_type | `target_type` | semantic_anchor.target_type |
| evidence | **无此键** | 由 target_class_fqn/reason/detail 重构 |
| — | `target_class_fqn`/`operation`/`dependency_type` | semantic_anchor / operation |

### Mapper（`p3c-scan.json`）
| 卡片字段 | 实际工件键 | Canonical 映射 |
|---|---|---|
| rule_id | `rule_id`/`rule` | classification.rule_id |
| classification | `classification` | classification.classification |
| source_module | `source_module` | classification.module_id |
| target_module | `target_module` | classification.target_module |
| table | `table` | classification.target_module / anchor |
| operation | `operation` | location/anchor.operation |
| file | `file` | location.file |
| sql_id | `sql_id` | location.sql_id（锚点） |
| evidence | `evidence` | evidence.evidence |
| namespace | **无此键** | 以 file 锚定 |

### Health（`phase4-health-gate.json`，非规则型）
| 卡片字段 | 实际工件键 | Canonical 映射 |
|---|---|---|
| module_id | `module_id` | classification.module_id |
| language | `language` | location.language |
| file | `file` | location.file |
| tier | `tier` | classification.severity（不与 classification 混） |
| score | `score` | evidence（不入身份） |
| signals | `signals` | evidence.signals |
| evidence | **无独立键** | signals + type 重构 |
| — | `type`/`method_count`/`loc` | finding_kind 锚点 / evidence |

### Asset（`phase3-asset-gate.json`，多集合非规则型）
| finding kind | 来源集合 | 锚点 |
|---|---|---|
| ASSET_DELETION_IMPACT | `deletion_impacts` | deleted_path + tables + provenance |
| ASSET_MISSING_FIXTURE | `missing_fixtures` | reference + test + module_id |
| ASSET_SEED_UNIQUENESS | `seed_issues`（别名 seed_uniqueness_issues） | file + statement |
| ASSET_DDL_IDEMPOTENCY | `ddl_issues`（别名 ddl_idempotency_issues） | file + statement |
| ASSET_AMBIGUOUS_REFERENCE | `ambiguous_references` | reference + candidates → AMBIGUOUS |
| ASSET_OUT_OF_BOUNDS | `out_of_bounds` | reference + test + targets |
| ASSET_WILDCARD_CONSUMER | `wildcard_consumers` | test + pattern |
| classification / deletion provenance / table ownership | 各集合内字段 | 无损保留于 raw/evidence |

## 5. 公共接口

```
core.finding.normalize_artifact(checker_id, artifact, *, project_id, project_root=None,
                                scan_id=None, source_commit=None) -> NormalizationResult
core.finding.normalize_artifacts(...)            # 多工件（不做跨 Checker 编排）
core.finding.assign_identity / resolve_collisions
core.finding.build_logical_key / finding_id_from_logical_key / canonical_json
core.finding.evidence_digest / normalize_evidence
core.finding.relocation_fingerprint / relocation_candidates
core.finding.compat.normalize_arch_findings(findings, root=None)   # 旧接口兼容
core.finding.compat.arch_edge_id(finding) / hash_file(path, root=None)
```
`NormalizationResult`：findings / collisions / unknowns / errors / provenance /
normalization_status（OK / IDENTITY_COLLISION / NORMALIZATION_UNKNOWN / NORMALIZATION_ERROR）。
未识别 Finding → NORMALIZATION_UNKNOWN（保留不丢弃）；malformed → 结构化错误。

## 6. 测试证据（§13，场景→测试映射）

新增 `.aegis/tests/test_finding_normalizer.py`（506 LOC，37 测试方法），全部基于真实夹具 +
确定性变异，tempfile 临时目录，无 zichan 依赖。

| §13 | 场景 | 测试方法 |
|---|---|---|
| 1 | 四 Adapter 消费真实结构 | RealArtifactTests.test_01_four_adapters_consume_real_structure |
| 2 | 多次扫描 ID 稳定 | IdentityStabilityTests.test_02_id_stable_across_repeated_scans |
| 3 | 行号变化 ID 不变 | test_03_line_change_does_not_change_id |
| 4 | 无关内容变化 ID 不变 | test_04_unrelated_evidence_change_does_not_change_id |
| 5 | Digest 与 ID 分离 | EvidenceTests.test_05_digest_separate_from_finding_id |
| 6 | 语义变化 Digest 更新 | test_06_semantic_violation_change_updates_digest |
| 7 | 不同 project_id ID 不同 | test_07_project_id_isolation |
| 8 | 不同路径 ID 不同 | test_08_file_path_change_changes_id |
| 9 | 同文件不同方法 ID 不同 | test_09_same_file_different_symbol_different_id |
| 10 | 同 Mapper 不同 sql_id ID 不同 | test_10_same_mapper_different_sql_id_different_id |
| 11 | 同规则不同目标 ID 不同 | test_11_same_rule_different_target_different_id |
| 12 | 输入顺序无关 | test_12_input_order_independence |
| 13 | cwd 无关 | test_13_cwd_independence |
| 14 | 文件移动 MOVED 候选不合并 | RelocationTests.test_14_file_move_candidate_no_auto_merge |
| 15 | 缺锚点 → UNKNOWN | QualityTests.test_15_missing_semantic_anchor_unknown |
| 16 | 多候选 → AMBIGUOUS | test_16_multiple_candidates_ambiguous |
| 17 | 身份碰撞检测 | CollisionTests.test_G_same_key_different_evidence_collision / test_17_collision_type_labeling_and_injectivity |
| 18 | UNKNOWN 不丢弃 | QualityTests.test_18_unknown_and_ambiguous_not_dropped |
| 19 | malformed 结构化错误 | MalformedTests.test_19_malformed_artifact_structured_error |
| 20 | 不完整 Provenance 不伪造 | ProvenanceTests.test_20_incomplete_provenance_not_fabricated |
| 21 | 旧接口兼容 | CompatTests.test_21_legacy_normalize_arch_findings_compat |
| 22 | 四 Checker 字段无损 | RealArtifactTests.test_22_output_fields_lossless |

§9 碰撞 A–G 全覆盖：CollisionTests.test_A～test_G（重复去重 / 同文件不同方法 / 同 Mapper
不同 sql_id / 同模块不同表 / 双项目隔离 / 相似内容不同语义 / 同 key 不同 evidence 碰撞）。
边界扩展：无证据→UNKNOWN 非整文件 Hash、非规则型不虚构 rule_id、native scan_id 采用、
非 dict finding→UNKNOWN 不崩溃、未知 checker 结构化错误、arch_edge_id/hash_file 兼容。

**运行结果（真实执行）：**
```
$ python3 -m unittest tests.test_finding_normalizer
Ran 37 tests in 0.208s
OK

$ python3 -m unittest discover -s tests -p 'test_*.py'
Ran 478 tests in 38.603s
OK
```
既有套件（arch 48 / mapper / health / asset / project_config 等）全绿，无回归。

## 7. Gate 验收 = 基线对照（规程 §5，三独立证明）

以 HEAD `3a18c00` 临时 worktree 捕获基线，与当前树对照：

1. **逐项 gate 状态一致**（仅耗时差）：
   `gate-check.py ci` → arch FAIL / baseline PASS / asset FAIL / mapper FAIL /
   health BLOCKED / OVERALL BLOCKED，基线与当前树剥离耗时后 `diff` 为空。
   （arch/asset/mapper FAIL、health BLOCKED 为 donor 路径硬编码/缺 npm 的**预期既有 FAIL**，
   本任务禁止修复，如实披露。）
2. **self-test 结果一致**：`gate-check.py test` → 9/10 PASS，逐项 `diff` 为空（TEST_ITEMS_IDENTICAL）。
3. **protected 路径 + 全 tracked diff 空**：`git diff HEAD --name-only -- .aegis/scripts
   .aegis/governance .aegis/policies .aegis/workflows .aegis/standards AGENTS.md` 空；
   全 tracked diff 空（纯增量）。gate-check.py md5 冻结值一致。

退出码诚实记录：gate-check 自身 exit 0（编排器恒 0），OVERALL BLOCKED 为既有状态；
对照用无管道命令捕获，耗时差异已剥离。Hook：fresh clone 无活跃 hook → N/A（非 PASS）。
state/ 运行报告与 __pycache__ 均被 .gitignore 覆盖，不入库。

## 8. Git 与交付

- 独立提交，信息：`feat(aegis): add canonical finding identity`
- 父提交：`3a18c00`；分支：`feature/aegis-v1.1-project-aware-governance`
- 显式暂存文件集（`git add <each>`，非 `git add .`）：
  - `.aegis/core/finding/{__init__,model,identity,evidence,adapters,normalizer,compat}.py`
  - `.aegis/tests/test_finding_normalizer.py`
  - `.aegis/tests/fixtures/finding/{arch,mapper,health,asset}.json`
  - `docs/aegis-v1.1-p2e1-finding-identity-report.md`
  - `docs/aegis-v1.1-p2e-architecture-decisions.md`
- 不 amend / 不改 main / 不 push / 不合并 / 不建 Tag。最终 SHA 见聊天报告与 `git log -1`
  （随代码提交的文档不自引最终 SHA）。
- Gate 1 评估报告 `docs/aegis-v1.1-p2e-gate1-baseline-assessment.md` 属上一阶段，保持 untracked，
  不扫入本提交。

## 9. 未决问题 / 后续

- 跨 Checker 同轮扫描编排（AD-5）留 P2-E.2 / P2-F。
- 生命周期状态机 + RESOLVED 守卫（约束 2）+ Baseline YAML（AD-8）+ init/propose/approve/apply
  （AD-2）+ Legacy 迁移（AD-7）留 P2-E.2 / E.3。
- asset `ddl_ownership` / `deletion_disambiguation` 集合在夹具中为空，Adapter 已按源码结构
  实现但缺真实样本回归——后续阶段补夹具。
- 业务名扫描：新 core/tests 中 `RuoYi`/`zichan` 命中均为「不依赖」否定性声明（docstring），
  夹具用 `com.example.*` 通用名，无真实业务耦合（已 inspect，非泄漏）。

## 10. 开发轨迹（Development Trace）

```
task_id: P2-E.1
agent: Hermes (qwen4-max)
risk_tier: MEDIUM
applied_rules: EQ-04(抽象命名)/EQ-05(无重复业务规则)/EQ-06(无删除)/EQ-08(错误三分类:
  malformed→结构化错误,unknown→保留,碰撞→AMBIGUOUS)/EQ-09(测试证据)/EQ-11(无cwd/无exec/
  safe_load)/EQ-16(无新增债务); AD-1~8 + 三约束 ACCEPTED
design_decisions: 消费落盘完整工件而非stdout; provenance诚实INCOMPLETE; baseline-check零改动
  改由compat副本+回归断言; 整文件Hash仅留legacy字段; 非规则型rule_id=None; 仅EXACT/DERIVED出ID;
  碰撞按raw签名排序与输入顺序无关; asset别名集合去重; MOVED仅候选证据
changed_files: .aegis/core/finding/* (7), .aegis/tests/test_finding_normalizer.py,
  .aegis/tests/fixtures/finding/* (4), docs/* (2)  [纯增量]
verification_evidence: 新套件37/37 OK; 全量回归478/478 OK; gate ci逐项状态==基线(仅耗时差);
  self-test 9/10==基线; protected+全tracked diff空; gate-check md5冻结值一致
exceptions: 无
final_status: IMPLEMENTED_AND_VERIFIED — 停止等待独立验收，禁止提前进入 P2-E.2
```
