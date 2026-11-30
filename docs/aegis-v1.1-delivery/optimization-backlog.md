# AEGIS v1.1.0 — Optimization Backlog（MASTER §二.6 / §十）

> 非阻塞优化统一登记于此，**本轮不擅自扩大范围**，不自动启动第二轮。
> 每项含：问题/证据、影响、建议。安全/数据完整性/Gate 静默放行/Finding 身份/核心行为/严重兼容/关键测试缺失**不在此列**（那些必须本轮立即解决，已解决）。

| ID | 问题 / 证据 | 影响 | 建议（第二轮） | 优先级 |
|---|---|---|---|---|
| OB-01 | 重复检测为有界启发式（`core/quality/duplication.py`，标 heuristic） | 近似克隆漏报/误报 | 集成 PMD-CPD / jscpd 成熟克隆检测 | 中 |
| OB-02 | 复杂度为分支密度代理（`core/quality/complexity.py`） | 与工业圈复杂度不可直比 | 接 radon / lizard | 中 |
| OB-03 | 业务变更影响为交集 Stub（`core/business/impact.py`） | 间接跨模块影响漏报 | 调用图/依赖图传播 | 高 |
| OB-04 | 数据删除影响为危险模式识别（`core/security/migrations.py`） | 删除下游消费影响需人工 | 结合所有权图做删除传播 | 高 |
| OB-05 | 漏洞情报为样例库，无自动更新 | 情报时效性 | 接 OSV/NVD feed，匹配实际依赖 | 中 |
| OB-06 | RPC/文件/第三方无协议专用 diff 解析器 | 这些 kind 破坏性检测靠 schema/元数据 | gRPC/protobuf/Avro 解析适配 | 中 |
| OB-07 | 架构漂移对比单一快照，无历史轮转 | 无法回溯多版本漂移轨迹 | 快照链 + 自动轮转 | 低 |
| OB-08 | 契约迁移策略仅检测+建议，不自动执行 | 迁移需人工 | 迁移脚本生成/干跑 | 中 |
| OB-09 | 证据包无外部签名/时间戳 | 防篡改仅内容指纹 | 签名/透明日志 | 低 |
| OB-10 | 文档影响检查/架构知识同步为最小实现 | 文档同步靠 Agent/人审 | 文档-代码映射 checker | 中 |
| OB-11 | 跨语言 profile 仅 Java/MyBatis/Vue 完善 | Python/Go 等仅通用接口 | 补栈 profile | 中 |
| OB-12 | Pyright LSP 连字符脚本 import 解析告警（环境性） | 仅 IDE 体验，运行时已验证 | 统一 sys.path bootstrap / 包化脚本 | 低 |
| OB-13 | 领域注册表 opt-in，未配置项目该域不治理 | 采用引导不足 | 安装时按栈推荐注册表脚手架 | 中 |
| OB-14 | 质量/影响启发式准确率未校准 | 误报率未知 | 用真实项目样本校准阈值 | 中 |
| OB-15 | GitHub 服务端保护未启用（rulesets 确认无；classic protection 无 auth 未确认） | 本地 Hook/CI 不等于服务端强制 | 管理员授权后按 github-protection-report.md 启用 branch protection/ruleset + required check `aegis` | 高 |
| OB-16 | 远程 GitHub Actions CI 实际运行证据未取得 | CI 模板仅代码级验证 | 推送触发后采集真实 job 运行/证据上传记录 | 中 |
| OB-17 | CI 审批来源未集成 | HIGH/CRITICAL 变更在 CI 要求审批证据（exit 4 fail-closed） | 接入审批记录供给（如绑定 ApprovalRecord 来源） | 中 |
| OB-18 | 外部审批服务（独立签发端）未接入 | 人工批准/私钥签发/责任人记录在外部系统；本轮仅 env/受保护文件接口边界 | 集成独立 Approval Issuer 服务（展示真实变更→收集人工批准→签发→供信任根/凭证） | 高 |
| OB-19 | 人类身份认证（自然人↔公钥）未接入 | Ed25519 仅证明私钥持有，不证明自然人身份 | 外部审批端做身份认证（SSO/实名）并把公钥绑定到可信自然人 | 高 |
| OB-20 | 信任根/防重放账本为受保护文件实现 | 生产级防篡改/可用性不足 | 接 KMS / OS keychain 信任根 + 外部持久化审批账本（事务/审计/高可用） | 中 |
| OB-21 | F1 runner secret 的平台级保护依赖部署（CI protected variable / root-owned 受保护文件） | 若 secret 可被 Agent 步骤读/覆盖，attestation 边界失效 | CI 平台强制 protected variable / 受保护文件注入 secret，Agent 步骤不可读改；部署校验来源约束 | 高 |

