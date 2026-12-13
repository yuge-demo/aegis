# Baseline 生命周期（WP-02）

完整生命周期：**PROPOSE → REVIEW → APPROVE → APPLY → COMPARE**，并接入
`aegis.py run` 统一调度链路。核心模块：`core/baseline/proposal.py`、
`core/baseline/__init__.py`、`core/engine/scan.py`、`core/engine/baseline_stage.py`、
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
2. 2.0 中 `baseline_stage.py` 只允许尚未初始化正式基线的本地增量运行缺少全量范围。
   来源和产物校验必须无异常，各检查器仅能因模式本身缺少全量覆盖。检查器主动报告
   `coverage_complete: false` 会产生 `CHECKER_COVERAGE_INCOMPLETE` 并阻断。
   正式基线损坏或不匹配时仍然阻断。

## G. 测试
`tests/test_wp02_baseline_lifecycle.py`（804 行）覆盖：Proposal 生成/修改、Review 拒绝/调整、
AI 自审批被拒、HUMAN 审批成功、错误项目审批被拒、Digest 不匹配、重复 Apply、Apply 中断、
历史版本保留、NEW/EXISTING/EXPANDED/RESOLVED、Finding 文件迁移、身份保持、Baseline 损坏、
无可信 Scan Manifest、未初始化、完整 CLI 与 Gate 集成。
真实主链路证据见 `docs/aegis-v1.1-presync-delivery-report.md` §3 Fixture 2。

## H. WP-13 WP-02 更新（合法 SKIPPED 与 Scan Manifest v2）

- WP-13 的清单设计区分四类核心 outcome：EXECUTED / LEGIT_NOT_APPLICABLE /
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

## I. 提案和比对共享本轮扫描

`core.engine.scan.collect_core_scan` 从当前调度结果构建只读 `ScanBundle`。
引擎根据注册表、技术开关和受信任的来源清单复核跳过原因。已禁用的检查器即使保留旧文件，
也不会为新提案贡献 finding、版本号或摘要。比对使用这份已验证的数据，同时写出 v2 清单供审计。

`baseline propose` 可以收录已完成扫描发现的违规。缺少 Git 来源、检查不完整、证据失效
或无法保存时，命令返回 `BLOCKED` 和退出码 3，保留已有提案。正式基线仍须走人工批准与应用流程。
`baseline compare` 读取既有清单的接口和正式基线格式保持兼容。

## J. 并发提案

默认提案保存在本轮的 `.aegis/state/runs/<run_id>/baseline-proposal.yaml`。即使使用同一个
`--baseline-id`，两轮提案也各自保留。后续命令使用返回的 `proposal_path`，既有项目内
提案仍可以原路径审阅。提案中每个 finding 的 `source_artifact` 相对于运行根目录，
指向生成该提案的原始报告。路径基准见[产物契约](artifact-contract.md)。

在项目外使用受信任的 `AEGIS_RUNTIME_ROOT` 时，审阅、批准和应用沿用相同的环境配置。
入口只接受该根目录下本轮的标准提案文件，检查实际路径、项目、摘要、`source_run_id`
和 `scan_id`。跨目录复制的提案不能冒充另一轮的默认提案。显式 `--out` 需为每个并发
任务指定独立路径。需要后续审阅的自定义导出应保存在项目内。

## K. 正式基线的并发写入和恢复

以下规则适用于本地文件系统中指向同一项目的新版写入进程。多个作业可以并行扫描和审批。
写入方须使用同一受保护账本，保留项目下的锁、备份和授权记录。不同机器上的独立检出需要在发布侧统一写入。

### 升级已有项目

1. 停止旧版写入进程，保留正式基线、备份和外部 SQLite 账本。正式基线和扫描清单的格式不变。
2. 统一更换写入端。首次打开账本会幂等创建 `baseline_publications` 表，用于核对中断的操作。
   既有消费、随机数、撤销和审计记录保留。账本文件及其目录须可写，仍由受信任的运行环境提供。
3. 未完成的 v1 提案缺少父版本绑定，加载时会收到 `PROPOSAL_REGENERATION_REQUIRED`。
   归档旧提案，在现有正式基线上重新提案、审阅和签发。手动修改格式或复用旧批准均无效。

### 正常操作

