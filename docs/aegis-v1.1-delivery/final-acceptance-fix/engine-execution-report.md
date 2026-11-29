# 统一引擎真实执行报告

真实运行统一治理 CLI（`scripts/aegis.py run`，背后 `core.engine.run_governance`），
非 mock。临时项目 + 真实生产 checker 子进程 + 真实 gate-check 分类器。

## 执行身份与证据链（R2）

每次 `run_governance` 生成唯一 `run_id`（`uuid4.hex`）。每个 CheckerOutcome 携带：
`run_id / checker_id / project_id / execution_status / started_at / completed_at /
exit_code / artifact_path / artifact_digest`（`CheckerOutcome.to_dict()`）。

证据包（`--evidence` 落盘 `evidence.json`）顶层含：
`schema / project_id / run_id / mode / generated_at / config_digest / overall_gate /
risk_tier / checkers[] / artifacts{} / trace_id`。`trace_id` 由
`make_trace_id(project_id, mode, config_digest)` 生成，与本次 run 绑定。

Artifact 加签（追加式，不改 findings/summary/execution_status）：
`run_id / project_id / checker_id / started_at / completed_at / artifact_digest`，
指纹复用 `core/finding/normalizer._artifact_digest`（`aart1:` + canonical_json SHA256）。

## 真实执行断言（17/17 PASS）

| # | 场景 | 命令要点 | 期望 | 实测 |
|---|---|---|---|---|
| 1 | 未采纳域 | `run --only business --changed-files <empty>` | exit 0 (SKIPPED) | rc=0 ✅ |
| 2 | result.run_id | `--json` | 非空 | ✅ |
| 3 | result.trace_id | `--json` | 非空 | ✅ |
| 4 | outcome.run_id | == result.run_id | 一致 | ✅ |
| 5 | outcome.project_id | == adhoc | 一致 | ✅ |
| 6 | evidence 落盘 | `--evidence ev.json` | 文件存在 | ✅ |
| 7 | evidence.run_id | 顶层 | 非空 | ✅ |
| 8 | 损坏注册表 | business.yaml=`invariants: [` | exit 3 (BLOCKED) | rc=3 ✅ |
| 9 | BLOCKED Artifact | 存在 | 是 | ✅ |
| 10 | artifact.run_id | 非空 | 是 | ✅ |
| 11 | artifact.checker_id | == business | 是 | ✅ |
| 12 | artifact.digest | `aart1:` 前缀 | 是 | ✅ |
| 13 | artifact.execution_status | == BLOCKED | 是 | ✅ |
| 14 | HIGH/CRITICAL 变更 | security 文件 + `permitAll()` diff | exit 4 (审批) | rc=4 ✅ |
| 15 | 风险档位 | `AEGIS_RISK:` | HIGH/CRITICAL | CRITICAL ✅ |
| 16 | 真实 Hook | 安装模板 + 暂存 benign + 运行 | rc∈{0,2,3,4} | rc=3 ✅ |
| 17 | Hook 引擎输出 | `AEGIS_GATE:` | 存在 | BLOCKED ✅ |

## 退出码契约（真实 CLI 验证）

|  gate | exit | 含义 |
|---|---|---|
| PASS / REVIEW / SKIPPED | 0 | 无阻塞，允许 |
| FAIL | 2 | 确认阻塞违规 |
| BLOCKED / UNKNOWN | 3 | 结果不可信（fail-closed） |
| 审批未满足 | 4 | HIGH/CRITICAL 需 HUMAN 审批 |
| 配置/用法错误 | 1 | fail-closed |

注：审批 exit 4 优先于 gate exit（`_exit_code` 先判 approval）。源缺失项目 arch/asset
fail-closed→BLOCKED 是**正确行为**，非接线缺陷。

## 调度器证据验证链（R2-D）

`run_checker`：真实子进程退出码 → `classify_gate` 归一 → `verify_artifact`
（新鲜度 mtime≥run_start / run_id / project_id / checker_id / digest 完整性）→
execution_status 映射（BLOCKED/UNKNOWN/SKIPPED/COMPLETED_WITH_FINDINGS）→
零扫描守卫 → 不可信证据 fail-closed（required→BLOCKED，optional→UNKNOWN）。
旧 Artifact 运行前 `quarantine_artifact` 移入 `.aegis/state/runs/<run_id>/quarantine/`
（保留历史，永不删除）。