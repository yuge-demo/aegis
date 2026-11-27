# AEGIS v1.1 — P2-E.2 交付报告
# Project-aware Baseline Snapshot & Lifecycle

- **task_id**: `p2e2-baseline-lifecycle`
- **风险档**: MEDIUM（blast_radius=module，reversibility=easy，hard_triggers=[]）
- **Base Commit**: `04cd698f93b106e96ccd66911e32134ee720cb4a`
- **分支**: `feature/aegis-v1.1-project-aware-governance`
- **前置**: P2-E.1 Finding Identity v1（afid1）已完成并冻结
- **状态**: 实现 + 验证完成，**停止等待独立验收**；未进入 P2-E.3

---

## 1. 目标与范围

建立**项目独立**的 Baseline Snapshot 模型、历史读取、完整性验证、扫描新鲜度验证及
Finding Lifecycle Compare Engine。严格遵循已批准 AD-1～AD-8，Identity 与 Lifecycle 分离，
不完整扫描绝不产生 RESOLVED，Baseline 与 Exception 完全独立。

**新增独立包** `.aegis/core/baseline/`（6 模块，1531 行）：

| 模块 | 行数 | 职责（单一 owner，EQ-05） |
|---|---|---|
| `model.py` | 283 | 冻结 Snapshot 模型：Metadata / ScanProvenance / SnapshotFinding / FindingHistoryEntry / BaselineHistory / BaselineSnapshot；`finding_history` 保留已解决 Finding 以支持 REOPENED |
| `schema.py` | 297 | baseline 结构校验唯一 owner：必填/类型/未知结构字段拒绝、schema_version、finding_id 格式、identity_version、parent_digest、file 相对性、digest 形式 |
| `io.py` | 290 | 安全 YAML 载入（复用 `core.loader`）+ 完整性 digest + 序列化；14 种结构化载入状态；只读、无自动创建 |
| `freshness.py` | 308 | ScanBundle / ScanManifest 统一校验 + `load_scan_bundle`；同轮证明、工件摘要、checker 完整性 |
| `lifecycle.py` | 295 | 只读 Compare Engine（NEW/EXISTING/MODIFIED/RESOLVED/REOPENED）+ 八条 RESOLVED 守卫 + MOVED 候选 |
| `__init__.py` | 58 | 公共 API 导出（53 项） |

**改造** `.aegis/scripts/baseline-check.py`（+131 / −132）：仅重写 `init` / `load_baseline` /
`compare_baseline` / CLI dispatch；**legacy 函数与全局逐字保留**（见 §8）。

**新增测试** `.aegis/tests/test_baseline_lifecycle.py`（888 行，80 用例）。

---

## 2. Snapshot Schema（task §3）

权威格式 `format: aegis-baseline`，`schema_version: 1`（AD-8：YAML 唯一权威）。顶层顺序：
`format, schema_version, metadata, scan_provenance, findings, finding_history, history, content_digest`。
根级 `format/schema_version` 为判别字段（镜像于 metadata，**不入完整性 body**）。

- **Metadata**：format / schema_version / project_id / project_name / baseline_id /
  baseline_revision / created_at / source_commit / config_digest / ruleset_digest / aegis_version。
- **ScanProvenance**：scan_id / scan_timestamp / source_commit / working_tree_fingerprint /
  checker_versions / checker_execution_status / scan_scope / profiles / module_coverage / artifact_digests。
- **Findings**：finding_id / identity_version / identity_quality / checker_id / rule_id /
  finding_kind / module_id / file / semantic_anchor / severity / classification / first_seen /
  last_seen / evidence_digest / evidence_status（+ target_entity / operation / profile / relocation_fingerprint）。
- **finding_history**：保留曾 RESOLVED 的 Finding（resolved_at / resolved_revision），REOPENED 据此识别。
- **History**：baseline_revision / parent_digest / approved_at / approved_by / approval_reason / change_summary。

**完整性**：`content_digest = SHA-256(canonical_json(metadata+scan_provenance+findings+finding_history+history))`，
排除自身。载入时重算比对，不一致 → `DIGEST_MISMATCH`。

**扫描状态 ≠ 正式接受状态**（task §3/§9）：Snapshot 只记录被批准的内容；Compare 产出的
RESOLVED 其 `baseline_acceptance_state=PENDING_APPROVAL`，而整个 ComparisonResult 的
`baseline_acceptance_state=READ_ONLY_NO_ACCEPTANCE`——扫描判 RESOLVED **不等于**正式 Baseline 已批准删除。

---

## 3. Finding Lifecycle（task §7）

匹配**仅凭稳定 finding_id**（Identity 与 Lifecycle 分离）。判定：

