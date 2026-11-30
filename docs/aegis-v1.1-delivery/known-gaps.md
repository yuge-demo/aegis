# AEGIS v1.1.0 — 已知问题与未完成能力清单（MASTER §十一.19 / §十二 / §十四）

> 诚实披露。区分：**Stub**（最小占位，已标注，非完整实现）、**外部依赖未接入**（有接口边界/fallback）、**设计有但本轮未实现**、**仍存风险**。
> 凡标 Stub/未实现者，**不**计入"已真实实现"，不以设计文档冒充实现（MASTER §十一）。

## A. Stub / 最小占位（有真实执行路径但能力有界）
| 项 | 领域 | 现状 | 影响 | 剩余工作 |
|---|---|---|---|---|
| A1 业务规则变更影响分析 | WP-B | 基于 changed-files 与注册模块路径的**交集**判定受影响不变量（`core/business/impact.py`），非完整调用图/数据流 | 跨模块间接影响可能漏报 | 接入调用图/依赖图传播（第二轮） |
| A2 数据删除影响分析 | WP-F | `core/security/migrations.py` 识别 DROP/TRUNCATE/DELETE-no-WHERE 等**危险 DDL/DML 模式**；未做"删某表→哪些消费者/外键受影响"的图分析 | 删除的下游消费影响需人工补充 | 结合 asset/mapper 所有权图做删除传播（第二轮） |
| A3 重复代码检测 | WP-D | **有界启发式**（`core/quality/duplication.py`，min-lines 阈值），输出明确标 `heuristic: bounded-window`，非成熟克隆检测算法 | 可能漏报/误报近似克隆 | 集成成熟工具（PMD-CPD/jscpd）（第二轮，符合"优先集成成熟工具"） |
| A4 复杂度度量 | WP-D | 分支/循环密度**代理**（非 LOC-only，亦非完整圈复杂度/认知复杂度） | 与工业圈复杂度数值不可直接比 | 接 radon/lizard（第二轮） |
| A5 文档影响检查 / 架构知识同步 | WP-H | 统一引擎产出证据/Trace；"改代码→哪些权威文档需更新"的自动判定为**最小实现**（post-change-documentation-review 工作流由 Agent 语义执行，非全自动 checker） | 文档同步依赖 Agent/人审 | 文档-代码映射 checker（第二轮） |

## B. 外部依赖未接入（接口边界已定，有 fallback，不假装完成）
| 项 | 现状 | 接口边界 | 缺失时行为 |
|---|---|---|---|
| B1 gitleaks 密钥扫描 | 可选外部工具；未在本机强制安装 | `gitleaks protect --staged --no-banner --redact` | fallback 内置高危密钥模式扫描；**永不静默 PASS**（fail-closed） |
| B2 Maven/Node 构建诊断 | doctor 探测 PATH | `mvn`/`node`/`npm` | 报缺失工具，不崩溃；对应栈 checker 不适用→SKIPPED |
| B3 通用漏洞情报自动更新 | 情报库为**样例** `governance/advisories/sample-advisories.yaml` | YAML 情报条目（id/affected/version-range/severity） | 匹配实际依赖才成 Finding；无自动 feed 拉取（第二轮接 OSV/NVD） |
| B4 RPC/文件格式/第三方协议专用解析 | 经契约注册表元数据 + JSON-Schema 治理 | Contract Registry kind=rpc/file_format/third_party | 无 gRPC/protobuf/Avro 专用 diff 解析器；破坏性变更靠 schema/元数据声明（第二轮） |

## C. 设计有但本轮未实现（明确未完成）
- C1 架构漂移**快照历史轮转**：当前对比单一 prior snapshot，无自动多版本快照链。
- C2 契约**迁移策略自动执行**：检测破坏性变更+消费者影响已实现；自动生成/执行迁移脚本未实现（仅标记+建议）。
- C3 证据包**签名/防篡改**：evidence.json 有 sha256 内容指纹，无外部签名/时间戳权威。
- C4 跨语言适配**完善**：Java/MyBatis/Vue 已有 profile；Python/Go 等仅通用接口，未建专用 profile（第二轮）。

