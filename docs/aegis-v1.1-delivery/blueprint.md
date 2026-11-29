# AEGIS v1.1.0 — Universal Governance Blueprint

## 1. 定位与边界（MASTER §三）
AEGIS 是**工程治理系统**，骑在 Hermes 运行引擎之上。Hermes 负责模型调用/Agent 生命周期/工具执行/子 Agent/会话/记忆/Hook/权限审批/任务调度；AEGIS 负责工程规则/架构知识/模块职责/业务规则/数据与接口契约/代码质量/历史问题/技术债/变更风险/治理执行策略/Finding/Gate/证据与审计。AEGIS **不**重复建设运行时能力，通过标准化接口（CLI + 证据 JSON + Trace）与 Hermes 集成。

## 2. 分层架构（MASTER §六）

```mermaid
flowchart TB
  subgraph Hermes["Hermes 运行引擎（不在本仓库）"]
    H[模型/Agent/工具/Hook/审批/调度]
  end

  subgraph Contract["Project Contract（项目侧，仅配置表达差异）"]
    PC["aegis-project.yaml<br/>模块/角色/技术栈/治理模式"]
    REG["governance/registries/*.yaml<br/>architecture/business/contract/quality/debt/security/exceptions"]
  end

  subgraph Policy["Policy（通用规则）"]
    RR["governance/registry.yaml<br/>EQ/UER/ARCH 规则索引"]
    RP["policies/risk-tiering.yaml<br/>硬触发器→风险档"]
    ROLE["governance/role-policy.yaml"]
    ADV["governance/advisories/*.yaml"]
    BP["governance/behavior-protocol.md"]
  end

  subgraph Core["Core（通用治理核心，无栈 specifics）"]
    ENG["core/engine<br/>registry/scheduler/run/risk/approval/evidence/result"]
    FD["core/finding（afid1 身份）"]
    BL["core/baseline（生命周期）"]
    LD["core/loader + validator + models"]
    DOM["core/{architecture,business,contract,quality,debt,security,install}"]
  end

  subgraph Adapter["Adapter / Profile（栈适配）"]
    SCR["scripts/*-check.py<br/>arch/mapper/asset/health/arch-role/business/contract/quality/debt/security/exception"]
    CLI["scripts/aegis.py（统一入口）<br/>scripts/aegis-install.py"]
    PROF["governance/profiles/*"]
  end

  H -->|调用 CLI / 读证据| CLI
  CLI --> ENG
  ENG --> LD
  ENG -->|full_registry 调度| SCR
  SCR --> DOM
  SCR --> FD
  ENG --> FD
  ENG --> BL
  ENG --> RP
  SCR --> RR
  SCR --> REG
  SCR --> PC
  DOM --> ROLE
  DOM --> ADV
  ENG -->|Gate/风险/审批/证据/Trace| OUT["assessments/governance/evidence.json<br/>traces/*.yaml"]
  OUT --> H
```

**层间约束**：Java/Vue/Python 等具体实现只在 Adapter/Profile 与项目配置；Core 不含栈硬编码。项目差异只经 Project Contract 表达，不改 Core（MASTER §六/§七）。

## 3. 统一执行链路（真实路径，非 Shell 包装）

```
aegis run --config <p>/.aegis/aegis-project.yaml [--only ids] [--tier T] [--trigger K] [--principal AI|HUMAN] [--evidence out]
  └─ core/engine/run.py::run_governance
       1. load_config_or_raise（core/loader，统一配置加载 + 校验）
       2. technology 适用性投影（mappingproxy 安全 .get）
       3. full_registry()（core 4 + domain 7）→ schedule_checkers
            └─ run_checker：真实 subprocess（python3 <script> scan --config …）
                 └─ classify_gate（复用 gate-check，EQ-05 单一权威；BLOCK→FAIL 归一）
                 └─ artifact execution_status 覆盖：BLOCKED/UNKNOWN/SKIPPED/REVIEW
                 └─ fail-closed：required 缺工具/崩溃/超时→BLOCKED；scan 零文件→BLOCKED
       4. aggregate_gate（BLOCK>BLOCKED>FAIL>UNKNOWN>REVIEW>PASS）
       5. assess_risk（取最高档，不可自降）
       6. validate_approval（HIGH/CRITICAL 需 HUMAN；AI 不自批）
       7. build_evidence + make_trace_id → evidence.json / trace
  退出码：0 PASS/REVIEW/SKIPPED · 2 FAIL · 3 BLOCKED/UNKNOWN · 4 审批未满足 · 1 配置/用法错误
```

## 4. 最终模块职责与依赖关系（ deliverable #3）

| 模块 | 职责（单一） | 显式依赖 | 被谁消费 |
|---|---|---|---|
| `core/loader`,`validator`,`models` | 配置加载/校验/数据模型 | PyYAML | engine、所有 checker、install |
| `core/finding` | Finding 身份（afid1）与归一 | models | engine、debt、各 checker |
| `core/baseline` | 基线生命周期/历史比较 | finding | arch/asset/mapper、engine |
| `core/engine/registry` | checker 声明（core+domain） | — | run、scheduler、CLI |
| `core/engine/scheduler` | 真实子进程调度+fail-closed | registry、result、gate-check | run |
| `core/engine/risk` | 动态风险分级 | risk-tiering.yaml | run、exception-check |
| `core/engine/approval` | 审批校验（AI 不自批） | risk | run、exception-check |
| `core/engine/evidence`,`result` | 证据/Trace/Gate 聚合 | finding | run、CLI |
| `core/engine/run` | 编排（唯一执行入口） | 以上全部 | CLI |
| `core/architecture` | 角色模型/方向/漂移 | models、finding | arch-role-check |
| `core/business` | 不变量/状态机/归属/关联/影响 | models、finding | business-check |
| `core/contract` | 契约注册/spec diff/消费者影响 | models、finding | contract-check |
| `core/quality` | Git 变更耦合/热点/重复/复杂度/基线 | models | quality-check |
| `core/debt` | 债务生命周期/重新引入/关联 | finding | debt-check |
| `core/security` | 密钥/通用情报/高危模式/迁移风险 | models、finding | security-check |
| `core/install` | 脚手架/诊断/版本锁/升级回滚 | loader、validator | aegis-install |
| `scripts/*-check.py` | 栈适配 checker（薄壳，逻辑在 core） | 对应 core 包 | scheduler |
| `scripts/aegis.py` | 统一 CLI（薄适配） | engine | Hermes/用户 |
| `scripts/gate-check.py` | Gate 分类权威（冻结契约） | — | scheduler、Hook/CI |

**依赖方向**：Adapter→Core→(Policy/Contract 数据)；Core 不反向依赖 Adapter；领域包彼此隔离（无共享 schema 耦合），仅共用 finding/models 权威。无循环依赖（arch-check ARCH-001 持续检测）。

## 5. 新增抽象的正当性（MASTER §七 六问，以 full_registry 为例）
1. 解决什么真实问题：让 11 个 checker 经**一个** Gate/风险/审批/证据体系执行，而非 11 套平行体系。
2. 现有能力为何不够：default_registry 仅 core-4，域 checker 落地后需统一调度入口。
3. 谁负责：`core/engine/registry`。
4. 消费者：`run_governance`、`aegis status`、Hermes。
5. 怎样测试：`test_engine_integration.py`（组合/ opt-in SKIPPED / fail-closed BLOCKED / CLI 列 11）。
6. 怎样演进：新增域 = 一条 CheckerSpec + 一个脚本，无需改编排分支。
