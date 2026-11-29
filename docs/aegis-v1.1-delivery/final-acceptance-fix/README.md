# AEGIS v1.1.0 — FINAL ACCEPTANCE FIX (R1–R5) 交付包

第一轮 Batch Build 最终验收整改。执行模式 Batch Fix，一次性完成 R1–R5，每项独立提交，
统一全量回归。**不扩大产品范围、不重新设计、不启动第二轮。**

- 仓库：`yuge-demo/aegis`
- 分支：`feature/aegis-v1.1-workflow-readiness`
- 基线：`667679c552029f4198da9720ac1202fc1a907983`
- 最终代码 HEAD：`de06bc604d4ec2ab58d17132d7028bef90bfbcac`（R1–R5 + R2 补；交付文档提交随后追加，见 `git log`）
- 最终验收：ChatGPT 独立验收（**PENDING**，本包为验收准备证据）

## 提交清单（每项整改独立提交）

| 整改 | 提交 SHA | 说明 |
|---|---|---|
| R1 | `56576ebfb8e3d6423559640c21747164a9a16d08` | 风险识别 + 人工审批闭环 |
| R2 | `c17d87749937e97313e297a1feb41c6a3f392333` | 统一引擎证据可信度 |
| R3 | `bc964dcc6e51a23646c334d8957c686fe8c3f985` | 治理域采纳 vs 缺失区分 |
| R4 | `bdb73698a841c0db9b284f111d7d1cb8c8461877` | 注册表统一安全解析 |
| R5 | `56beb4303add506d10bf2b24af2d3a06fb5d76e1` | Hook/CI/GitHub 门禁 |
| R2 补 | `de06bc604d4ec2ab58d17132d7028bef90bfbcac` | 证据包携带 run_id + trace_id |

ADR：`.aegis/governance/adr/ADR-0013-final-acceptance-governance-closure.md`

## 文档索引

| 文件 | 内容 |
|---|---|
| `test-report.md` | 最终完整测试报告（数量/通过/失败/跳过/耗时/退出码） |
| `engine-execution-report.md` | 统一引擎真实执行报告（CLI + 证据/Trace/Artifact） |
| `hook-ci-report.md` | 本地 Hook / CI 代码级验证报告 |
| `github-protection-report.md` | GitHub 服务端保护状态报告 + 正式保护策略（待授权） |
| `acceptance-preparation.md` | 最终独立验收准备报告（六态诚实分类） |
| `../known-gaps.md` | 更新后的 known-gaps（追加 R1–R5 关闭节） |
| `../optimization-backlog.md` | 更新后的 Backlog（追加本轮已解决节） |
| `../commit-list.md` | 更新后的完整提交清单 |

## 最终报告 — 六态诚实分类

### ✅ 已修复并真实测试
- **R1** 自动风险识别（证据驱动 floor，Agent 不可降级）+ 策略 fail-closed + 绑定审批
  （HIGH/CRITICAL 必须 HUMAN，AI 自批/伪造/过期/范围不符拒绝）。36 新测 + 真实 CLI
  CRITICAL→exit 4 验证。
- **R2** run_id + 旧 Artifact 隔离（保留历史）+ 新鲜度/身份/完整性/execution_status/
  扫描数验证；不可信证据永不 PASS（required→BLOCKED，optional→UNKNOWN）；11 checker
  统一交付契约，写失败→BLOCKED。22 新负向测 + 真实 Artifact 指纹验证。
- **R3** 采纳由项目治理配置决定（`adopted_domains` 或注册表存在），required/adopted
  分离；已采纳+缺失/崩溃/损坏→BLOCKED，未采纳→SKIPPED，未知 checker→BLOCKED。
  10 新测（7 域 × 6 场景 + 配置驱动 + 未知 checker）。
- **R4** 10 类注册表统一经 core loader 安全解析（重复 Key/递归 Alias/BOM/语法/结构/
  版本/未知字段/类型/文件错误）fail-closed。17 新测（11 注册表 × dup/alias/bad/missing）。
- **R5（本地 Hook + CI 代码级）** Hook 真实调用统一引擎、传递退出码、阻止
  FAIL/BLOCKED/UNKNOWN/审批、无静默绕过、喂入暂存变更证据、保护用户 Hook；CI 模板
  统一全量入口 fail-closed + 证据上传 + 稳定 status-check 名。18 新测 + 真实 Hook 运行。

### ⚠️ 已修复但未（远程）验证
- R5 CI 模板已在**代码/契约级**验证（解析 + 步骤断言 + 本地真实引擎），但**未在真实
  GitHub Actions runner 上执行**（需推送后触发，属远程 CI 运行）。

### 🔒 受外部权限限制
- **R5-C GitHub 服务端保护读取**：`gh` 未认证；classic branch protection 匿名读取
  返回 **401 Requires authentication**，无法确认 main/功能分支保护与 Required Status
  Checks。Repository **rulesets 匿名可读 = `[]`（确认无 ruleset）**。
- 任何服务端保护/Ruleset/Required Status Checks/管理员绕过的**修改**均需仓库管理员
  授权——本轮**未做任何修改**（卡片安全限制）。

### ⏳ 尚未完成
- GitHub 服务端强制门禁的**实际启用**（等待管理员授权；完整方案见
  `github-protection-report.md`）。
- 远程 GitHub Actions CI 的实际运行证据。

### ⚡ 仍然存在的风险
- classic branch protection 状态未确认（无 auth）；在启用服务端保护前，本地 Hook/CI
  不等于服务端强制（已如实报告，不冒充）。
- 既有 D1–D4（见 known-gaps.md）：Pyright 连字符脚本告警（环境性）、6 跳过用例环境
  波动、启发式准确率待校准、opt-in 域采用引导。
- CI 模板风险审批交互：HIGH/CRITICAL 变更在 CI 会要求审批证据（exit 4 fail-closed），
  项目需配置审批来源；这是设计内的 fail-closed，非缺陷。

## 安全边界（未触碰）
- 未修改 `main`（`github/main`=`39626a0742eb6eb00f143c9f37dac47e782877c2` 不变）。
- 未移动/覆盖 `aegis-v1.0.0` Tag（`220e326492ba634846e19f3be83fe0023587a3a7` 不变）。
- 未合并、未创建 Release Tag、未修改 GitHub 服务端保护设置。
- 未触碰其他会话未提交文件（`.aegis/.aegis/` 保持未跟踪，diff 命中 0）。
- 未改 afid1 算法、冻结 core/finding、gate-check 分类契约、既有 Hook/CI 契约。