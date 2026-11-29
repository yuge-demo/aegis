# AEGIS v1.1.0 — FINAL SECURITY CLOSURE 交付报告（R1 / R2）

> 基线：`464de1c`（上一轮 FINAL ACCEPTANCE FIX 交付 HEAD）。
> 目标：关闭 ChatGPT 独立验收发现的 R1、R2 核心安全缺陷。
> 执行方式：一次性修复、R1/R2 独立提交、完整回归。**不启动第二轮，不修改 main，不合并，不创建 Release。**
> 分支：`feature/aegis-v1.1-workflow-readiness` · 远端：`https://github.com/yuge-demo/aegis.git`

## 1. 提交清单（本轮）

| # | 全 SHA | 范围 | 验证 |
|---|---|---|---|
| 19 | `2f15bc735a8b60d0eada27a1125333d6ae4512fc` | R1：不可绕过的自动风险识别 + 密码学可信 HUMAN 审批 | test_r1_risk_approval 全绿；真实 CLI/Hook 负向 7/7 |
| 20 | `7f3fcdf9c0e3dd14498cc38653cd39022a84b05e` | R2：Artifact 必填身份 + 隔离失败 fail-closed + 44 项闭合负向测试 | test_security_closure 44 OK；canonical 1410 OK |
| 21 | （本报告所在 docs 提交，见最终 HEAD） | 交付文档：ADR-0013 / known-gaps / commit-list / 本报告 | 文档与实现一致 |

## 2. R1-A — 禁止绕过自动风险识别（已关闭）

- **删除 `--no-auto-risk`**：`scripts/aegis.py` 不再定义/传递该旗标；`run_governance` 签名移除
  `auto_risk` 形参。真实 CLI `aegis run --no-auto-risk` → `unrecognized arguments`，exit 2。
- **强制自动识别**：标准 Gate/Hook/CI 路径一律经 `identify_change_risk` 证据驱动定档，Agent 不可关闭。
- **真实 Git 证据 floor 并集**：新增 `risk.resolve_change_evidence(project_root, supplied_files, supplied_diff)`：
  从 `git status --porcelain`（含 rename 目的路径）+ `git diff HEAD`（无 HEAD 回退 `diff`+`diff --cached`）
  取真实变更，与外部传入证据取**并集**——外部证据只能扩大、不能缩小范围。空伪造 changed-files 无法隐藏
  真实 HIGH/CRITICAL 变更。
- **不可验证即可疑**：无 Git 基线 → `uncertain=True`（`provenance=no-trusted-baseline`）→ HIGH floor，
  绝不产出可信 LOW。新增 issue `RISK_EVIDENCE_PROVENANCE:<git+supplied|no-trusted-baseline>`。
- 负向实证：LOW + 空伪造证据 + 真实暂存 SecurityConfig 变更 → CLI exit 4、`AEGIS_RISK: HIGH`（CRITICAL 同理）。

## 3. R1-B — 可信 HUMAN 审批（已关闭）

- **纯标准库 Ed25519**（`core/engine/approval_crypto.py`，RFC 8032 vector1/vector2 通过，与本机
  cryptography 交叉验证一致；运行时不依赖第三方加密库，CI 仅 PyYAML 即可用）。
- **信任锚只持公钥**：`governance/approval-trust.yaml`（`load_trust_store`）。私钥仅在可信审批端；
  执行 AI 无私钥 → **无法生成/伪造 HUMAN 审批凭证**。
- **签名绑定**：`approval_signing_payload` 覆盖 project_id/task_id/**action**/scope/risk/approver/
  approver_principal/approved_at/expires_at（canonical_json）。跨动作/跨任务/跨范围重放被拒。
- **时间窗强制**：`approved_at` 必须有效时间戳（`APPROVAL_TIMESTAMP_INVALID:approved_at`）；
  `expires_at` 必填（`APPROVAL_FIELD_MISSING:expires_at`）且过期拒绝（`APPROVAL_EXPIRED`）。
- **fail-closed**：签名缺失/不可验/身份不可信/范围不符 → 拒绝执行
  （`APPROVAL_SIGNATURE_MISSING` / `APPROVAL_SIGNATURE_INVALID` / `APPROVAL_UNTRUSTED_SIGNER` /
  `APPROVAL_{PROJECT,TASK,SCOPE,RISK}_MISMATCH`）。`approver_principal` 不再默认 HUMAN 即信任。