在 AEGIS 目录中运行。以下示例假定受信任的执行环境已经注入批准验证所需的信息，参见
[可信执行手册](trusted-runner-manual.md)。`BASELINE_ID` 与已有正式基线的标识保持一致。
标识为 1 到 128 位英文字母、数字、下划线、连字符和点，不能以点开头或结尾，也不能用 Windows 保留名称。

```sh
CONFIG=/path/to/project/.aegis/aegis-project.yaml
BASELINE_ID=baseline
python3 .aegis/scripts/aegis.py baseline propose --config "$CONFIG" --baseline-id "$BASELINE_ID"
```

使用返回的 `proposal_path`。提案 v2 中的 `parent_revision` 和 `parent_digest` 参与
`proposal_digest` 计算。首次创建分别取 0 和 null。调整内容后须按新的摘要取得人工签名。

```sh
PROPOSAL=/path/from/proposal_path
python3 .aegis/scripts/aegis.py baseline review --config "$CONFIG" --proposal "$PROPOSAL" --action submit
# 人工审阅并由外部签发方签署当前 proposal_digest 后，指定收到的批准文件。
APPROVAL=/path/to/signed-approval.json
python3 .aegis/scripts/aegis.py baseline approve --config "$CONFIG" --proposal "$PROPOSAL" --approval "$APPROVAL"
python3 .aegis/scripts/aegis.py baseline apply --config "$CONFIG" --proposal "$PROPOSAL"
```

成功时检查 `ok=true`、`status=APPLIED`、`baseline_revision`、`baseline_digest`、
`parent_digest`、`backup_path` 和 `evidence_path`。首版没有备份。项目下的
`.aegis/state/backups/baseline/<project_id>/<baseline_id>/rev-<n>.yaml` 保留上版原始字节。
授权凭据记录在项目下的 `.aegis/state/runs/baseline-apply/`，文件名包含版本和凭据摘要。
请按返回路径定位，限制访问，不要公开上传签名记录。事件 `BASELINE_APPLY_AUTHORIZED` 及
`authorized_at` 表示批准已消费。替换可能尚未完成，须核对正式基线摘要及应用结果。
旧记录仍按原路径保留。

### 冲突或中断

| 返回的状态或错误 | 处理方式 |
|---|---|
| `BASELINE_PARENT_CONFLICT` | 正式基线已改变或标识不匹配。本次没有消费批准。读取新基线后重新提案、审阅并取得新批准 |
| `BASELINE_BACKUP_CONFLICT`、`BASELINE_EVIDENCE_CONFLICT` | 已存在的记录不匹配。保留现场并核对受保护的原始副本，禁止覆盖冲突文件 |
| `RECOVERY_REQUIRED`、进程在写入期间退出 | 保留原 APPROVED 提案、同一项目路径和受保护账本。排除磁盘或权限故障后运行下面的恢复命令 |
| `BASELINE_RECOVERY_UNAVAILABLE`、`BASELINE_RECOVERY_MISMATCH` | 核对原提案、目标、最新账本记录、有效期和撤销状态。先检查正式文件是否已经落盘。未经消费且仍有效的原操作可以正常 apply。已失效且尚未写入的操作须重新提案和审批 |
| `BASELINE_ALREADY_APPLIED` | 提案已标记完成，核对已返回的摘要和版本。无需再次写入 |

```sh
python3 .aegis/scripts/aegis.py baseline recover --config "$CONFIG" --proposal "$PROPOSAL"
```

恢复使用原签名、有效期、撤销检查和账本记录。正式文件已匹配时仅核对或补全记录。
尚未替换时只允许在同一父版本上重建账本登记的确切摘要。已完成的操作不能在删除或替换正式文件后重新发布。
同一目标出现新的批准消费后，旧操作不再可恢复。故障期间请先核查现场再继续下一次发布。

Python 回滚流程先读取目标历史版本和当前正式版本，将两者分别传给
`proposal_from_snapshot(target, baseline_id=..., source_run_id="rollback-1", existing=current)`
生成供签名的提案。示例目标为版本 1。随后调用 `rollback_baseline(..., target_revision=1, approval=...)`。
回滚追加新版本，沿用以上锁和父版本校验。恢复某次中断的 Python 应用可向
`apply_proposal` 传入原 APPROVED 对象、原参数和 `recover=True`。

设计依据及边界见 [ADR-0016](../governance/adr/ADR-0016-baseline-consistency.md)。
