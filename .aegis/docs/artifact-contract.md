# Artifact Contract（WP-01）

单一权威的 Checker Artifact 路径与身份契约。权威定义：`core/engine/artifact_paths.py`；
身份/写入/隔离：`core/engine/artifact.py`。

## 1. 单一权威路径表

下表以检查器收到的运行目录为起点。统一调度时，该目录按第 9 节的规则为每轮独立分配。
所有规范路径以 `.aegis/assessments/` 开头。Registry 声明路径、生产脚本写入路径、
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

消费方：registry（scheduler 复核路径）、生产 checker 脚本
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
- findings / summary 供执行引擎和 finding 归一化模块读取。进程输出分类由 `core.engine.classification` 统一实现。

`stamp_artifact()` 计算 digest 时排除 `artifact_digest` 自身键；
`write_artifact_atomic()` 原子写入；`finalize_artifact()`  stamp + 原子写。

## 4. 规范化与 containment（`validate_relpath`）

拒绝：空串、绝对路径、含 `..`、逃逸 `.aegis/assessments/` 根。返回规范化 posix relpath。
禁止路径穿越。

## 5. 迁移策略（不静默误读）

旧误声明路径记录于 `LEGACY_DECLARED_RELPATHS`，**仅用于识别**，绝不作为权威读取路径。
引擎保留旧文件原状。统一调度只查找本轮目录中的规范路径。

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

## 8. 本轮执行与证据复核

`status --json` 只预览检查计划。未采用的治理域在调度前标记为 `SKIPPED / NOT_ADOPTED`，
不启动子进程，也不写入或清理历史文件。实际执行情况以本轮 `outcomes` 和 `run_id` 为准。

来源复核、基线比对和提案会验证执行身份及摘要。产物的内嵌摘要覆盖除摘要本身外的内容，
清单中的摘要覆盖带有该字段的完整报告。这两个摘要用途不同。已验证的报告如被替换，
即使重新计算内嵌摘要，也不能代替调度时记录的版本。

## 9. 共享运行根目录时的并发隔离

统一入口 `run`、`gate` 和 `baseline propose` 可以并发使用同一运行根目录。根目录取自
`AEGIS_RUNTIME_ROOT`，未设置时使用项目根目录。每轮检查独占其中的
`.aegis/state/runs/<run_id>/`。运行根目录与不可信 PR 源码目录仍需分开。

| 使用位置 | 路径基准 | 示例 |
|---|---|---|
| 子进程配置的 `AEGIS_RUNTIME_ROOT` | 运行根目录 | `.aegis/state/runs/abc/` |
| `outcomes[].artifact`、`evidence.artifacts`、提案中的 `source_artifact` | 运行根目录 | `.aegis/state/runs/abc/.aegis/assessments/architecture/phase2.1-scan.json` |
| `scan-manifest.yaml` 内的 `artifacts` | 清单所在目录 | `.aegis/assessments/architecture/phase2.1-scan.json` |
| 旧版资产兼容文件 | 本轮目录 | `.aegis/assessments/architecture/p3a-scan.json` |

可以直接将 `evidence.baseline.manifest_path` 传给 `load_scan_bundle`，无需指定
`artifact_dir`。先检查加载问题，再调用 `validate_scan_bundle` 验证身份和摘要。
归档时需包含本轮目录下隐藏的 `.aegis` 子目录。旧清单仍支持显式传入原产物根目录。

Python 接口 `run_checker`、`schedule_checkers` 每次调用使用新身份。需要同一身份执行多项
检查时，一次调用 `schedule_checkers`。重复或非法身份、目录重定向和创建失败会返回
`RUN_DIRECTORY_UNAVAILABLE`，不会启动检查器或覆盖先前清单。必选检查阻断，可选检查报告
`UNKNOWN`。自定义检查器须遵循子进程环境，建议调用 `finalize_artifact`。