## D. 仍存风险（非阻塞，已登记 Backlog）
- D1 Pyright LSP 对连字符脚本（`*-check.py`）的 import 解析告警——**环境性**，运行时 import 已真实子进程验证；不影响执行。
- D2 canonical 6 个跳过用例为环境相关可选工具测试；不同环境跳过数可能 6–7 波动，**失败恒为 0**。
- D3 启发式质量/影响分析的准确率需第二轮校准（已标注 heuristic，不冒充精确）。
- D4 领域注册表为 opt-in：项目未采纳某域→SKIPPED，**不产生假 PASS**；但也意味着未配置注册表的项目该域不被治理（需安装时引导）。

## E. 明确未触碰（安全边界，MASTER §九/§十三）
- 未修改 `main`；未移动/覆盖 `aegis-v1.0.0` Tag；未合并；未创建 Release Tag。
- 未修改任何业务项目、生产数据、真实凭据。
- 未修改其他会话未提交文件（`.aegis/.aegis/` 保持未跟踪）。
- 未改 afid1 算法、冻结的 core/finding、gate-check 分类契约、既有 Hook/CI 契约。

## F. FINAL ACCEPTANCE FIX（R1–R5）关闭的验收缺口
- **R1 关闭**：风险硬触发器不再由调用方手动传入——`identify_change_risk` 证据驱动 floor，
  Agent 不可降级；策略 fail-closed（缺失/损坏/重复 Key/未知档位/空策略→BLOCKED，绝不产出
  可信 LOW）；CLI 完整绑定 ApprovalRecord，HIGH/CRITICAL 必须 HUMAN，AI 自批/伪造/过期/
  范围不符拒绝。
- **R2 关闭**：Scheduler 不再误用固定位置历史 Artifact——run_id + 运行前隔离（保留历史）+
  新鲜度/身份/完整性/execution_status/扫描数验证；不可信证据永不 PASS；11 checker 统一交付
  契约，写失败→BLOCKED（删除 security-check WARNING-后成功退出路径）；证据包/Trace 含 run_id。
- **R3 关闭**：已采纳域 Checker 缺失不再静默 SKIPPED——采纳由项目治理配置决定，
  已采纳+缺失/失败/损坏→BLOCKED，未采纳→SKIPPED，未知 checker→BLOCKED；required/adopted 分离。
- **R4 关闭**：注册表解析不一致——10 类注册表统一经 core loader 安全入口（重复 Key/递归
  Alias/BOM/语法/结构/版本/未知字段/类型/文件错误）fail-closed，不转空配置 PASS。
- **R5 部分关闭**：本地 Hook/CI 已代码级+真实运行验证（喂暂存证据、传播退出码、fail-closed、
  保护用户 Hook、证据上传）。**GitHub 服务端强制仍待管理员授权**（见下 G）。

## G. 仍受外部权限限制（R5-C，未冒充完成）
- GitHub classic branch protection / Required Status Checks / 管理员绕过：**无 gh auth，
  匿名读取 401，未确认**。Repository rulesets 匿名可读 = `[]`（确认无 ruleset）。
- 服务端保护的实际启用需仓库 Admin 授权；完整方案/权限/目标分支/验证方法见
  `final-acceptance-fix/github-protection-report.md`。本轮**未修改任何服务端设置**。
- 远程 GitHub Actions CI 实际运行证据本轮未取得（CI 模板已代码级验证）。

> D4 更新：opt-in 域现支持 `governance.adopted_domains` 显式采纳；已采纳域缺失组件→BLOCKED
> （不再静默 SKIPPED）。未采纳域仍 SKIPPED（不产生假 PASS），安装引导仍列 Backlog OB-13。

## H. FINAL SECURITY CLOSURE（R1 / R2，基线 464de1c）关闭的核心安全缺陷
- **R1-A 关闭**：`--no-auto-risk` 已删除；自动风险识别不可被 Agent 关闭。`resolve_change_evidence`
  以真实 Git 工作区/暂存区为 floor 与外部证据取并集（只能扩大不能缩小）；空伪造 changed-files 无法隐藏
  HIGH/CRITICAL；无 Git 基线→uncertain→HIGH，绝不出可信 LOW。
