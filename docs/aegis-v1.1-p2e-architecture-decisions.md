# AEGIS v1.1 — P2-E 架构决议记录（Architecture Decisions）

- 状态：全部 **ACCEPTED**（用户已正式批准）
- 批准依据：P2-E Gate 1 评估报告 `docs/aegis-v1.1-p2e-gate1-baseline-assessment.md`
- 首个实施任务：P2-E.1 Finding Normalization & Stable Identity（Base Commit `3a18c00`）
- 记录日期：2026-11-27
- 分支：`feature/aegis-v1.1-project-aware-governance`

本文件是 P2-E 阶段（Baseline 重构 / Finding 身份 / 生命周期）的权威架构决议登记册。
决议一经 ACCEPTED，后续 P2-E.x 任务不得重新设计或推翻；如需变更须走新的架构评审。

---

## 一、八项架构决议（AD-1 ～ AD-8）

### AD-1：项目级可配置 Baseline 存储，默认建议 Git 入库 — ACCEPTED
Baseline 存储位置由项目配置决定（不再硬编码 `os.getcwd()` 固定路径），默认建议纳入
Git 版本管理。存储路径锚定项目根，遵循 P1 路径契约（lexical normpath + 包含性校验，
拒绝绝对路径与逃逸）。
- 影响范围：P2-E.2 / E.3（Baseline 存储与 init/propose/approve/apply）。
- P2-E.1 边界：本任务不实现存储配置，仅保证 Finding 身份与项目根相对路径解耦 cwd。

### AD-2：propose → review → approve → apply 审批流程 — ACCEPTED
Baseline 变更走四阶段人工审批流，任何写入正式 Baseline 的动作都须经审批。
- 影响范围：P2-E.2 / E.3。
- P2-E.1 边界：不实现审批流；MOVED 候选只生成证据，不自动 apply（见 AD-3）。

### AD-3：文件移动通过 MOVED 候选人工确认 — ACCEPTED
文件路径变化不自动合并 Finding。系统生成 `relocation_fingerprint` 候选关联证据，
由人工确认后才做 MOVED 状态转换。
- P2-E.1 落地：`identity.relocation_fingerprint()` + `identity.relocation_candidates()`
  仅产出 `CANDIDATE_UNCONFIRMED` 候选；指纹不作为 finding_id、不自动合并、不改写旧 ID。
- 真正的 MOVED 审批与状态转换留 P2-E.2 / E.3。

### AD-4：Evidence Digest 使用语义证据，不使用整文件 Hash — ACCEPTED
Evidence Digest 基于实际语义证据（违规内容、目标实体、操作等），经规范化后哈希；
禁止用整文件 Hash 兜底，禁止绝对路径与运行时间参与。
- P2-E.1 落地：`evidence.evidence_digest()`（前缀 `aev1:`，SHA-256，NFC + 空白折叠 +
  剥离行号前缀）；无可靠语义证据 → `evidence_status=UNKNOWN`、`evidence_digest=None`。
- 整文件 Hash 仅保留在 `compat.hash_file()` 的 legacy `hash` 字段中（旧调用方兼容），
  绝不进入 finding_id 或 evidence_digest。

### AD-5：四个 Checker 完成扫描后再执行 Baseline Compare — ACCEPTED
Baseline Compare 必须在 arch / mapper / health / asset 四 Checker 全部完成扫描后执行，
避免以部分扫描结果驱动生命周期。
- 影响范围：P2-E.2 / P2-F（跨 Checker 同轮扫描编排）。
- P2-E.1 边界：Normalizer 单工件归一化，不做跨 Checker 编排；provenance 诚实标 INCOMPLETE。

### AD-6：Health 历史统一纳入 Baseline — ACCEPTED
Health 发现与其余三 Checker 一样纳入统一 Baseline 与身份体系（此前仅 arch+asset 进 Baseline）。
- P2-E.1 落地：Health Adapter 消费 `phase4-health-gate.json` 落盘完整工件，产出
  `HEALTH_SIGNAL` 非规则型 Finding（`rule_id=None`，以 finding_kind 区分）。