- **必新增负向测试已覆盖**：所有字段齐全但无可信人类签名 → 仍失败
  （`test_complete_but_unsigned_forged_human_fails`，真实 CLI `cli_forged_unsigned_human_approval_rejected` exit 4）。
- 兼容：`exception-check.py` 与 `test_engine.TestApproval` 走 legacy `bind=False` 契约，保持不变。

## 4. R2-A — Artifact 必填身份（已关闭）

- `run_id` / `project_id` / `checker_id` / `execution_status` / `artifact_digest` **全部必填**。
- 去除 `val is not None` 静默跳过：缺失/空 → `ARTIFACT_FIELD_MISSING:<field>`；不匹配 → `*_MISMATCH`。
- 删除 `artifact_digest` → `ARTIFACT_FIELD_MISSING:artifact_digest`（不再 `if digest:` 绕过完整性）。
- `execution_status` 必须合法（`LEGAL_EXECUTION_STATUSES` = COMPLETED / COMPLETED_WITH_FINDINGS /
  PASS / SKIPPED / BLOCKED / UNKNOWN / FAILED），否则 `ARTIFACT_STATUS_INVALID`。
- 负向实证：删 run_id / project_id / checker_id / execution_status / digest、改内容后删摘要 → 均不可 PASS。

## 5. R2-B — Artifact 隔离失败保护（已关闭）

- `quarantine_artifact` 失败抛 `QuarantineError`（不再 `except OSError: return None` 静默吞错）。
- Scheduler fail-closed：隔离失败 → required `BLOCKED` / optional `UNKNOWN`，`reason=QUARANTINE_FAILED:<exc>`，
  **绝不继续 PASS**。
- 旧 Artifact 经 `os.replace` 移入 quarantine 保留，**不静默删除**。
- Artifact 与当前 `run_id` 严格绑定（`ARTIFACT_RUN_MISMATCH`）。
- `scan_checker` 必须验证适用扫描数：`0 → ZERO_SCAN`、缺失 → `SCAN_COUNT_UNVERIFIED`（均 BLOCKED）。
- 不可信证据 → BLOCKED/UNKNOWN，永不 PASS。

## 6. R2-C — 负向测试覆盖（`tests/test_security_closure.py`，44 项）

| 场景 | 测试 |
|---|---|
| 删除 run_id / project_id / checker_id / execution_status / digest | `test_delete_*_fails` |
| 修改内容后删除摘要 | `test_tamper_then_delete_digest_fails` |
| quarantine 失败（required/optional/直接抛错/保留旧件） | `test_quarantine_failure_*` / `test_quarantine_preserves_old_artifact` |
| 伪造空变更证据 / LOW+空不可绕过 HIGH/CRITICAL | `test_empty_forged_evidence_cannot_hide_high` / `test_low_plus_empty_evidence_cannot_bypass_critical` |
| Agent 关闭自动风险识别（CLI 旗标已删） | `test_cli_no_auto_risk_flag_removed` |
| 完整字段但伪造 HUMAN 审批 | `test_complete_but_unsigned_forged_human_fails` |
| 错误时间戳 / 过期审批 | `test_invalid_*_timestamp_fails` / `test_expired_credential_fails` |
| 任务/操作/项目/范围/风险不匹配 | `test_{task,action,project,scope_changed_after_signing,risk_downgrade}_*` |
| 不可信签名者 / 篡改签名 / 空信任库 | `test_untrusted_signer_fails` / `test_tampered_signature_fails` / `test_empty_trust_store_fails` |
| 扫描数缺失 / 零扫描 / 外来 run_id | `test_scan_count_missing_blocks` / `test_zero_scan_blocks` / `test_foreign_run_id_blocks` |
| Ed25519 正确性（RFC 8032 + 篡改拒绝） | `TestEd25519Correctness` |

## 7. 验证证据（真实执行）

- **完整 canonical 回归**：`python3 -m unittest discover -s tests -t .`（workdir `.aegis`，裸命令无管道）
  → **Ran 1410 tests … OK (skipped=6)**，123.7s，**exit 0**。基线 1366，+44，**无删减历史测试**。