| 转移 | 条件 |
|---|---|
| **NEW** | 当前完整扫描存在，正式 Baseline（含 history）无此 finding_id |
| **EXISTING** | 同 finding_id，evidence_digest / classification / severity 均稳定 |
| **MODIFIED** | 同 finding_id，evidence_digest / classification / severity 之一实质变化（`changed_fields` 记录） |
| **RESOLVED** | 历史 Finding 缺席于其 checker/module/profile 的完整扫描，且**八条守卫全部成立** |
| **REOPENED** | finding_history 中曾 RESOLVED，今再次出现 |
| **UNKNOWN** | identity_quality 非 EXACT/DERIVED 或 finding_id=None（UNKNOWN/AMBIGUOUS），永不自动匹配 |
| **NOT_COMPARABLE** | 范围/溯源无法确认（守卫不满足），不伪造 RESOLVED |

不变量（已逐项测试）：
- IDENTITY UNKNOWN / AMBIGUOUS **不得自动匹配/合并**（finding_id=None → UNKNOWN 转移）。
- finding_id 不同**不得**仅凭相似文件名认作同一问题。
- **MOVED 只产候选**：复用 `identity.relocation_candidates`（EQ-05 不重造），输出
  `CANDIDATE_UNCONFIRMED`，永不合并、永不改写旧 id；新 id 仍判 NEW。
- **line number 变化不单独产生 MODIFIED**：aev1 证据剥离易变行号前缀，行号移位 digest 不变 → EXISTING。
- **无关代码修改不单独产生 MODIFIED**：证据 NFC + 空白归一，非语义编辑 digest 不变 → EXISTING。
- 已解决历史必须保留才能识别 REOPENED（`finding_history` 冻结保留）。

---

## 4. RESOLVED 守卫（task §8 — 最高优先级不变量）

`_resolved_guard` 对每个缺席 Finding 按其**自身 checker/module/profile 范围**评估，八条**合取**全成立才 RESOLVED：

| # | 守卫 | 失败原因码 |
|---|---|---|
| 1+2 | 对应 Checker 执行成功且 execution_status 为完整成功态 | `CHECKER_MISSING` / `EXECUTION_NOT_COMPLETE:<status>` |
| 3 | coverage_complete=true | `COVERAGE_INCOMPLETE` |
| 4 | 对应 module 已扫描 | `MODULE_NOT_SCANNED` |
| 5 | 对应 profile 已启用并完成 | `PROFILE_NOT_COVERED` |
| 6 | ScanManifest 与当前扫描一致 | `SCAN_MANIFEST_INCONSISTENT` |
| 7 | 工件摘要校验通过 | `ARTIFACT_DIGEST_UNVERIFIED` |
| 8 | Finding 具有可靠历史身份 | `IDENTITY_NOT_RELIABLE`（→ UNKNOWN 而非 RESOLVED） |

附加负向守卫：`NEW_CHECKER_FIRST_ONBOARDING`（新 Checker 首次接入）、
`BASELINE_COVERAGE_UNKNOWN`（历史覆盖范围未知）、`SCAN_SCOPE_CHANGED`（项目配置变化致扫描范围变化）。

**不得产生 RESOLVED 的情形**（均输出 NOT_COMPARABLE / UNKNOWN，已逐项测试）：
BLOCKED / UNKNOWN / SKIPPED / 工件缺失 / 工件陈旧 / source_commit 不一致 / scan_id 不一致 /
模块未扫描 / Profile 未覆盖 / 配置范围变化 / 新 Checker 首次接入 / 历史覆盖未知。

---

## 5. Freshness（task §6）

`validate_scan_bundle` 至少检查：project_id 一致、scan_id 一致、source_commit 一致、
working_tree_fingerprint 一致、artifact_digest 正确、checker_version 有效、execution_status 完整、
coverage_complete、module_id 覆盖、profiles 覆盖。

诚实规则：
- 当前 Checker **无原生 scan_id，绝不伪造**；无可信 ScanManifest → `INCOMPLETE_PROVENANCE`。
  真实扫描上下文与工件摘要由 **P2-F** 编排层提供。
- 不同轮次工件**不得拼接**成完整扫描（mixed scan_id/commit/fingerprint → `NOT_COMPARABLE`）。
- 陈旧工件（digest/commit 不一致）**绝不能**驱动 RESOLVED。
- `COMPLETE_SUCCESS_STATUSES = {COMPLETED, COMPLETED_CLEAN, COMPLETED_WITH_FINDINGS, SUCCESS, COMPLETE, OK}`；
  BLOCKED/SKIPPED/UNKNOWN/ERROR/FAILED/TIMEOUT/None 均非完整成功。

`load_scan_bundle(manifest_path)` 以与 baseline 相同的安全 YAML 硬化解析 manifest，装载各 checker
JSON 工件；缺失/损坏 → 结构化 issues + None bundle，绝不臆造扫描上下文。