直接调用单个检查器脚本仍沿用原有路径。并发直接调用需分别设置运行根目录。
显式指定的 `--evidence`、`--out` 文件仍由调用方命名，同一路径只保留最后一次成功写入。
[并发示例](../../docs/install.md#concurrent-scans) 给出了独立导出方法。

## 10. 扫描内容与正式发布记录

统一入口在本地核心扫描前后核对 Git HEAD、索引中的文件模式和对象标识、已跟踪与未被
Git 忽略的未跟踪文件的相对路径、类型、权限及内容。文件按字节流读取，删除有独立标记，
符号链接只记录链接文本。包含空格、制表符或换行的路径用 Git 的 NUL 分隔格式读取。
工作区指纹为 SHA-256。运行输出按 `runtime_paths` 排除，检查配置及真实治理规则仍参与计算。
双根 PR 模式使用受信任的 PR head 和扫描前后核对的源清单摘要。

发现本地两次快照不一致时返回 `BASELINE_SOURCE_CHANGED_DURING_SCAN`，不发布本轮比对清单，
也不生成提案。缺少有效提交、索引冲突、文件不可读、重定向目录或无法表示的特殊文件
会使来源不可用。此机制不能观察两次采样之间发生又撤销的改动。已有历史清单仍可读取。

`--out` 和 `--evidence` 禁止指向正式基线、发布锁、基线备份和授权记录。发布和恢复时使用的
授权记录是项目级文件，独立于每次扫描的运行目录。具体见[基线生命周期](baseline-lifecycle.md)。

## 11. 核心路径核验与自动追踪

2.0.0 在统一执行入口增加 `evidence.coverage`。引擎在子进程启动前按同一份项目配置枚举目标。
架构检查覆盖 Java 模块源码，Mapper 覆盖声明目录及 Maven 资源中未分配的映射文件，
资产检查覆盖符合规则的资产和测试代码，健康检查覆盖启用语言且有分析器的源文件。
未启用语言和不支持的文件另见健康报告的 `coverage`。可选领域检查继续沿用各自的覆盖语义。

键为检查器 ID。每项含 `expected`、`covered`、`missing`、`unexpected`、`complete`
和最多 50 条 `missing_paths`。核验比较完整集合。报告路径重复、漏扫、额外文件或计数不一致
都会使对应执行证据失去可信性。超时仍保留预期项。该口径描述路径核验，不代表基线比较完整。
跨检查器汇总按文件与检查器配对计数。PR 模式同时要求可信来源与清单内的合法路径。

有模块覆盖证据时，`evidence.coverage.asset.test_scope_gaps` 将模块 ID 映射到
`UNKNOWN` 或 `INCOMPLETE`。空映射表示未发现这两类缺口。旧记录没有这个字段时不推断结果。
检查器报告顶层 `coverage_complete: false` 时，基线校验记录
`BASELINE_SCAN:CHECKER_COVERAGE_INCOMPLETE` 并阻断。即使项目尚未初始化正式基线，
增量扫描也只允许增量模式自身导致的范围限制。看板仅导出缺口数量，不携带模块名和目录。

每次完成决策并持有本轮目录的 `run` 或 `gate` 将 `aegis-run/1` 追踪保存到
`.aegis/state/runs/<run_id>/development-trace.json`。路径在 `evidence.development_trace`
中返回，相对于运行根。记录含任务标识、执行方标记、风险、变更文件、执行证据、覆盖统计、门禁和可用的技术债摘要。
自动生成部分只记录引擎实际决策。人工设计理由、治理例外与完整交付验证仍由开发任务的追踪记录补充。
追踪不存原始 diff、命令行、子进程标准输出或签名凭据。`--agent` 仅供归属展示。
禁止将 `--evidence` 或看板输出指向项目配置和运行目录。

本地 Git 风险取样在前后两次比较中均过滤运行目录下的未跟踪输出，保留源文件和已跟踪文件的状态变化。
`history` 按项目和运行身份读取，归档标记独立写入同目录 `retention.json`。查看
[本地治理手册](governance-center.md)了解保留、恢复、可信目录与页面指标。