### AD-7：旧 ID 不稳定项进入 UNKNOWN，人工迁移 — ACCEPTED
Legacy Baseline 中身份不稳定的旧 ID 不自动映射，进入 UNKNOWN 由人工迁移。
- 影响范围：P2-E.2 / E.3（Legacy 迁移）。
- P2-E.1 边界：不实现迁移；身份质量分级（EXACT/DERIVED/AMBIGUOUS/UNKNOWN）为迁移提供判据，
  AMBIGUOUS/UNKNOWN 不生成可自动匹配的 finding_id。

### AD-8：YAML 为唯一权威 Baseline 格式 — ACCEPTED
正式 Baseline 以 YAML 为唯一权威格式（终结 `baseline.yaml` 实写 JSON 的三重不符）。
- 影响范围：P2-E.2 / E.3。
- P2-E.1 边界：不写正式 Baseline 文件；Canonical Finding 提供 `to_dict()` 稳定序列化，
  为后续 YAML 落盘奠基。

---

## 二、三条补充架构约束 — ACCEPTED

### 补充约束 1：Finding Identity 与 Lifecycle 分离 — ACCEPTED
身份（finding_id / identity_quality / logical_key）与生命周期状态
（NEW/EXISTING/MODIFIED/RESOLVED/REOPENED）是两个独立维度。
- P2-E.1 落地：Canonical Finding 模型只含 Identity / Classification / Location / Evidence /
  Provenance 五分组，**不含任何生命周期状态字段**；状态机留 P2-E.2。

### 补充约束 2：不完整扫描不能导致历史 Finding 自动 RESOLVED — ACCEPTED
扫描覆盖不完整（coverage_complete=False / provenance INCOMPLETE）时，不得据此把历史
Finding 判为 RESOLVED。
- P2-E.1 落地：Provenance 显式记录 `coverage_complete` 与 `provenance_status`；
  缺少 scan_id/source_commit 标 INCOMPLETE，不伪造。生命周期判定（含 RESOLVED 守卫）留 P2-E.2。

### 补充约束 3：Baseline 与 Exception 完全独立 — ACCEPTED
Baseline（历史身份与生命周期）与 Exception（豁免审批）是两套独立机制，互不耦合。
- P2-E.1 落地：Normalizer 不读取/不写入 Exception；mapper finding 的 `exception_status`
  仅作为原始扩展字段无损保留在 raw，不参与身份计算、不驱动 Baseline 逻辑。

---

## 三、决议与 P2-E.1 实施边界对照

| 决议 | P2-E.1 是否落地 | 说明 |
|---|---|---|
| AD-1 | 部分（路径解耦） | 存储配置留 E.2/E.3 |
| AD-2 | 否 | 审批流留 E.2/E.3 |
| AD-3 | 是（候选证据） | relocation_fingerprint + candidates，不自动合并 |
| AD-4 | 是 | 语义 Evidence Digest，无整文件 Hash 兜底 |
| AD-5 | 否（单工件） | 跨 Checker 编排留 E.2/F |
| AD-6 | 是 | Health Adapter 纳入统一身份体系 |
| AD-7 | 部分（质量分级） | 迁移留 E.2/E.3 |
| AD-8 | 否（序列化奠基） | 正式 YAML 留 E.2/E.3 |
| 约束 1 | 是 | 模型无生命周期字段 |
| 约束 2 | 是（provenance 守卫奠基） | coverage_complete + INCOMPLETE |
| 约束 3 | 是 | Exception 仅无损保留，不参与身份/Baseline |

P2-E.1 严格纯增量：不修改四 Checker / Schema / Loader / Validator / Models / gate-check.py /
.gitignore / Hook / CI / 37 条治理规则 / 现有 Baseline 正式数据。
