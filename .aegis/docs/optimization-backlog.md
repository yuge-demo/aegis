# Optimization Backlog — 第二轮（本轮明确不做）

卡 §1/§13：本轮只解决实际运行阻塞及同步前必要问题，**不启动第二轮优化**。
以下记录为 backlog，不在本轮交付范围，供后续独立授权批次处理。

## B-1 真实 CI 落地验证
- 在真实 GitHub 仓库 provision protected environment `aegis-trusted`，跑通
  `runners/github-actions/aegis-trusted-approval.yml`（fork PR → 不可信 agent job → 受保护 gate job）。
- 将四套 E2E Fixture 纳入 CI matrix（Linux/macOS），验证 mtime/git 依赖跨环境稳定性。

## B-2 外部身份 / KMS 接入
- Trusted Runner 接入外部身份认证与 KMS（当前 DEV-ONLY 隔离强度）。
- 生产级可信审批端硬化（项目外 trust store 的真实攻击面验证）。

## B-3 Baseline 生命周期增强
- COMPARE 的 EXPANDED / UNKNOWN 状态在真实 Fixture 中的端到端演示（本轮以 NEW/EXISTING/UNCHANGED/NOT_COMPARABLE 为主）。
- Review 调整留痕的 UI/CLI 交互完善。
- 历史 Baseline 版本回滚的 CLI 入口。

## B-4 运行态治理
- canonical SKIPPED 环境相关 skip 的确定性收敛（6/7 波动）。
- quarantine 策略可配置化。

## B-5 文档与蓝图
- 如后续模块拓扑变更，更新 Universal Governance Blueprint。
- ADR-0013 PRE-SYNC addendum 的独立验收闭环（ChatGPT 验收后转 Accepted-final）。

> 以上均需独立 Task Context + 风险分级 + 授权，不得在本轮擅自展开。

## WP-13 新增 Backlog（非阻塞，普通优化）
- **OB-26 Fork PR 支持**：当前部署版对 fork PR 显式 `FORK_PR_UNSUPPORTED` fail-closed；
  后续可设计 fork 安全模型（head repo 校验、双 checkout 隔离、权限最小化）再放开（known-gaps M13）。
- **OB-27 observe 观测面细化**：observe 模式可输出 NEW/EXISTING/EXPANDED/RESOLVED 的逐项明细
  与趋势，供接入期治理看板使用（不改变 gate 语义）。
- **OB-28 主范围精确化**：沿用 OB-22，按 module kind/框架适配器给出逐文件 covered/uncovered。
> 沿用 OB-15/16/17/18/19/20/21/22/23/24/25。本轮新增 OB-26/27/28 均不造成虚假 PASS/数据损坏/
> 权限绕过/主链路不可用，故不纳入本轮修复。