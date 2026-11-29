# AEGIS v1.1.0 — 完整测试报告（MASTER §八）

## 1. 执行环境
- 解释器：Python 3.10.5（项目 python3）；PyYAML 6.0.1
- 平台：Darwin arm64（macOS 15.0.1）
- 仓库：`https://github.com/yuge-demo/aegis.git`
- 分支：`feature/aegis-v1.1-workflow-readiness`
- 代码 SHA（测试时 HEAD）：`cb3b11667d136228913d86593f92c9b64ecafd6e`（交付文档提交在其后，见 commit-list）
- 时间：2026-11-29 13:16 CST

## 2. Canonical 全量回归（真实执行，裸命令 + workdir，非管道）
```
命令: python3 -m unittest discover -s tests -t .
工作目录: /Users/lianyu_1/GHXXB/aegis/.aegis
结果: Ran 1267 tests in 76.062s — OK (skipped=6)
退出码: 0
```
| 指标 | 数值 |
|---|---|
| 发现/执行测试总数 | 1267 |
| 通过 | 1261 |
| 失败 | 0 |
| 错误 | 0 |
| 跳过 | 6（环境相关可选工具用例，非本轮新增） |
| 阻塞 | 0 |
| 耗时 | 76.062s |

> 口径说明：1267 = 既有基线 834（B1–B4/P1/P2/finding/baseline/config/engine 等，含 6 跳过）+ 本轮新增 433。
> 所有测试真实执行（tempfile fixture + 真实 subprocess + importlib 加载连字符脚本），**无手工构造 PASS 文本**。

## 3. 本轮新增/各工作包套件（父 Agent 独立复跑，非采信子 Agent 自报）
| 工作包 | 模块 | 命令 | 数量 | 结果 |
|---|---|---|---|---|
| WP-A | `tests.test_arch_role_check` | `python3 -m unittest tests.test_arch_role_check` | 46 | OK |
| WP-B | `tests.test_business_check` | 同上模式 | 48 | OK |
| WP-C | `tests.test_contract_check` | 同上 | 83 | OK |
| WP-D | `tests.test_quality_check` | 同上 | 34 | OK |
| WP-E | `tests.test_debt_check` | 同上 | 60 | OK |
| WP-F | `tests.test_security_check` | 同上 | 42 | OK |
| WP-G | `tests.test_exception_check` | 同上 | 50 | OK |
| WP-I | `tests.test_install` | 同上 | 35 | OK |
| WP-H | `tests.test_engine` | 同上 | 28 | OK |
| 集成 | `tests.test_engine_integration` | 同上 | 7 | OK |
| C/D/E/F/G/I 合跑 | 六模块 | `python3 -m unittest tests.test_contract_check tests.test_quality_check tests.test_debt_check tests.test_security_check tests.test_exception_check tests.test_install` | 304 | OK（27.001s） |

## 4. MASTER §八 25 项 Fixture 覆盖映射（通用 Fixture，不依赖单一业务项目）
| # | 要求场景 | 覆盖测试 |
|---|---|---|
| 1 | 单模块项目 | test_arch_role_check / test_engine_integration |
| 2 | 多模块项目 | test_arch_check / test_module_topology_b2 |
| 3 | 多逻辑模块 | test_module_topology_b2 |
| 4 | 自定义模块角色 | test_arch_role_check（custom role accepted） |
| 5 | 角色合法依赖 | test_arch_role_check（legal=PASS） |
| 6 | 角色非法依赖 | test_arch_role_check（illegal ARCH-002 exit2） |
| 7 | 循环依赖 | test_arch_role_check / test_arch_check（ARCH-001） |
| 8 | 公共接口与内部实现 | test_arch_role_check（public-interface advisory） |
| 9 | 业务不变量违反 | test_business_check |
| 10 | 状态机非法转换 | test_business_check（state_machine） |
| 11 | API 破坏性变更 | test_contract_check（removed op/required field） |
| 12 | DTO/Event 契约变化 | test_contract_check（schema change） |
| 13 | 数据库迁移风险 | test_contract_check（db_schema）/ test_security_check（DROP/TRUNCATE） |
| 14 | 历史问题重新引入 | test_debt_check（reintroduction） |
| 15 | 技术债务生命周期 | test_debt_check（lifecycle） |
| 16 | 复杂度退化 | test_quality_check（regression）/ test_health_check |
| 17 | 变更耦合 | test_quality_check（真实 git 历史跨模块对） |
| 18 | 安全漏洞和密钥 | test_security_check（secret blocking + redaction） |
| 19 | 高风险操作审批 | test_engine（AI 不自批）/ test_exception_check |
| 20 | 配置错误 | test_project_config / test_install（validate） |
| 21 | Checker 崩溃 | test_engine（EXECUTION_FAILED fail-closed） |
| 22 | 工具缺失 | test_engine（TOOL_MISSING） |
| 23 | 零文件扫描 | test_engine（ZERO_SCAN） |
| 24 | Gate 多状态判定 | test_engine / test_engine_integration（6 态） |
| 25 | 安装/升级/失败回滚 | test_install（dry-run/backup/rollback） |

## 5. 验证纪律
- 退出码归属：canonical 用裸命令 + workdir 参数运行（非 `cd … &&` 链、非管道末级），登记器识别真实退出码。
- 子 Agent 成果一律父 Agent 复跑后才提交（WP-A/B/C/D/E/F/G/I 均如此）。
- 静态分析（Pyright LSP 对连字符脚本的 import 解析告警）≠ 测试通过；运行时 import 已经真实子进程验证。
- 真实项目验证：本轮**未**触碰任何业务项目/生产数据；全部为通用合成 Fixture（MASTER §九.6）。
