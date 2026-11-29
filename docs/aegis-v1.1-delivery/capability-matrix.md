# AEGIS v1.1.0 — 12 治理领域能力矩阵

> 状态口径（与 MASTER §十四 一致）：**实现** = 有真实执行路径；**测试** = 有真实子进程/套件证据；
> **独立验证** = 父 Agent 复跑（非第三方）；**Stub** = 仅最小占位，明确标注；**外部依赖** = 需外部工具/服务，已给 fallback 或接口边界。
> 所有 checker 通过统一引擎 `full_registry()` 调度，共用一套 Finding/Gate/风险/审批/证据权威（EQ-05）。

| # | 治理领域 | 能力边界 | 核心实现 | 规则/注册表 | 测试证据 | 状态 |
|---|---|---|---|---|---|---|
| 1 | 架构与模块治理 | 模块角色/职责/边界/依赖方向/循环/漂移/公共接口/数据所有权/ADR 关联 | `core/architecture/roles.py`、`scripts/arch-role-check.py`；复用 `scripts/arch-check.py` | ARCH-001/002/003；`registries/architecture.yaml`、`role-policy.yaml` | `test_arch_role_check.py` 46 OK；`test_arch_check.py`、`test_module_topology_b2.py` | 实现+测试；自定义角色支持；漂移对比快照（无自动快照轮转，见 Backlog） |
| 2 | 业务规则治理 | 不变量注册/唯一归属/状态机转换/权限/事务边界/跨模块流程/代码-测试-接口关联/变更影响/历史维护 | `core/business/*`、`scripts/business-check.py` | `registries/business.yaml`；ADR-0005 | `test_business_check.py` 48 OK | 实现+测试；**变更影响为交集 Stub**（非完整调用图，见 Gaps） |
| 3 | 接口与契约治理 | REST/RPC/DTO/消息事件/DB Schema/文件格式/第三方；唯一标识/消费者/版本兼容/破坏性变更/迁移/影响/关联 | `core/contract/*`、`scripts/contract-check.py`（scan + compare） | `registries/contract.yaml`；ADR-0006 | `test_contract_check.py` 83 OK | 实现+测试；OpenAPI/JSON-Schema/db_schema 深度 diff；RPC/文件/第三方经注册表元数据+JSON-Schema 治理（无协议专用解析器，见 Gaps） |
| 4 | 代码质量治理 | 复杂度/重复/耦合/职责/依赖扩散/**变更耦合**/热点/基线/趋势/退化预警 | `core/quality/*`、`scripts/quality-check.py`；复用 `scripts/health-check.py` | `registries/quality.yaml`；ADR-0007 | `test_quality_check.py` 34 OK（真实临时 git 仓库）；`test_health_check.py` | 实现+测试；变更耦合用真实 Git 历史；**重复检测为有界启发式（已标注）**，复杂度为分支密度代理（非 LOC-only，非完整圈复杂度） |
| 5 | 历史问题与技术债治理 | Finding Lifecycle/债务注册/关联/优先级/责任人/修复条件/复查/例外生命周期/**重新引入检测**/Git-文件-测试-ADR 关联 | `core/debt/*`、`scripts/debt-check.py`；复用 `core/finding/*`、`core/baseline/*` | `registries/debt.yaml`；ADR-0008 | `test_debt_check.py` 60 OK；`test_finding_collision_b1.py`、`test_finding_normalizer.py`、`test_baseline_lifecycle.py` | 实现+测试；复用 afid1 身份（未重造）；迁移/重构不让历史静默消失 |
| 6 | 数据治理 | 表结构映射/数据所有权/DDL 版本/迁移风险/兼容性/事务完整性/迁移验证/失败恢复/删除影响 | `core/security/migrations.py`（DDL 风险）；复用 `scripts/mapper-check.py`、`scripts/asset-check.py`（所有权/资产） | ARCH-003；`registries/security.yaml` | `test_security_check.py`（迁移子集）、`test_mapper_check.py`、`test_asset_check.py` | 实现+测试（DDL 风险/所有权/资产）；**数据删除影响为 Stub**；事务完整性/失败恢复经业务不变量+迁移 rollback 检查间接覆盖（见 Gaps） |
| 7 | 安全治理 | 密钥扫描/依赖漏洞/供应链/权限边界/敏感数据/安全配置/高危代码模式/负向测试 | `core/security/*`、`scripts/security-check.py`；复用 gitleaks（可选） | `registries/security.yaml`、`advisories/sample-advisories.yaml`；ADR-0009 | `test_security_check.py` 42 OK | 实现+测试；gitleaks 缺失→内置模式 fallback（永不静默 PASS）；**通用漏洞情报**，匹配实际依赖才成 Finding；情报库为样例（无自动更新，见 Backlog） |
| 8 | AI/人类行为治理 | 10 阶段统一协议；LOW/MEDIUM/HIGH/CRITICAL 自主度；例外 8 字段；禁止自降风险/绕过 Hook/Gate；AI 不自批高风险 | `scripts/exception-check.py`；复用 `core/engine/risk.py`、`approval.py` | `governance/behavior-protocol.md`、`registries/exceptions.yaml`；ADR-0010 | `test_exception_check.py` 50 OK | 实现+测试；协议文档与引擎语义一致 |
| 9 | 风险分级 | 动态分级；硬触发器取最高档；执行 Agent 不可自降 | `core/engine/risk.py` | `policies/risk-tiering.yaml` | `test_engine.py`（风险子集） | 实现+测试；实测 CRITICAL/HIGH 触发器不可被 LOW 提案覆盖 |
| 10 | 审批治理 | 统一审批接口；8 字段；HIGH/CRITICAL 需 HUMAN；AI 不自批 | `core/engine/approval.py` | ADR-0004/0010 | `test_engine.py`（审批子集） | 实现+测试；`AI_CANNOT_APPROVE_HIGH_RISK`/`AI_SELF_APPROVAL_FORBIDDEN` 真实生效 |
| 11 | 证据与审计（统一执行） | 统一入口/配置加载/适用性/调度/增量+全量/统一 Finding/Gate/Trace/证据/历史比较/架构知识同步/文档影响 | `core/engine/*`、`scripts/aegis.py`、`scripts/gate-check.py`、`scripts/trace-gen.py` | `governance/registry.yaml`；ADR-0004 | `test_engine.py` 28 OK、`test_engine_integration.py` 7 OK | 实现+测试；6 态 Gate（PASS/REVIEW/FAIL/BLOCKED/UNKNOWN/SKIPPED）；fail-closed；**文档影响检查/架构知识同步为最小实现**（见 Gaps） |
| 12 | 安装与工程交付 | 安装入口/初始化/配置模板/校验/环境诊断/版本锁定/升级检查/迁移/干跑/备份/回滚/文档同步/多语言接口/CI-Hook 模板 | `core/install/*`、`scripts/aegis-install.py`、`templates/*` | ADR-0011 | `test_install.py` 35 OK（真实临时目标项目） | 实现+测试；保护已有 AGENTS.md/Hook/配置；升级默认干跑+备份+失败回滚 |

## 统一性保证（MASTER §七 / §十二）
- **单一权威**：Finding 身份 = `core/finding`（afid1）；Gate 分类 = `gate-check.classify_gate`；风险 = `risk-tiering.yaml`；审批 = `engine/approval`。各领域 checker 不自造平行体系。
- **统一执行**：`aegis run` → `run_governance` → `full_registry()`（core 4 + domain 7）→ 同一 scheduler/classifier → 同一 aggregate_gate → 同一 evidence/trace。
- **项目差异只经配置**：领域注册表均为项目侧 `<project>/.aegis/governance/registries/*.yaml`，Core 无业务/框架硬编码。