- **R1-B 关闭**：HUMAN 审批须由可信审批端 Ed25519 签名（纯标准库 `approval_crypto`，RFC 8032 验证），
  引擎只持公钥信任锚，AI 无私钥不可伪造；签名绑定 project/task/action/scope/risk/时间窗；approved_at
  须有效、expires_at 必填且过期拒绝；签名/身份/范围/有效期不可验→拒绝。完整字段但伪造未签名→仍失败。
- **R2-A 关闭**：run_id/project_id/checker_id/execution_status/artifact_digest 全必填；缺失→
  ARTIFACT_FIELD_MISSING（禁 `val is not None` 静默跳过）；删 digest→不可绕过完整性；execution_status
  须合法（ARTIFACT_STATUS_INVALID）。
- **R2-B 关闭**：quarantine 失败抛 QuarantineError，Scheduler fail-closed（BLOCKED/UNKNOWN）绝不 PASS；
  旧 Artifact 保留不删；run_id 严格绑定；scan_checker 须验证适用扫描数（ZERO_SCAN/SCAN_COUNT_UNVERIFIED）。
- 验证：canonical **1410 OK (skipped=6)** exit 0（+44 负向测试，无删减）；真实 CLI/Hook 负向 7/7 PASS。
  详见 `final-acceptance-fix/security-closure-report.md`。

## I. 安全闭合后仍存风险（非阻塞，已登记）
- I1 信任锚 `approval-trust.yaml` 需安装时由可信方布署公钥；缺失→HIGH/CRITICAL 审批一律拒绝（fail-closed）。
  审批端私钥管理/签发集成属外部系统（OB-17）。
- I2 GitHub 服务端强制（classic protection / Required Status Checks）仍待 Admin 授权，匿名 401 未确认（OB-15）；
  远程 CI 实际运行证据未取得（OB-16）。本轮未修改任何服务端设置。

## J. FINAL R1-B TRUST ROOT CLOSURE（基线 56841e5 → 4beae93）关闭的核心安全缺陷
- **R1-B-01 关闭**：审批公钥信任根移出 Agent 可改的项目配置——`approval_trust.py` 经外部可信源注入
  （`AEGIS_APPROVAL_TRUST_ROOT[_FILE]`，CI Secret / 项目外受保护文件）；项目内 `approval-trust.yaml` 降级为声明，
  Agent 改/换项目公钥无法自授信任；信任根缺失/损坏/不可验 → HIGH/CRITICAL BLOCKED。
- **R1-B-02 关闭**：签名载荷 16 字段（+change_digest/approval_id/nonce）；change_digest 由真实
  `resolve_change_evidence` 计算（排除引擎自身运行时产物），变更后原审批失效；HIGH/CRITICAL 强制
  task_id/scope/change_digest 非空、action 明确、拒通配。
- **R1-B-03 关闭**：时区感知 UTC 严格校验（naive 拒绝、不退化默认时间）；approved_at 不超未来（显式时钟偏差）、
  expires_at>approved_at、有效期上限、过期拒绝。
- **R1-B-04 关闭**：项目外受保护账本——approval_id 唯一/nonce 单次/撤销/消费审计；重复消费/已撤销/跨项目任务操作重放拒绝；
  账本不可用/写失败 fail-closed；不以项目内普通 JSON 防重放。
- **R1-B-05 关闭**：`issue_signed_approval` 定位为 Approval Issuer（非治理执行工具），执行 Agent 无私钥；
  Ed25519 证明私钥持有≠自然人身份。
- 验证：canonical **1441 OK (skipped=6)** exit 0（+31，无删减）；真实 CLI/Hook + Core 攻击模拟 **15/15 PASS**。
  详见 `final-acceptance-fix/security-closure-report.md` §10–18。