---

## 6. 项目隔离（task §4）

- 复用 `ProjectConfig.governance.baseline_path`（loader 已验证路径规则）；**不再用固定 Architecture 路径，
  不再依赖 os.getcwd() 猜测项目**。CLI compare 必须显式 `--config`。
- `load_baseline(expected_project_id=...)` 强制 project_id 匹配，不同项目不能共用错误 Baseline → `PROJECT_MISMATCH`。
- 路径越界（baseline 不在 project_root 内）→ `PATH_ESCAPE`；Finding file 必须项目相对 POSIX，机器绝对路径不作身份。
- 不创建 AEGIS 专用业务回退路径；本仓库无正式项目配置 → 全部测试用临时多项目 YAML Fixture，
  **未擅自创建 `.aegis/aegis-project.yaml`**。

---

## 7. YAML 安全与完整性 / Legacy（task §5）

复用 `core.loader` 安全机制（safe_load、Python 标签拒绝、重复键拒绝、递归别名拒绝、utf-8-sig）。
**14 种结构化载入状态**（损坏/缺失/不兼容/空各有不同结果，绝不静默空成功、绝不 PASS）：

`OK / MISSING / EMPTY / CORRUPT / DUPLICATE_KEY / PYTHON_TAG_REJECTED / RECURSIVE_ALIAS /
INCOMPATIBLE_VERSION / LEGACY_REQUIRES_MIGRATION / PROJECT_MISMATCH / INVALID_STRUCTURE /
DIGEST_MISMATCH / PATH_ESCAPE / READ_ERROR`

禁止行为已强制：空文件≠有效 Baseline（EMPTY）；缺失≠PASS（MISSING）；损坏只读不覆盖；
compare 不创建 Baseline；JSON 伪装 YAML 仍须满足结构契约（legacy JSON 形状识别为 LEGACY，不当 v1 接受）。

**Legacy `0.3.0-draft`**：仅识别并标记 `LEGACY_REQUIRES_MIGRATION`（`legacy=True`，snapshot=None），
**本任务不自动迁移**，留 P2-E.3。

---

## 8. CLI 与旧接口兼容（task §10）

`baseline-check.py` 命令：

| 命令 | 行为 | 退出码 |
|---|---|---|
| `init` | **APPROVAL_REQUIRED / NOT_IMPLEMENTED**，永不写正式 Baseline（正式流程留 P2-E.3）；legacy 0.3.0-draft 自动写入已禁用 | 3 |
| `compare --config C [--manifest M]` | 只读生命周期比较；无配置/缺失/损坏/legacy/无可信扫描 → 非零，**绝不假 PASS** | 0 仅当完整可信比较；否则 2 |
| `test` | legacy 八场景测试矩阵（临时工作区），逐字保留 | 0（8/8 PASS） |

**legacy 锚点逐字保留**（CompatTests 依赖）：`ROOT / BASELINE_DIR / BASELINE_FILE`、
`scan_architecture / scan_assets / build_baseline_snapshot / normalize_arch_findings /
normalize_asset_findings / arch_edge_id / get_git_head / hash_file / create_test_workspace /
test_eight_scenarios / diff_references`。core 引擎经 `_aegis_core()` **惰性导入**，保证该脚本仍可被
importlib 在无 core 路径下加载。

**gate-check.py 未修改**。为兼容其基线门禁的 stdout token 扫描，compare 在 NEW/MODIFIED 时额外输出
legacy REVIEW token（`NEW_BROKEN_REFERENCE` / `EXISTING_EXPANDED`）。

---

## 9. Gate 联动（已知集成后果，P2-F 解决）

`gate-check.py` 的 `run_baseline_diff` 以裸 `compare`（无 --config/--manifest）调用本脚本。
P2-E.2 后裸 compare 返回 `NOT_COMPARABLE`（退出 2），故 gate-check 的 baseline 门禁将报 **FAIL**，
直到 **P2-F** 接入真实 ProjectConfig + 可信 ScanManifest。这是任务要求的诚实行为
（「缺少可信扫描输入时不能返回 PASS」「不得继续允许缺失/损坏 Baseline 返回成功」），
**非回归**：gate-check.py 本身一字未改，门禁顺序未调整。

---

## 10. 验证证据（EQ-09：PASS 须有已执行的成功检查）

**全量合并套件**（`python3 -m unittest discover -s tests -t .`）：

```
Ran 638 tests in 42.243s
OK (skipped=6)   → 退出码 0
```

| 套件 | 用例数 | 结果 |
|---|---|---|
| test_arch_check | 48 | OK |
| test_mapper_check | 103 | OK |
| test_health_check | 72 | OK |
| test_asset_check | 138 | OK |
| test_finding_normalizer | 117 | OK（skipped=6） |
| test_project_config | 80 | OK |
| **test_baseline_lifecycle（新增）** | **80** | **OK** |
| **合计** | **638** | **OK（skipped=6）** |