- **真实 CLI + Hook 负向验证**（ad-hoc，非套件绿灯）：
  `/Users/lianyu_1/.hermes/cache/scratch/hermes-verify-security-closure.py`
  → `HERMES_VERIFY_SECURITY_CLOSURE=PASS (7/7)`，exit 0。
  覆盖：LOW+空伪造证据拦 HIGH、伪造未签名 HUMAN 审批拒绝、可信签名审批通过、过期拒绝、
  `--no-auto-risk` 拒绝、真实 pre-commit Hook 拦暂存 HIGH（exit 4）、清洁 LOW 不误升档。
  说明：CLI 探针用 `--only arch`（java 禁用→SKIP）隔离风险/审批门禁；asset/health 在裸临时目录的
  证据 BLOCK 属环境性，与 R1 风险定档无关。
- 历史 stub 改造原则：用生产 `stamp_artifact` 补齐身份+digest，使被测变量唯一；断言意图与数量不变。
  `test_business_check.run_engine` 补 `project_id="aegis-example"`（真实身份，非放宽规则）。

## 8. R3 / R4 / R5 边界

- R3/R4 已通过独立代码审查，本轮**未重构**，仅保回归绿（canonical 全绿）。
- R5 已完成的 Hook/CI 实现**保留**；GitHub 服务端保护仍待仓库管理员授权，本轮**未修改任何服务端设置**。

## 9. 风险与未完成事项

- GitHub classic branch protection / Required Status Checks：无 gh auth，匿名 401，**未确认**；
  rulesets 匿名可读 = `[]`（确认无）。服务端强制启用需 Admin 授权（OB-15）。
- 远程 GitHub Actions CI 实际运行证据本轮未取得（模板已代码级 + 本地 Hook 真实验证）（OB-16）。
- CI 审批来源（可信审批端签发集成）尚未接入真实 CI 流水线（OB-17）；本轮提供 `issue_signed_approval`
  签发助手与信任锚格式，审批端私钥管理属外部系统。
- 信任锚 `approval-trust.yaml` 需项目安装时由可信方布署公钥；缺失信任锚 → HIGH/CRITICAL 审批一律拒绝（fail-closed）。
- 安全边界：未修改 main（GitHub `yuge-demo/aegis` main=`39626a0`；本地/Gitee 独立仓 main=`668b296`，两者均未动）；
  未移动 `aegis-v1.0.0` Tag（`220e326`）；未合并；未创建 Release；未触碰其他会话未跟踪 `.aegis/.aegis/`。
- 远端说明：交付权威远端为 `github`=`https://github.com/yuge-demo/aegis.git`（feature 分支 `464de1c..d677e94`
  clean fast-forward，local/remote 0/0）；`origin`=`https://gitee.com/adees_undefined/aegis` 为镜像，同步推送一致。

---

# FINAL R1-B TRUST ROOT CLOSURE（基线 56841e5）

> 关闭独立验收发现的**最后一项**核心安全缺陷：建立独立于 AI Agent、项目工作区与普通项目配置的
> 可信人工审批机制。**只处理 R1-B**，不重建其他治理模块，不扩大产品范围。
> 分支 `feature/aegis-v1.1-workflow-readiness` · 权威远端 `github`=yuge-demo/aegis。

## 10. 提交清单（本轮）

| # | 全 SHA | 范围 | 验证 |
|---|---|---|---|
| 22 | `4beae937d6c28ecdf6bf04d038ff47abd32f6e42` | R1-B-01~05：外部信任根 + 绑定完整性 + 严格时间窗 + 防重放/撤销 + 签发/验证分离（core 4 文件 + tests 4 文件） | test_r1b_trust_root 31 OK；canonical **1441 OK (skipped=6)**；真实 CLI/Hook + Core 攻击模拟 15/15 |
| 23 | （本报告所在 docs 提交，见最终 HEAD） | 交付文档：ADR-0013 / known-gaps / optimization-backlog / commit-list / 本报告 | 文档与实现一致 |