## K. R1-B 闭合后仍存风险 / 未接入外部能力（诚实披露，非阻塞，已登记 Backlog）
- K1 **人类身份认证未接入**：自然人↔公钥绑定由外部 Approval Issuer 负责，本轮未集成（OB-19）。
  Ed25519 仅证明私钥持有，不证明自然人身份。
- K2 **外部审批服务未接入**：独立签发端流水线未集成；接口边界已定（env/受保护文件注入），真实服务待接（OB-18）。
- K3 **防重放存储为本地受保护文件实现**：项目外文件账本已真实使用；生产级外部持久化/KMS/OS keychain 信任根未接入（OB-20）。
- K4 I1 已被 R1-B-01 取代：信任根不再依赖项目内 `approval-trust.yaml`；缺外部信任根/账本 → HIGH/CRITICAL 一律 BLOCKED。
- K5 外部能力未接入期间，相关 HIGH/CRITICAL 操作**保持 BLOCKED**（fail-closed），不以本地签名测试冒充完整审批系统投产。
- K6 GitHub 服务端强制 / 远程 CI 运行证据仍待 Admin 授权 / 推送后采集（OB-15/16，本轮未改服务端设置）。

## L. FINAL TRUST BOUNDARY HARDENING（F1/F2/F3，基线 6e96a67 → ac95361/21a1ae8/788885c/675c9c0）关闭的核心缺陷
- **F1 关闭**：信任根/账本来源不可被 Agent 替换——权威源为受信任 Runner 注入的 attested TrustContext
  （HMAC-SHA256 attestation + 受保护 runner secret）；校验 attestation + 来源约束（项目外路径/严格权限/可信 owner uid/
  非空来源身份与 run id）；账本引用取自 attested bundle。伪造 inline root/替换文件路径/项目内路径/权限不符/来源缺失/
  不可验 attestation/替换账本引用 → 一律 fail-closed，HIGH/CRITICAL BLOCKED。私钥不入 AEGIS。
- **F2 关闭**：审批账本跨进程原子消费——SQLite `BEGIN IMMEDIATE` + approval_id/nonce 唯一约束，检查与消费同事务；
  撤销优先；写失败回滚；corrupt/read-only/项目内 DB fail-closed；审计保留。真实多进程竞争恒恰 1 胜者；崩溃事务回滚；
  多次启动仍识别已消费。
- **F3 关闭**：变更摘要遗漏未跟踪内容——逐文件内容 manifest（path+status+mode+sha256 真实字节）排序入 change_digest；
  未跟踪目录展开/聚合；不可读文件标记不静默跳过；采集后重采 git status + 读前后 stat → TOCTOU/不可读 → uncertain；
  Git 失败 → no-trusted-baseline（绝不出可信 LOW）；引擎产物排除。
- 验证：canonical **1486 OK (skipped=6)**，144.382s，exit 0（+45，无删减）；ad-hoc 真实 CLI/Hook + Core **10/10 PASS**
  （`HERMES_VERIFY_R1R5_REAL=PASS`）；F1+F2+F3 完整审批链集成 7 例绿。详见 `final-acceptance-fix/trust-boundary-report.md`。

## M. F1/F2/F3 闭合后仍存风险 / 边界假设（诚实披露，非阻塞，已登记 Backlog）
- M1 **runner secret 平台级保护是 F1 边界前提**：attestation 强度依赖 secret 由 CI protected variable / root-owned
  受保护文件注入，Agent 步骤不可读/覆盖。引擎校验 attestation + 来源约束并 fail-closed；普通本地 CLI 无受信任注入 →
  absent → BLOCKED（已测）。「Agent 完全拥有 Runner 环境含 secret」超出威胁模型（Runner 按定义可信），生产部署须由
  CI 平台/受保护文件强制 secret 不可覆盖（OB-21）。
- M2 F2 账本为本地 SQLite 受保护文件实现：跨进程原子性已真实验证；生产级高可用/外部持久化/KMS 仍未接入（OB-20）。
- M3 F3 一致性快照为「采集后重采 + 读前后 stat」漂移检测：检测到漂移 → uncertain → 阻断高风险；非数据库级事务快照，
  极端并发下以 fail-closed（uncertain）兜底，不冒充强一致快照。
