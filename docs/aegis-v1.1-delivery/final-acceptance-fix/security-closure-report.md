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