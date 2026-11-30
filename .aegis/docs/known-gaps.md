# Known Gaps — AEGIS v1.1 PRE-SYNC

按卡 §11 要求明确区分：已实现 / 已测试 / 已通过真实 Fixture / 需要外部权限 / 仍未接入。

## 已实现 + 已测试 + 已通过真实 Fixture
- WP-01 统一 Artifact Contract（单一权威路径 + containment + 迁移识别）。
- WP-02 审批闸门 Baseline 生命周期（PROPOSE/REVIEW/APPROVE/APPLY/COMPARE）+ 接入 run。
- WP-03 Runtime Path Registry + 运行态隔离。
- WP-04 脚手架 `.aegis/.gitignore` 幂等安全合并。
- WP-06 ledger 并发/重放错误语义区分。
- WP-08 真实 Java+MyBatis 四套 E2E Fixture（13 用例）+ 主链路 hook 修复。
- 真实主链路：清洁项目 PASS/LOW、历史债务项目受控 Baseline 区分新增/历史、清洁提交 hook 放行、故障 fail-closed。
- canonical 1628 测试 0 失败（详见 delivery-report §1）。
- **FINAL WP-05 工作流安全边界**：可信 Core 固定 ref + PR 数据隔离 + fail-closed 守卫；
  14 新测试（8 静态边界 + 4 守卫真实子进程 + 2 缺失 Runner HIGH/CRITICAL BLOCKED 真实引擎子进程）；
  canonical 全量 **1642 OK（skipped=6）**，1628 历史保留。
- **WP-05 FINAL TRUSTED EXECUTION CLOSURE（本轮，最终 SHA `3d3ac18`）**：
  - P0-A 双根架构（engine/source/runtime/trusted_config 四根拆分）+ 6 个源码树 scanner 切 `cfg.scan_root`、
    5 个 registry/声明图 checker 保持可信根；Source Adapter + Source Gate（扫描完整性 + 攻击 21–28）。
  - P0-B 可信 workflow 迁移 `workflow_run`（默认分支权威，T7.1）+ workflow_run 溯源守卫 + 上游 artifact
    白名单纯数据守卫（T6.4/T6.1/T7.4）；PR 准备 workflow 无 secrets。
  - 三套 Fixture 端到端真实引擎证明（正常/恶意/空 PR）+ 双根 ad-hoc 16/16。
  - canonical 全量 **1680 OK（skipped=6）**，1642 历史保留。详见 `docs/wp05-final-delivery-report.md`。

## 已实现 + 已测试，但仅静态/本机验证（需真实环境复验）
- **WP-05 GitHub Actions Trusted Runner 工作流**：FINAL WP-05 已补工作流安全边界的真实本机验证
  （守卫脚本真实 git 子进程 + 缺失 Runner HIGH/CRITICAL BLOCKED 真实引擎子进程 + 静态边界断言），
  但**仍未在真实 GitHub Actions 环境执行**（需真实仓库 protected environment，本机无法 provision）；
  **不宣称已完成远程 CI 验证**。
- **E2E 13 用例**：依赖 mtime 新鲜度与真实 git，仅本机多次全绿；CI/其他环境稳定性待真实 CI 验证。
- canonical SKIPPED 计数在 6/7 间波动系环境相关 skip（`skipIf/skipUnless`），非测试不稳定。

## 需要外部权限（本轮未接入，给出部署步骤）
- **外部身份认证 / KMS**：Trusted Runner 保持未接入；部署步骤见 `docs/trusted-runner-manual.md`。
- **GitHub protected environment `aegis-trusted`**：需仓库管理员配置环境保护规则与必需 reviewers。
- **生产级可信审批端**：本地 Runner 仅作开发验证（DEV-ONLY 隔离强度），不冒充生产可信审批端。

## 仍未接入 / 明确不做（本轮边界）
- 第二轮优化（见 `optimization-backlog.md`）——本轮只解决运行阻塞与同步前必要问题。
- budget-server / zichan-0324 业务同步——卡 §13 明确不做。
- 嵌套 `.aegis/.aegis/` 归属未确认——保留并报告（WP-07），未打开、未删除。

## 条件项（如需）
- **Universal Governance Blueprint**：本轮无结构性蓝图变更（Runtime Path Registry 与
  Artifact Contract 均为 additive，未改模块拓扑/依赖图），故标记 N/A，不新建蓝图文档。

## 保护项状态
- main `668b296` 未修改；Tag `aegis-v1.0.0` `220e326` 未移动；未合并/发布；
  未触碰业务项目；历史 Finding/Baseline/ADR/Trace/Artifact 未删除。
- 远端 main（github `39626a0`）与本地 snapshot 差异为既有状态，本轮仅推送 feature 分支，未修改远端 main/tag。

## WP-13 生产就绪收口（基线 `0ff9cd3`）仍存边界（诚实披露，非阻塞）
- **M12 observe 放宽为显式 opt-in**：为避免静默降低既有门禁，`governance.mode: observe` 仅在
  `governance.observe_non_blocking: true`（加性，默认 false）时把普通 core finding 降为 REVIEW；
  未 opt-in 的既有项目保持原严格门禁。这是「默认值必须兼容既有项目、不允许静默放宽」的落地方式。
- **M13 Fork PR 暂不支持**：部署版 trusted gate 对 head repo ≠ base repo 显式
  `FORK_PR_UNSUPPORTED` fail-closed 并披露，不会静默误识别；支持 Fork 需后续设计（OB-26）。
- **M14 远程 GitHub Actions 仍未验证**：workflow_run 需工作流文件存在于默认分支，需管理员合并；
  本轮仅静态一致性检查，不声称远程运行结果（沿用 M6/OB-23）。
- **M15 主范围为后缀/路径近似**：WP-12 primary scope 仍为后缀+resources 路径近似；逐文件精确
  glob 沿用 OB-22，不造成虚假 PASS。
- **M16 外部信任根未接入**：外部审批服务 / KMS / 人类身份仍缺（OB-18/19/20）；期间 HIGH/CRITICAL
  保持 BLOCKED。