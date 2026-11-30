# Artifact Contract（WP-01）

单一权威的 Checker Artifact 路径与身份契约。权威定义：`core/engine/artifact_paths.py`；
身份/写入/隔离：`core/engine/artifact.py`。

## 1. 单一权威路径表

所有路径以 `.aegis/assessments/` 为根。Registry 声明路径、生产脚本写入路径、
Baseline/normalizer 读取路径**同源同一字符串**，不允许一个 Checker 存在两个独立权威路径。

| checker_id | 权威 artifact_relpath |
|---|---|
| arch | `.aegis/assessments/architecture/phase2.1-scan.json` |
| mapper | `.aegis/assessments/architecture/p3c-scan.json` |
| asset | `.aegis/assessments/architecture/phase3-asset-gate.json` |
| health | `.aegis/assessments/architecture/phase4-health-gate.json` |
| arch_role | `.aegis/assessments/architecture/architecture-scan.json` |
| business | `.aegis/assessments/business/business-scan.json` |
| contract | `.aegis/assessments/contract/contract-scan.json` |
| quality | `.aegis/assessments/quality/quality-scan.json` |
| debt | `.aegis/assessments/debt/debt-scan.json` |
| security | `.aegis/assessments/security/security-scan.json` |
| behavior | `.aegis/assessments/behavior/exception-scan.json` |

消费方：registry（scheduler quarantine/verify 路径）、生产 checker 脚本
（`ARTIFACT_RELPATH` 写入目标）、finding normalizer / baseline 消费者（读取路径）。

## 2. 修正的历史误声明

旧 Registry 声明从未匹配任何生产输出，导致真实 Java+MyBatis 主链路
`ARTIFACT_MISSING → BLOCKED`：

| checker | 旧误声明 | 真实写入 |
|---|---|---|
| arch | architecture/arch-scan.json | architecture/phase2.1-scan.json |
| asset | assets/asset-scan.json | architecture/phase3-asset-gate.json |
| health | health/health-scan.json | architecture/phase4-health-gate.json |

## 3. Artifact 身份字段（`artifact.py`）

每个 artifact 携带本运行身份与内容摘要：
- `checker_id` / `project_id` / `run_id`（`run_context()` 每次运行新生成 run_id，不复用旧 run）
- `execution_status`（合法值集由 R2-B 约束）
- `artifact_digest`（**复用** `core.finding.normalizer._artifact_digest`，EQ-05 单一归属）
- 时间戳（`_now_iso()`）
- findings / summary（供 `gate-check.classify_gate` 消费）

`stamp_artifact()` 计算 digest 时排除 `artifact_digest` 自身键；
`write_artifact_atomic()` 原子写入；`finalize_artifact()`  stamp + 原子写。

## 4. 规范化与 containment（`validate_relpath`）

拒绝：空串、绝对路径、含 `..`、逃逸 `.aegis/assessments/` 根。返回规范化 posix relpath。
禁止路径穿越。

## 5. 迁移策略（不静默误读）

旧误声明路径记录于 `LEGACY_DECLARED_RELPATHS`，**仅用于识别**，绝不作为权威读取路径。
落在 legacy 路径的陈旧 artifact 被 quarantine，强制要求 canonical 路径。
既有 artifact 可兼容识别，但不会静默误读为权威。

## 6. 测试

`tests/test_wp01_artifact_contract.py`（161 行）：Registry 与生产输出路径一致、
四核心 Checker 实际生成 artifact、身份完整、新鲜度、digest、scheduler 读取、
baseline 消费、缺失/错误路径 BLOCKED。真实脚本执行，无 Mock 虚假路径。

## 7. WP-13 WP-01 更新（Runtime Path Registry 收口）

- 新增公开权威 `core.engine.artifact.runtime_base(project_root)`：所有运行态工件（含 legacy
  兼容工件）统一解析写入/读取根；`AEGIS_RUNTIME_ROOT` 存在时用之，否则回退 `project_root`
  （单根历史模式不变）。
- `asset-check.py` 的 legacy `p3a-scan.json` 改为 `runtime_base(root)/LEGACY...` 的原子写；
  **双根 PR 模式不再写 Trusted Core**；写失败抛 `ArtifactWriteError`，`main()` 映射为显式
  **BLOCKED**（exit 2），不再是裸崩溃。
- `baseline-check.py` 的 legacy 消费者（p3a / phase2.1）改为同一 `runtime_base` 读取，确保读到
  checker 实际写出的工件。
- 审计：checker 中唯一真实旁路写入即 asset legacy；其他 `open(...,'w')` 为 selftest 脚手架或
  调用方显式 `--report` 路径。
- 测试：`tests/test_wp13_production_readiness.py::TestWP01AssetDualRoot`（6 项真实子进程）。