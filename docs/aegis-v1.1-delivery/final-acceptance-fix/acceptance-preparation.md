# 最终独立验收准备报告（提交 ChatGPT 独立验收）

验收对象：AEGIS v1.1.0 第一轮 Batch Build 最终验收整改（R1–R5）。
验收方：ChatGPT（独立）。本包提供可复核证据，**不声称已通过第三方验收**。

## 复核入口

- 分支 `feature/aegis-v1.1-workflow-readiness`，最终代码 HEAD `de06bc604d4ec2ab58d17132d7028bef90bfbcac`（交付文档提交随后追加）。
- 基线 `667679c552029f4198da9720ac1202fc1a907983`；`git log --oneline 667679c..HEAD` = 6 整改提交 + 交付文档提交。
- 整改 `git diff --stat 667679c..de06bc6` = 40 文件（core/scripts/schema/templates/tests）；交付文档另计。
- ADR-0013；本目录 5 份报告 + 更新后的 known-gaps / backlog / commit-list。

## 逐项验收对照（卡片 R1–R5）

### R1 风险识别与人工审批闭环 — ✅ 已修复并真实测试
- 自动识别入口 `identify_change_risk`（git 文件/diff/模块边界/DDL/DML/契约/安全配置/
  生产/不可逆）→ 对应 risk-tiering.yaml；floor 语义，Agent 不可降级。
- 策略缺失/损坏/重复 Key/未知档位/未知触发器/非法 proposed_tier → BLOCKED；
  空策略不产生可信 LOW。
- CLI 完整 ApprovalRecord（applicant/owner/scope/reason/risk/compensation/approver/
  review_condition/approver_principal/approved_at）；HIGH/CRITICAL 必须 HUMAN；
  AI 自批/伪造/过期/范围不符拒绝；绑定 project/task/tier/scope。
- 测试：36 新测全绿 + 真实 CLI CRITICAL→exit 4。

### R2 统一引擎证据可信度 — ✅ 已修复并真实测试
- run_id；Checker 记录含 run_id/checker_id/project_id/execution_status/started_at/
  completed_at/exit_code/artifact_path/artifact_digest。
- 运行前隔离旧 Artifact（保留历史）；运行后验证新鲜度/身份/完整性/摘要/execution_status。
- 11 checker 统一交付契约；写失败 required→BLOCKED，错误进 result+Trace，
  无 WARNING-后成功退出。
- 调度器验证退出码/身份/新鲜度/完整性/execution_status/扫描数；不可信永不 PASS。
- 测试：22 新负向测（11 场景）全绿 + 真实 Artifact 指纹/身份验证。

### R3 治理域采纳与缺失区分 — ✅ 已修复并真实测试
- 采纳由项目治理配置（adopted_domains / 注册表存在）决定，非 Agent 临时决定。
- 未采纳→SKIPPED；已采纳正常→执行；已采纳+不存在/失败/注册表损坏→BLOCKED；
  未知 checker→BLOCKED。required/adopted 分离；default_registry 冻结；full_registry 统一。
- 测试：10 新测（7 域 × 6 场景 + 配置驱动 + 未知 checker）全绿。

### R4 注册表统一安全解析 — ✅ 已修复并真实测试
- 统一入口复用 core loader（UTF-8/BOM/语法/重复 Key/递归 Alias/结构/未知字段/类型/
  Schema·Version/路径读取错误/统一错误语义）。
- 覆盖 architecture/business/contract/quality/debt/security/exceptions/role-policy/
  risk-tiering/advisory；关键配置不可信解析→BLOCKED，不转空配置 PASS。
- 测试：17 新测（11 注册表 × dup/alias/bad/missing + 入口错误码）全绿。

### R5 Hook/CI/GitHub 门禁 — ✅ 本地代码级+真实测试 / 🔒 服务端受权限限制
- 本地 Hook：调用统一引擎/传递退出码/阻止 FAIL·BLOCKED·UNKNOWN/无静默绕过/保护用户 Hook。
- CI：统一入口/完整域/阻止失败合并/区分 SKIPPED·PASS/上传证据/Checker 缺失 fail-closed。
- GitHub 服务端：rulesets 确认无（匿名 200 `[]`）；classic protection 401 未确认；
  未做任何修改；正式保护策略+权限+验证方法已提供，待授权。
- 测试：18 新测全绿 + 真实 Hook 运行。

## 统一回归（卡片 §八）
1. 各整改单元独立测试 ✅ 2. 新增负向测试 ✅ 3. 历史回归 ✅ 4. canonical 1366 OK ✅
5. 真实 CLI ✅ 6. 真实 Hook ✅ 7. CI 契约 ✅（代码级）8. Artifact/Trace ✅
9. git 差异/提交范围 ✅ 10. B1–B4/WP-A–I 不破坏 ✅。

## 停止条件（卡片 §十）核对
- 五项整改完成并通过真实测试 ✅
- 停止开发，不启动第二轮 ✅
- 不合并 / 不创建 Release / 不修改 main ✅
- 不擅自修改 GitHub 服务端保护 ✅
- 最终 HEAD + 所有提交推送到现有功能分支 ✅（见 push 证据）
- 完整证据提交 ChatGPT 独立验收 ✅（本包）

## 诚实声明
- 父 Agent 复跑 ≠ 第三方独立验收；ChatGPT 验收状态 = **PENDING**。
- 远程 GitHub Actions CI 实际运行证据本轮未取得（代码级已验证）。
- GitHub classic branch protection 状态因无 auth 未确认（rulesets 确认无）。