## 本轮已立即解决（非 Backlog，符合"不能延期"清单）
- Gate 静默放行风险：scheduler fail-closed（缺工具/崩溃/超时/零扫描→BLOCKED，非 PASS），6 态语义齐全，真实测试。
- Finding 身份破坏：复用 afid1，未改算法；历史问题迁移/重构不静默消失（debt reintroduction 检测）。
- 核心行为错误：WP-H 零值短路缺陷（`scanned_files==0` 被当 falsy）已修为显式 `is None` 三级回退。
- 兼容性：default_registry 核心四冻结契约保持不变（test_engine.py:74 原样通过）；新增 full_registry 不破坏既有。
- 关键测试缺失：B4 `<foreach>`/复杂 `<trim>` 收尾 + 数量口径 103+19=122 已补（349f880）。

## FINAL ACCEPTANCE FIX（R1–R5）本轮已立即解决（非 Backlog）
- R1 风险自降绕过审批：证据驱动 floor + 策略 fail-closed + 绑定 HUMAN 审批（AI 自批拒绝）。
- R2 旧 Artifact 伪造 PASS：run_id 隔离 + 新鲜度/身份/完整性验证 + 写失败 BLOCKED。
- R3 已采纳域静默跳过：采纳由项目配置决定，缺失/失败/损坏→BLOCKED，未知 checker→BLOCKED。
- R4 注册表解析不一致：统一 core loader 安全入口，重复 Key/递归 Alias 等 fail-closed。
- R5 本地 Hook/CI 契约：喂暂存证据、退出码传播、fail-closed、保护用户 Hook、证据上传。
- 证据包/Trace 现携带 run_id + trace_id（de06bc6），CI 上传证据可追溯到具体执行。

> 仍留 Backlog：OB-13（opt-in 采用引导）；新增 OB-15（GitHub 服务端保护启用，待管理员授权）；
> OB-16（远程 CI 实际运行证据）；OB-17（CI 审批来源集成，HIGH/CRITICAL 变更的审批证据供给）。

## FINAL R1-B TRUST ROOT CLOSURE（基线 56841e5）本轮已立即解决（非 Backlog）
- R1-B-01 项目内信任根可被 Agent 替换：信任根外置（env/项目外受保护文件），项目 yaml 仅声明，缺失/损坏 fail-closed。
- R1-B-02 审批绑定任意字符串/变更后可重放：16 字段签名 + 真实 change_digest（排除引擎产物）+ 变更即失效 + 强制非空绑定。
- R1-B-03 时间退化/未来时间/超期：时区感知严格校验 + 显式时钟偏差 + 有效期上限 + 过期拒绝。
- R1-B-04 项目内 JSON 防重放/重复消费/撤销缺失：项目外受保护账本 + 唯一 approval_id/单次 nonce + 撤销 + 消费审计 + fail-closed。
- R1-B-05 执行 Agent 可取签发能力：issue_signed_approval 定位 Issuer，执行端无私钥；Ed25519≠自然人身份。

> 仍留 Backlog（外部能力，未冒充完成）：OB-18（外部审批服务集成）；OB-19（人类身份认证）；
> OB-20（KMS/OS keychain 信任根 + 外部持久化账本）。OB-15/16/17 沿用。

## FINAL TRUST BOUNDARY HARDENING（F1/F2/F3，基线 6e96a67）本轮已立即解决（非 Backlog）
- F1 信任来源替换：attested TrustContext（HMAC + 受保护 runner secret）+ 来源约束（项目外/权限/owner/身份）+ 账本引用取自 attested bundle；不可验 → fail-closed。
- F2 并发重放：SQLite `BEGIN IMMEDIATE` + 唯一约束，检查消费同事务，撤销优先，写失败回滚；真实多进程恒 1 胜者，崩溃回滚，跨重启识别。
- F3 变更摘要遗漏：逐文件内容 manifest（含未跟踪/二进制/模式）入 digest；TOCTOU 重采 + 不可读 → uncertain；Git 失败绝不出可信 LOW；引擎产物排除。