> core 与 tests 同一提交：拆开会产生红色中间态（历史 bind=True 正向用例依赖新契约），
> 与上一轮 R1/R2「代码+测试同提交」纪律一致。每个提交均经完整回归绿灯。

## 11. R1-B-01 — 独立信任根（已关闭）

- 新增 `core/engine/approval_trust.py`：审批公钥由**外部可信源注入**——
  `AEGIS_APPROVAL_TRUST_ROOT`（内联 JSON/YAML，CI Protected Secret）或
  `AEGIS_APPROVAL_TRUST_ROOT_FILE`（项目工作区**之外**的受保护文件）。一个通用接口 + 一种可靠实现，不做多来源过度抽象。
- 项目内 `approval-trust.yaml` **降级为公钥声明/标识**，`run_governance` 不再以其为信任根；
  Agent 修改/替换项目公钥**无法自授信任**（真实攻击模拟：攻击者私钥签名 → `APPROVAL_UNTRUSTED_SIGNER`）。
- 信任根缺失/损坏/不可验 → `APPROVAL_TRUST_ROOT_UNAVAILABLE`，HIGH/CRITICAL 一律 BLOCKED（fail-closed）。

## 12. R1-B-02 — 签名绑定完整性（已关闭）

- `ApprovalRecord` 与签名载荷扩至 **16 字段**：新增 `change_digest` / `approval_id` / `nonce`
  （原 project_id/task_id/action/scope/risk/applicant/approver/approver_principal/approved_at/expires_at 等保留）。
- `change_digest` 由 `risk.change_evidence_digest()` 从**真实** `resolve_change_evidence()` 输出计算
  （`chg1:` + sha256(canonical_json{files,diff})），**非 Agent 自声明字符串**。审批后实际变更变化 →
  重算摘要不符 → `APPROVAL_CHANGE_MISMATCH`，原审批立即失效。