- M4 人类身份认证/外部审批服务/KMS 信任根仍未接入（OB-18/19/20）；期间相关 HIGH/CRITICAL 保持 BLOCKED。
- M5 GitHub 服务端强制/远程 CI 运行证据仍待 Admin 授权/推送后采集（OB-15/16，本轮未改服务端设置）。

## UNIFIED TRUST & EVIDENCE CLOSURE（v1.1.0）
- M6 远程 GitHub Actions（`aegis-trusted-gate.yml` workflow_run）**尚未验证**：workflow_run 仅当工作流文件
  存在于默认分支才触发，需管理员将其合并到 main（本轮严禁改 main，未执行）。代码与结构信任属性已本地测试
  （test_wp07_workflow 8 OK）；不声称任何远程运行结果。部署前置见 `docs/aegis-v1.1-wp07-workflow-deployment.md`。
- M7 Source Gate 覆盖契约对「部分覆盖」视为正常（不同 Checker 覆盖不同合法子集），仅零扫描/穿越/符号链接/
  不在 Manifest 才 fail-closed；未采纳治理域（quality/security 未 adopt）合法 SKIPPED，非缺失。
- M8 WP-05 全量 Manifest 的 mode/删除/新增检测仍属「采集前后快照比对」漂移检测，非数据库级事务快照；
  极端并发以 fail-closed（BLOCKED）兜底，不冒充强一致（沿用 M3 口径）。
- M9 E2E 正常 PR 夹具中 asset 对「新增无测试源码」报 FAIL 属真实测试覆盖治理发现（非管道故障）；
  正常 PR 的 Source Gate 仍 PASS、适用项真实执行。

## N. WP-11 最终 Gate 完整性收口（基线 1fa8039 → 7da280e）关闭的 Gate 级缺口
- **F1 关闭**：PR 双根模式完整身份强制——trusted_pr present+ok 且 7 字段（trusted_core_sha/base_sha/
  head_sha/repository_id/pr_number/workflow_run_id/run_attempt）非空合法；缺失/格式错误/SHA 不匹配 → BLOCKED，
  不再以 None 跳过验证。本地单根 INACTIVE 不受影响。
- **F2 关闭**：预期源码 Checker 集合由可信 full_registry × 真实 technology/adoption 推导（非 outcomes 反推）；
  删 Outcome / Artifact / registry entry → BLOCKED，不得获得 PASS；未采纳域合法 SKIPPED。
- **F3 关闭**：scanned_paths 必填合法列表 + count==路径数 + 路径属 Manifest 且属真实 scope + 禁穿越/绝对/符号链接；
  applicable>0 零扫描 fail-closed；空适用范围显式 SKIPPED；合法部分覆盖保留；scope 对齐生产 Checker 真实扫描集。
- 验证：canonical **1767 OK (skipped=6)**，≈185.7s，exit 0（1757 历史零删减，+10）；WP-11 集成攻击 10/10
  （4 真实 CLI 身份 + 6 真实 artifact 最终 aggregate_gate）。详见 `final-acceptance-fix/unified-trust-evidence-report.md` §6。
- M10 **适用范围矩阵为 suffix 近似**：F3 的 checker scope 以文件后缀矩阵表达并对齐生产发现集，已能拦截
  零扫描/穿越/越界/计数不符；按 module kind / 框架适配器的逐文件精确 glob 仍属普通优化（OB-22），
  不造成虚假 PASS（applicable>0 必须有真实合法 scanned_paths）。

## O. WP-12 最终 Scheduler SKIPPED 集成收口（基线 bc780fc → e39594c / f2fb80a）关闭的空适用范围缺口
- **两种 SKIPPED 区分关闭**：NOT_APPLICABLE（技术栈不适用）与 EMPTY_SOURCE_SCOPE（技术栈适用但可信
  Source Manifest 内无该 Checker 主扫描文件）均合法，各有明确原因与可信证据。EMPTY_SOURCE_SCOPE 由可信
  manifest 重算的 primary applicable scope 驱动，Scheduler 显式 `SKIPPED / applicable=false /
  reason=EMPTY_SOURCE_SCOPE`，不触发 ZERO_SCAN、不伪造 PASS、不允许 Agent 自行声明空范围。