> 仍留 Backlog：OB-18/19/20（外部审批服务/人类身份/KMS 与高可用账本）；新增 OB-21（runner secret 平台级保护部署）；OB-15/16/17 沿用。
> F2 账本生产级高可用/外部持久化并入 OB-20；F3 非数据库级强一致快照以 uncertain fail-closed 兜底（known-gaps M3，非阻塞）。

## UNIFIED TRUST & EVIDENCE CLOSURE（v1.1.0）新增 Backlog（非阻塞，普通优化）
- OB-22 Checker 覆盖矩阵精细化：当前适用范围以 suffix 矩阵表达；后续可按 module kind / 框架适配器
  细化每个 Checker 的真实适用 glob，并在证据中输出逐文件 covered/uncovered 明细（已记录 uncovered_count）。
- OB-23 远程 Trusted Workflow 验证：管理员合并 workflow 到默认分支后，采集真实 workflow_run 运行证据
  （上游 conclusion 交叉验证、PR API 身份、隔离 root），补 WP-07 远程实证（known-gaps M6）。
- OB-24 全量 Manifest 性能：超大源码树的全量哈希 + 前后双快照成本随文件数线性增长；后续可增量哈希 /
  缓存（不削弱 TOCTOU fail-closed 语义）。
- OB-25 source_integrity 与 Artifact Contract 形式化 Schema：当前为加性 dict 字段；后续可纳入统一
  Schema 校验器（保持加性、不破坏历史消费者）。
> 沿用 OB-15/16/17/18/19/20/21。本轮新增 OB-22/23/24/25 均为普通优化，不造成虚假 PASS/数据损坏/权限绕过/主链路不可用，故不纳入本轮修复。

## WP-11 最终 Gate 完整性收口（基线 1fa8039 → 7da280e）
- F1/F2/F3 三个 Gate 级完整性缺口已**立即修复**（非 Backlog）：完整 PR 身份强制、预期 Checker 完整性、
  扫描覆盖证据强制化。详见 known-gaps §N 与 unified-trust-evidence-report §6。
- OB-22 部分推进：checker scope 已对齐生产真实扫描集 + scanned_paths 强制 + 逐 checker applicable/covered/
  uncovered_count 输出；剩余「按 module kind/框架适配器的精确 glob + 逐文件明细」仍为普通优化，沿用 OB-22。
- 本轮无新增 Backlog：F1/F2/F3 均属会造成虚假 PASS 的 Gate 级缺口，已纳入本轮修复并关闭；
  其余（远程 Actions OB-23、Manifest 性能 OB-24、形式化 Schema OB-25）沿用，不纳入本轮。

## WP-12 最终 Scheduler SKIPPED 集成收口（基线 bc780fc → e39594c / f2fb80a）
- 空适用范围闭环已**立即修复**（非 Backlog）：两种 SKIPPED 区分、可信 primary scope 裁决、Source Pipeline
  四类区分与三态终判、非空范围 fail-closed。详见 known-gaps §O 与 unified-trust-evidence-report §7。
- OB-22 部分推进：新增 primary applicable scope（mapper resources XML 精确化）裁决空范围；剩余「按
  module kind/框架适配器的精确 glob + 逐文件明细」仍为普通优化，沿用 OB-22（known-gaps M11）。
- 本轮无新增 Backlog：空适用范围误判（伪造空范围/删 Outcome/Artifact/Manifest 绕过）属会造成虚假 PASS 的
  Gate 级缺口，已纳入本轮修复并关闭；OB-23/24/25 及其余沿用，不纳入本轮。

## WP-13 生产就绪收口（基线 0ff9cd3）
- WP-01/02/03/04/05 均**立即修复**（非 Backlog）：asset 双根写入、baseline 合法 SKIPPED、
  baseline-aware gate、E2E 强化、workflow 收敛。详见 known-gaps §P 与 report §8。
- 新增 Backlog：OB-26 Fork PR 支持、OB-27 observe 观测面细化、OB-28 主范围精确化（沿用 OB-22）。
> 沿用 OB-15..OB-25；新增 OB-26/27/28 均为普通优化，不造成虚假 PASS/数据损坏/权限绕过/主链路不可用。
