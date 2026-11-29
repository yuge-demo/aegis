# AEGIS v1.1.0 — Git 提交清单（MASTER §十一.17 / §九 / §十四.6）

分支：`feature/aegis-v1.1-workflow-readiness` · 远端：`https://github.com/yuge-demo/aegis.git`
本轮 12 个提交（每个工作包独立提交，均经相应测试）。推送前：local ahead 12 / remote ahead 0（干净 fast-forward）。
**未修改 main，未移动 aegis-v1.0.0 Tag，未合并，未创建 Release。**

| # | 全 SHA | 范围 | 验证证据 |
|---|---|---|---|
| 1 | `349f880464694c4978c4d472d445131482e4d088` | B4 收尾：`<foreach>`/复杂 `<trim>` 补测 + 数量口径 103+19=122 | TestB4DynamicAffixClosure 7 测试；canonical 834 OK |
| 2 | `8c55832f8ebff22a847a6375008fc7573493a432` | WP-H 统一治理引擎 + aegis CLI（8 模块） | test_engine 28 OK；canonical 862 OK；ADR-0004 |
| 3 | `5490de446259e9a44f28239e1a8a16f9e7746534` | scheduler  honoring SKIPPED/REVIEW execution_status | ad-hoc 五态探针 HERMES_VERIFY_BASELINE_LIFECYCLE=PASS |
| 4 | `77aca708216976ca3c5d544a8beaa8ed46eb83de` | WP-B 业务规则治理（不变量注册+checker） | test_business_check 48 OK（父复跑）；canonical 1260 OK |
| 5 | `b2de44cbafd2b5c0f6086dd2b470c36a25723bde` | WP-A 架构角色模型+漂移治理 | test_arch_role_check 46 OK（父复跑）；ADR-0012 |
| 6 | `44be4ab95e97d57e31d5c4c8bdaec2d97356518e` | WP-C 接口与契约治理 | test_contract_check 83 OK；ADR-0006 |
| 7 | `99427a010b4e70d69d09f79b1b0df439b18a0172` | WP-D 代码质量治理（变更耦合） | test_quality_check 34 OK；ADR-0007 |
| 8 | `fcb7eb0517701d2dfaaaaef7da9bf6617fe583cb` | WP-E 历史问题与技术债治理 | test_debt_check 60 OK；ADR-0008 |
| 9 | `d8ff84383458cf8afc807f8aaa9d143f9d397400` | WP-F 数据与安全治理 | test_security_check 42 OK；ADR-0009 |
| 10 | `e50ee1753e494dfd3294564e736c58cd4aed38a9` | WP-G AI/人类行为治理+例外生命周期 | test_exception_check 50 OK；ADR-0010 |
| 11 | `db3565fac78ff58dc02f5bc2e5cf1e8c38bfd027` | WP-I 安装/升级/工程化交付 | test_install 35 OK；ADR-0011 |
| 12 | `cb3b11667d136228913d86593f92c9b64ecafd6e` | 集成：full_registry 把 11 个 checker 接入统一引擎 | test_engine_integration 7 OK；canonical **1267 OK (skipped=6)** |

> 交付文档提交（docs/aegis-v1.1-delivery/*）在第 12 之后追加，见最终 HEAD。
> 历史已推送范围（上一轮）：`cf3cc1c..63beb21`（B1–B4，827→834）。
> 提交纪律：按名单 `git add`，绕开其他会话未跟踪 `.aegis/.aegis/`；无临时文件/运行状态/测试产物混入。
