# AEGIS v1.1.0 — 使用手册（MASTER §十一.15）

## 0. 前置
- Python 3.10+，PyYAML。仓库根 `.aegis/` 为治理核心；项目侧配置在 `<project>/.aegis/`。
- 可选外部工具：gitleaks（密钥）、mvn/node（栈诊断）。缺失时 fail-closed 或 SKIPPED，不静默 PASS。

## 1. 安装到项目（WP-I）
```
python3 .aegis/scripts/aegis-install.py install --target /path/to/project
```
- 生成 `aegis-project.yaml`（模板）、AGENTS 片段、CI/Hook 模板；**已存在的 AGENTS.md/Hook/配置一律 SKIPPED_EXISTS，不覆盖**。
- 校验：`aegis-install.py validate --config <p>/.aegis/aegis-project.yaml`（真实 core.loader；错误码 REQUIRED_FIELD_MISSING/UNKNOWN_FIELD/SECRET_IN_CONFIG/CONFIG_NOT_FOUND/YAML_PARSE_ERROR）。
- 诊断：`aegis-install.py doctor`（PATH 探测，报缺失工具不崩溃）。
- 版本锁：`aegis-install.py lock` / 升级 `upgrade --dry-run`（默认干跑）→ 备份 → 失败回滚。详见 docs/install.md、docs/upgrade-rollback.md。

## 2. 统一治理执行（WP-H）
```
python3 .aegis/scripts/aegis.py run    --config <p>/.aegis/aegis-project.yaml [--only arch,business] [--mode full|incremental]
python3 .aegis/scripts/aegis.py gate   --config <p>/.aegis/aegis-project.yaml --tier HIGH --trigger public_contract_breaking_change --principal AI
python3 .aegis/scripts/aegis.py status --config <p>/.aegis/aegis-project.yaml
```
- `run`：调度 full_registry（core 4 + domain 7 = 11 checker），产出统一 Gate + 证据。
- `gate`：叠加风险分级与审批校验。`--principal AI` 且 HIGH/CRITICAL → 退出码 4（需 HUMAN 审批，AI 不自批）。
- `status`：列出 11 个 checker 及适用性。
- 证据：`--evidence out.json` 写统一证据包（含 trace_id、各 checker 状态/reason、sha256 指纹）。
- 退出码：0 PASS/REVIEW/SKIPPED · 2 FAIL · 3 BLOCKED/UNKNOWN · 4 审批未满足 · 1 配置/用法错误。
- 输出标记：`AEGIS_PROJECT:` `AEGIS_GATE:` `AEGIS_RISK:` `AEGIS_APPROVAL:` `AEGIS_ISSUES:` `AEGIS_EVIDENCE:`。

## 3. 采纳治理领域（opt-in 注册表）
项目未配置某域注册表 → 该域 SKIPPED(NOT_ADOPTED)，**不产生假 PASS**。按需创建 `<p>/.aegis/governance/registries/`：
| 域 | 注册表 | 示例/说明 |
|---|---|---|
| 架构角色 | `architecture.yaml` + `governance/role-policy.yaml` | module_id→role/responsibilities/public_interfaces；候选角色 Application/Domain/Infrastructure/Integration/Shared·Platform/Entry·Interface，可自定义 |
| 业务规则 | `business.yaml` | 不变量 kind=textual/state_machine/permission/transaction_boundary；唯一归属模块+owner+verification(test/script/manual)+linked_code/tests/apis |
| 契约 | `contract.yaml` | id/kind(rest_api/rpc/dto/message_event/db_schema/file_format/third_party)/version/producer/consumers/spec(OpenAPI/JSON-Schema) |
| 质量 | `quality.yaml` | 耦合/热点阈值；变更耦合用真实 git 历史 |
| 债务 | `debt.yaml` | 优先级/责任人/修复条件/复查时间；关联 Finding/commit/ADR |
| 安全 | `security.yaml` + `advisories/*.yaml` | 通用漏洞情报匹配实际依赖才成 Finding |
| 例外 | `exceptions.yaml` | 8 字段：applicant/owner/scope/reason/risk/compensation/approver/review_condition |

## 4. 单域 checker（也可独立运行）
```
python3 .aegis/scripts/contract-check.py compare --previous old.yaml --current new.yaml   # 破坏性变更+消费者影响
python3 .aegis/scripts/business-check.py scan --config <p>/.aegis/aegis-project.yaml
python3 .aegis/scripts/arch-role-check.py scan --config …
python3 .aegis/scripts/quality-check.py scan --config …
python3 .aegis/scripts/debt-check.py scan --config …
python3 .aegis/scripts/security-check.py scan --config …
python3 .aegis/scripts/exception-check.py scan --config …
```

## 5. 行为协议（WP-G，人与 AI 同一套）
- LOW：AI 自主执行。MEDIUM：自主+加强验证与记录。HIGH：关键操作前请求人工批准。CRITICAL：生产数据/敏感权限/不可逆，必须明确人工批准。
- 执行 Agent **不得自降风险档**；不得改治理配置/跳过 Hook/关闭 Gate 绕过规则；**AI 不得自批自己的高风险例外**。
- 详见 `governance/behavior-protocol.md`。

## 6. 与 Hermes 集成
Hermes 通过 CLI 调用 `aegis run/gate`，读取证据 JSON 与 Trace 做门禁/审批路由。AEGIS 不提供模型调度/Agent 生命周期/记忆——那些由 Hermes 负责（MASTER §三）。
