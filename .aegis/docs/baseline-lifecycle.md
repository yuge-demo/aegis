# Baseline 生命周期（WP-02）

完整生命周期：**PROPOSE → REVIEW → APPROVE → APPLY → COMPARE**，并接入
`aegis.py run` 统一调度链路。核心模块：`core/baseline/proposal.py`（1009 行）、
`core/baseline/__init__.py`、`core/engine/baseline_stage.py`（355 行）、
`scripts/baseline-check.py`、`scripts/aegis.py`。

## A. PROPOSE
根据当前真实扫描生成 Baseline Proposal，保留原始证据。字段至少含：
project_id / baseline_id / source_run_id / scan_id / 扫描时间 / 扫描范围 /
Finding 身份 / 严重程度 / 文件与代码锚点 / Artifact Digest / 统计信息。
**不得自动将全部 Finding 认定为历史问题。**

## B. REVIEW
人工查看：全部历史问题、高风险、重复、不确定、已修复、需单独处理的安全问题。
支持拒绝、调整、重新生成 Proposal；调整留痕。

## C. APPROVE
必须可信人工审批，复用现有 Approval Verifier 与风险授权机制。审批绑定：
project_id / baseline_id / proposal_digest / scope / approver / 时间窗。
**AI 不得自行批准 Baseline**（`BASELINE_AI_APPROVE_FORBIDDEN`）。

## D. APPLY
仅有效审批的 Proposal 可转正式 Baseline。原子写入、保留历史版本、记录审批证据、
记录来源 Artifact、防止重复应用、失败不破坏已有 Baseline。

## E. COMPARE（只读）
当前扫描 vs 正式 Baseline，区分：
NEW / EXISTING / EXPANDED / RESOLVED / UNCHANGED / UNKNOWN / NOT_COMPARABLE。
历史问题不因扫描路径变化、文件重命名、Finding 重构而静默消失；
复用现有 Finding 身份与归一化机制（稳定 `afid1:` 身份）。
digest 变化（如删除 mapper）→ `ARTIFACT_DIGEST_CHANGED` → `NOT_COMPARABLE`（fail-closed，非静默 RESOLVED）。

## F. 接入统一执行引擎
执行顺序：**真实扫描 → Artifact 验证 → Scan Manifest → Baseline Compare → Finding 聚合 → Gate**。
- Baseline 不允许在扫描证据不可信时 PASS。
- 无 Baseline 项目明确 `NOT_INITIALIZED` / `NOT_COMPARABLE`，不假装历史豁免。
- 治理策略区分：全新项目初始化 / 已有项目未建 Baseline / 已有正式 Baseline / Baseline 损坏或不匹配。
- 已有项目在 Baseline 未完成审核时，不得把历史债务直接放行。

### WP-08 主链路修复（与本生命周期协同）
1. `scheduler.py`：`NOT_ADOPTED` 域 `applicable=False`，不参与 Gate 聚合
   （清洁全 Registry 得 PASS 而非被未采纳域拖成 SKIPPED）；核心 required checker 不走该分支。
2. `baseline_stage.py` 收窄豁免：仅「`mode==incremental` + `BASELINE_NOT_INITIALIZED`
   + `fr.status==SCAN_INCOMPLETE` + 无 missues + 无 build_issues」不 block；
   真实完整性失败与正式基线下不可信扫描一律 fail-closed；`BASELINE_CORRUPT_OR_MISMATCHED` 始终 block。

## G. 测试
`tests/test_wp02_baseline_lifecycle.py`（804 行）覆盖：Proposal 生成/修改、Review 拒绝/调整、
AI 自审批被拒、HUMAN 审批成功、错误项目审批被拒、Digest 不匹配、重复 Apply、Apply 中断、
历史版本保留、NEW/EXISTING/EXPANDED/RESOLVED、Finding 文件迁移、身份保持、Baseline 损坏、
无可信 Scan Manifest、未初始化、完整 CLI 与 Gate 集成。
真实主链路证据见 `docs/aegis-v1.1-presync-delivery-report.md` §3 Fixture 2。

## H. WP-13 WP-02 更新（合法 SKIPPED 与 Scan Manifest v2）

- `_build_manifest` 现区分四类核心 outcome：EXECUTED / LEGIT_NOT_APPLICABLE /
  LEGIT_EMPTY_SOURCE_SCOPE / ILLEGAL_SKIP。合法性由**可信 registry + technology 门 + 可信
  Source Manifest 重算的主范围 + scheduler outcome** 联合判定，**不信任 `outcome.reason` 字符串**。
- Manifest `schema_version: 2`（加性）：`skipped_checkers` + `checker_states`
  （checker_id / execution_status / applicability / skip_reason / artifact_required /
  artifact_digest）；`required_checkers` **只列真实执行**的 checker，合法 SKIPPED 不再被要求
  虚构 Artifact。
- fail-closed：必需 checker 缺失（`BASELINE_REQUIRED_CHECKER_MISSING`）、已执行但 Artifact 缺失
  （`BASELINE_ARTIFACT_MISSING`）、非空范围却自称 SKIPPED（`BASELINE_CHECKER_SELF_SKIPPED`）、
  provenance 不可用（`BASELINE_SCAN_PROVENANCE_UNAVAILABLE`）均计入 untrusted → **block**。
- `freshness` 保留显式空 `required_checkers`（全 SKIPPED 扫描不再回落要求四核心）。
- 测试：`TestWP02BaselineLegitimateSkipped`（9 项真实双根链路）。