- **主范围契约**：mapper 主目标 = module resource roots 下的 MyBatis XML（pom.xml 排除）；宽覆盖范围
  （applicable_paths / verify_scan_coverage）保持不变，1767 历史断言零改坏。
- **Source Pipeline 四类区分 + 三态终判**：技术栈预期 / 实际适用 / 合法 SKIPPED / 必须执行但缺失；
  范围非空缺 Outcome/Artifact/可信 Manifest、范围非空却自称 EMPTY_SOURCE_SCOPE、Checker 擅自 SKIPPED
  一律 BLOCKED；全合法 SKIPPED → 显式 SKIPPED（applicable=false），最终结果交其他适用治理项，无虚假 PASS。
  删 Outcome/Artifact 不能把必需 Checker 变成合法 SKIPPED（预期集合仍由可信 registry × technology/adoption 推导）。
- 验证：canonical **1779 OK (skipped=6)**，≈227.6s，exit 0（1767 历史零删减，+12）；WP-12 真实集成 12/12
  （真实 Scheduler→Source Pipeline→aggregate_gate + 2 真实 CLI；真实 Java+MyBatis 夹具）。
  详见 `final-acceptance-fix/unified-trust-evidence-report.md` §7。
- M11 **主范围为后缀/路径近似**：primary scope 以「后缀 + mapper resources 路径」表达并对齐生产发现集，
  已能正确裁决空范围与非空范围；按 module kind / 框架适配器的逐文件精确 glob 仍属普通优化（沿用 OB-22），
  不造成虚假 PASS（非空范围必须真实执行 + 可信 artifact + 合法 scanned_paths，空范围只由可信 manifest 重算）。

## P. WP-13 PRODUCTION READINESS CLOSURE（基线 0ff9cd3）关闭的生产就绪缺口
- **WP-01 asset legacy 双根写入**：legacy `p3a-scan.json` 与 canonical 工件统一经 `runtime_base()`；
  双根 PR 不写 Trusted Core；写失败 fail-closed BLOCKED（不再裸崩溃）；单根兼容；消费者同源。
- **WP-02 Baseline 合法 SKIPPED**：Scan Manifest v2（加性 skipped_checkers/checker_states）；
  合法性由可信 registry/technology + 可信 Source Manifest + scheduler outcome 联合判定；
  required_checkers 仅含真实执行项；缺必需/缺 artifact/伪造 skip/缺 provenance → BLOCKED。
- **WP-03 governance.mode 进入 Gate**：observe 放宽为显式 opt-in（默认 false，避免静默降门禁）；
  enforce 在可信正式 baseline + COMPLETE 下将历史 UNCHANGED/EXISTING/RESOLVED 放宽为 REVIEW，
  NEW/EXPANDED/REOPENED→FAIL，NOT_COMPARABLE/身份不确定→UNKNOWN，无可信 baseline→严格 FAIL；
  硬完整性恒 BLOCKED；域/安全检查不被历史豁免。
- **WP-04 E2E 强化**：正常 PR 全 checker + source gate + overall + exit 0；违规 PR mapper FAIL +
  overall FAIL + exit 2；无 Mapper XML 不误拦；asset 写失败 → 最终 BLOCKED + exit 3。
- **WP-05 Workflow 收敛**：部署版与模板单一权威 + 一致性测试；显式 --config；唯一非 Fork PR；
  Fork 显式 FORK_PR_UNSUPPORTED fail-closed；head SHA 交叉校验。
- 验证：canonical **1810 OK (skipped=6)**，≈256.8s，exit 0（1779 + 31，零删减）。
- M12 observe opt-in 兼容；M13 Fork 暂不支持（显式 BLOCKED）；M14 远程 Actions 未验证；
  M15 主范围近似（沿用 OB-22）；M16 外部信任根未接入（OB-18/19/20）。