- 6 个 skip 为 macOS/POSIX 上 Windows-native（Junction/symlink）`NOT_VERIFIED` 用例（P2-E.1.3 遗留，非本任务新增）。
- **afid1 身份算法未改**（`identity.py` git 字节级未变），两条历史 afid1 基线随 normalizer 套件继续通过。
- 新增 80 用例覆盖 task §11 全矩阵：Snapshot（12）/ Project Isolation（5）/ Freshness（14）/
  Lifecycle（12）/ RESOLVED 守卫逐项（16）/ CLI 兼容（10）+ 模型（4）等。
- CLI 退出码实测：init→3 且无文件写入；compare 无配置→2(NO_PROJECT_CONFIG)；缺失 Baseline→2(MISSING)；
  legacy→2(LEGACY_REQUIRES_MIGRATION)；无 manifest→2(NO_SCAN_MANIFEST)；完整可信→0；陈旧工件→2(NOT_COMPARABLE)；
  legacy `test`→0(8/8 PASS)。

**禁改文件核查**（`git diff --name-only`）：`gate-check.py / .gitignore / identity.py / schema.py /
loader.py / validator.py / models.py` 及四个 Checker **全部未变**； tracked 改动仅 `baseline-check.py`。
**未创建**正式 `.aegis/aegis-project.yaml` 或 `assessments/architecture/baseline.yaml`。

---

## 11. 未解决问题 / 后续阶段

1. **P2-E.3**：propose → review → approve → apply 审批工作流；正式 Baseline 写入；Legacy 0.3.0-draft 迁移；
   Exception 生命周期。本任务 `init` 故意 APPROVAL_REQUIRED。
2. **P2-F**：Gate 协调与真实扫描编排——提供原生 scan_id / source_commit / working_tree_fingerprint /
   工件摘要的可信 ScanManifest；将 ProjectConfig + manifest 接入 gate-check 的 baseline 门禁（§9）。
3. **Windows-native 验证**：Junction/symlink 真实文件系统校验仍 NOT_VERIFIED（macOS 环境），沿用 P2-E.1.3 结论。
4. **schema 未改**：baseline 结构校验置于独立 `core/baseline/schema.py`（semantic_anchor/evidence 为自由结构，
   项目统一 unknown-field=reject 无法表达），符合 task §12「不改 Schema」；未发现已批准设计无法表达之处。

---

## 12. Development Trace（MEDIUM 强制）

```yaml
task_id: p2e2-baseline-lifecycle
agent: Hermes (qwen4-max)
risk_tier: medium
base_commit: 04cd698f93b106e96ccd66911e32134ee720cb4a
applied_rules: [EQ-02, EQ-04, EQ-05, EQ-06, EQ-08, EQ-09, EQ-11, EQ-15, AD-1..AD-8]
design_decisions:
  - 新建独立包 core/baseline，单一 owner 拆分 model/schema/io/freshness/lifecycle（EQ-05）
  - 安全 YAML 复用 core.loader，不重造（EQ-05）
  - MOVED 复用 identity.relocation_candidates，仅候选（AD-3）
  - RESOLVED 与正式批准分离：扫描 RESOLVED → PENDING_APPROVAL（AD-2/task§9）
  - baseline 结构校验独立成 schema.py，不改项目 Schema（task§12）
  - CLI core 惰性导入，保留 legacy 锚点与 importlib 可加载性（task§10）
changed_files:
  added: [.aegis/core/baseline/{__init__,model,schema,io,freshness,lifecycle}.py,
          .aegis/tests/test_baseline_lifecycle.py,
          docs/aegis-v1.1-p2e2-baseline-lifecycle-report.md]
  modified: [.aegis/scripts/baseline-check.py]
verification_evidence:
  full_suite: "638 tests OK (skipped=6), exit 0"
  new_suite: "80 tests OK"
  cli_exit_codes: "init=3/no-write; compare untrusted=2; complete=0; legacy test=0 (8/8)"
  forbidden_unchanged: "gate-check/.gitignore/identity/schema/loader/validator/models/4-checkers"
exceptions: []
final_status: IMPLEMENTED_VERIFIED_AWAITING_INDEPENDENT_ACCEPTANCE
```

**Git 纪律**：仅显式暂存本任务文件；保留既有未跟踪 `.aegis/.aegis/` 与
`docs/aegis-v1.1-p2e-gate1-baseline-assessment.md`；不 amend、不改 main、不推送、不合并、不打 Tag。
独立 Commit：`feat(aegis): add project-aware baseline lifecycle`。**完成后停止，禁止提前进入 P2-E.3。**