- **引擎自身运行时产物**（`.aegis/assessments/`、`.aegis/evidence/`）排除出变更摘要——否则每次运行都改写摘要、
  任何外部签发凭证都无法绑定（`risk._is_engine_output`）。真实治理**配置**变更（policies/、governance/*.yaml）不排除。
- HIGH/CRITICAL：`task_id`/`scope`/`change_digest` 非空（`APPROVAL_FIELD_MISSING:<f>`），`action` 必须明确，
  通配范围（`*`/all/any）拒绝。

## 13. R1-B-03 — 时间与有效期（已关闭）

- `_parse_ts_aware`：必须含时区的合法 UTC 时间；**naive 拒绝**（`APPROVAL_TIMEZONE_MISSING:<f>`），
  非法 → `APPROVAL_TIMESTAMP_INVALID:<f>`，**绝不退化成默认时间**。
- `approved_at` 不得晚于当前（允许显式配置微小时钟偏差 `AEGIS_APPROVAL_CLOCK_SKEW_SECONDS`，默认 60s）→
  `APPROVAL_APPROVED_AT_FUTURE`；`expires_at` 必填且晚于 `approved_at`（`APPROVAL_EXPIRY_BEFORE_APPROVAL`）；
  有效期不超策略上限（`AEGIS_APPROVAL_MAX_VALIDITY_SECONDS`，默认 86400s）→ `APPROVAL_VALIDITY_TOO_LONG`；
  过期 → `APPROVAL_EXPIRED`。所有失败拒绝 HIGH/CRITICAL。

## 14. R1-B-04 — 防重放与撤销（已关闭）

- 受保护消费/撤销账本 `ApprovalLedger`（`AEGIS_APPROVAL_LEDGER`，项目工作区**之外**）：
  `approval_id` 唯一、`nonce` 单次使用、撤销列表、已消费审计记录保留。
- 重复消费 → `APPROVAL_ALREADY_CONSUMED`；已撤销 → `APPROVAL_REVOKED`；跨项目/跨任务/跨操作重放 →
  `APPROVAL_{PROJECT,TASK,SCOPE}_MISMATCH` / `APPROVAL_CHANGE_MISMATCH`。
- 账本不可用 → `APPROVAL_LEDGER_UNAVAILABLE`；消费写失败 → `APPROVAL_LEDGER_WRITE_FAILED`，均 fail-closed。
- **不能仅靠项目工作区普通 JSON 文件防重放**：账本路径在项目外，缺失/不可写一律 BLOCKED。

## 15. R1-B-05 — 签发端与验证端分离（已关闭）

- `issue_signed_approval` 明确定位为 **Approval Issuer** 能力（负责人工身份认证/展示真实变更/收集人工批准/私钥签发/记录责任人），
  **非治理执行工具**；执行 Agent 不获得私钥。
- AEGIS Verifier 只持公钥，验证签名/任务/操作/范围/变更摘要/时间窗/撤销与消费，输出统一审批结果。
- **Ed25519 证明私钥持有，不自动证明自然人身份**；自然人身份认证由外部审批端负责（本轮未接入，见 §17）。

## 16. 验证证据（真实执行）

- **完整 canonical 回归**：`python3 -m unittest discover -s tests -t .`（workdir `.aegis`，裸命令无管道）
  → **Ran 1441 tests … OK (skipped=6)**，108.6s，**exit 0**。基线 1410，**+31，无删减历史测试**。
- **真实 CLI + Hook + Core 攻击模拟**（ad-hoc，非套件绿灯）：
  `/private/var/folders/rz/ltvj5hy1551bhjpxh_why0p80000gp/T/hermes-verify-r1b-trust-root.py`（运行后已清理，日志同目录 `.log`）
  → `HERMES_VERIFY_SECURITY_CLOSURE=PASS (15/15)`，exit 0。覆盖：
  签发+验证、信任根替换攻击、完整伪造（无签名）、变更后重放、撤销、重复消费、时间窗 4 负向、
  真实 CLI HIGH 无审批 exit 4、真实 CLI 可信凭证 exit 0、真实 CLI 缺外部信任根 exit 4（BLOCKED）、
  真实 pre-commit Hook 拦暂存 HIGH exit 4、清洁 LOW 不误升档（exit 3，risk LOW）。
- 历史夹具改造原则：仅正向 bind=True 用例补外部 root/ledger + 完整绑定 + 合法时间窗 + 真实 change digest；
  **全部负向断言与 legacy bind=False 原样保留**，不放宽规则、不删测试。

## 17. 外部能力接入状态（诚实区分，不以本地签名冒充完整审批系统投产）

| 能力 | 状态 | 说明 |
|---|---|---|
| 密码学验证（Ed25519 签名/绑定/时间窗/防重放校验） | **已实现** | 纯标准库，真实执行路径，1441 回归 + 15/15 实证 |
| 外部信任根注入接口 + 受保护文件/CI Secret 实现 | **已实现** | env 注入；项目内 yaml 仅声明 |
| 防重放存储（项目外受保护文件账本） | **本地实现已接入** | 生产级外部持久化/审批服务账本未接入（OB-20） |
| 人类身份认证（自然人 ↔ 公钥绑定） | **未接入** | 外部 Approval Issuer 责任；Ed25519 不证明自然人身份（OB-19） |
| 外部审批服务（独立签发端流水线） | **未接入** | 接口边界已定（env/受保护文件）；真实服务未集成（OB-18） |
| KMS / OS 密钥存储信任根 | **未接入** | 当前可靠实现为受保护文件/CI Secret；KMS/keychain 属后续（OB-20） |
| GitHub 服务端强制 / 远程 CI 运行证据 | **未接入** | 仍待 Admin 授权（OB-15）/ 推送后采集（OB-16） |

> 外部审批服务/人类身份认证未接入时，相关 HIGH/CRITICAL 操作**保持 BLOCKED**（缺外部信任根/账本即 fail-closed），
> 不以本地签名测试冒充完整审批系统已投入使用。

## 18. 安全边界（本轮）

- 仅在 feature 分支提交（22→23）；**未修改 main**（GitHub `39626a0`；本地/Gitee 独立仓 `668b296`，均未动）；
  未合并；未创建 Release；未移动 `aegis-v1.0.0` Tag（`220e326`）；未触碰其他会话未跟踪 `.aegis/.aegis/`。
- R2 Artifact 契约 / R3 / R4 / 统一治理引擎**未重构**；既有 Hook/CI 契约保留；无新增第三方依赖。
- 完成后推送权威远端 `github`，local/remote 0/0（见 commit-list）。