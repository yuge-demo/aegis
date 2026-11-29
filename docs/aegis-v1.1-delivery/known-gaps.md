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
