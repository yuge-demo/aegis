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