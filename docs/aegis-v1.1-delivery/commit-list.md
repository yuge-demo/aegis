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

## FINAL ACCEPTANCE FIX（R1–R5，基线 667679c → HEAD de06bc6）

| # | 提交 SHA | 整改 | 验证 |
|---|---|---|---|
| 13 | `56576ebfb8e3d6423559640c21747164a9a16d08` | R1 风险识别+人工审批闭环 | test_r1_risk_approval 36 OK；exception 50 OK |
| 14 | `c17d87749937e97313e297a1feb41c6a3f392333` | R2 统一引擎证据可信度 | test_r2_evidence 22 OK；11 checker 1021 OK |
| 15 | `bc964dcc6e51a23646c334d8957c686fe8c3f985` | R3 治理域采纳 vs 缺失区分 | test_r3_adoption 10 OK（42 子测） |
| 16 | `bdb73698a841c0db9b284f111d7d1cb8c8461877` | R4 注册表统一安全解析 | test_r4_registry_parse 17 OK；697 OK |
| 17 | `56beb4303add506d10bf2b24af2d3a06fb5d76e1` | R5 Hook/CI/GitHub 门禁 | test_r5_gates 18 OK |
| 18 | `de06bc604d4ec2ab58d17132d7028bef90bfbcac` | R2 补：证据包 run_id+trace_id | 真实 CLI 17/17 PASS |

> 统一全量回归：**1366 OK (skipped=6)**，104.014s，exit 0（基线 1267，+99，无删减）。
> ADR-0013；交付报告见 `final-acceptance-fix/`。main=`39626a0` 未动；aegis-v1.0.0 Tag 未动。
> 提交纪律：按名单 git add，`.aegis/.aegis/` 保持未跟踪（diff 命中 0）。

## FINAL SECURITY CLOSURE（R1 / R2，基线 464de1c → HEAD 7f3fcdf）

| # | 提交 SHA | 整改 | 验证 |
|---|---|---|---|
| 19 | `2f15bc735a8b60d0eada27a1125333d6ae4512fc` | R1 不可绕过自动风险识别 + 密码学可信 HUMAN 审批 | test_r1_risk_approval 全绿；真实 CLI/Hook 7/7 |
| 20 | `7f3fcdf9c0e3dd14498cc38653cd39022a84b05e` | R2 Artifact 必填身份 + 隔离 fail-closed + 44 项闭合负向测试 | test_security_closure 44 OK；canonical 1410 OK |

> 统一全量回归：**1410 OK (skipped=6)**，123.7s，exit 0（基线 1366，+44，无删减）。
> 真实 CLI/Hook 负向 ad-hoc：`HERMES_VERIFY_SECURITY_CLOSURE=PASS (7/7)` exit 0。
> ADR-0013 增补；报告 `final-acceptance-fix/security-closure-report.md`。
> main 未动（GitHub `39626a0`；本地/Gitee 独立仓 `668b296`）；aegis-v1.0.0 Tag（`220e326`）未动；未合并/未创建 Release。
> 权威远端 `github`=yuge-demo/aegis（`464de1c..d677e94` fast-forward，0/0）；`origin`=Gitee 镜像同步一致。
> 提交纪律：按名单 git add，`.aegis/.aegis/` 保持未跟踪。

## FINAL R1-B TRUST ROOT CLOSURE（基线 56841e5 → HEAD 4beae93 + docs）

| # | 提交 SHA | 整改 | 验证 |
|---|---|---|---|
| 22 | `4beae937d6c28ecdf6bf04d038ff47abd32f6e42` | R1-B-01~05 外部信任根 + 16 字段绑定 + 严格时间窗 + 防重放/撤销 + 签发/验证分离（core 4 + tests 4） | test_r1b_trust_root 31 OK；canonical **1441 OK (skipped=6)**；真实 CLI/Hook + Core 攻击模拟 15/15 |
| 23 | （docs 提交，最终 HEAD） | ADR-0013 / known-gaps / optimization-backlog / commit-list / security-closure-report 增补 | 文档与实现一致 |

> 统一全量回归：**1441 OK (skipped=6)**，108.6s，exit 0（基线 1410，+31，无删减）。
> 真实 CLI/Hook + Core 攻击模拟 ad-hoc：`HERMES_VERIFY_SECURITY_CLOSURE=PASS (15/15)` exit 0。
> core+tests 同提交（拆开产生红色中间态），与 R1/R2 纪律一致；每提交均经完整回归绿灯。
> ADR-0013 增补；报告 `final-acceptance-fix/security-closure-report.md` §10–18。
> main 未动（GitHub `39626a0`；本地/Gitee 独立仓 `668b296`）；aegis-v1.0.0 Tag（`220e326`）未动；未合并/未创建 Release。
> 外部能力诚实区分：密码学验证已实现；人类身份认证/外部审批服务/KMS 信任根**未接入**（OB-18/19/20），期间 HIGH/CRITICAL 保持 BLOCKED。
> 权威远端 `github`=yuge-demo/aegis（`56841e5..HEAD` fast-forward，0/0）；`origin`=Gitee 镜像。
> 提交纪律：按名单 git add，`.aegis/.aegis/` 保持未跟踪（diff 命中 0）。

## FINAL TRUST BOUNDARY HARDENING（F1/F2/F3，基线 6e96a67 → HEAD）

| # | 提交 SHA | 整改 | 验证 |
|---|---|---|---|
| 24 | `ac953619d629ae999ef115b795ad157309f05178` | F1 attested Trust Provider 注入边界（+ F2 SQLite substrate，共享 trust-boundary 模块）+ run 接线 + 夹具 | test_f1_trust_provider 13 OK |
| 25 | `21a1ae8f9ba12ecf63ae141feaf9cb4263f8b4cb` | F2 跨进程原子消费证明套件（真实多进程 subprocess） | test_f2_ledger_atomic 14 OK |
| 26 | `788885c68716b0341f7c29d06f784c52d428041f` | F3 内容绑定 change_digest + 一致性快照 | test_f3_change_snapshot 12 OK |
| 27 | `675c9c04d8fd088e7c5d0b296735ef2a1816899f` | F1+F2+F3 完整审批链组合集成 | test_f123_integration 7 OK |
| 28 | （docs 提交，最终 HEAD） | ADR-0013 / known-gaps / backlog / commit-list / trust-boundary-report / development-trace | 文档与实现一致 |

> 统一全量回归：**1486 OK (skipped=6)**，144.382s，exit 0（基线 1441，+45，无删减）。
> ad-hoc 真实 CLI/Hook + Core 攻击模拟：`HERMES_VERIFY_R1R5_REAL=PASS (10/10)` exit 0。
> F1/F2 共享 trust-boundary 模块（approval_trust.py），F3 为 risk.py；每修复独立提交，完整回归后推送。
> ADR-0013 增补；报告 `final-acceptance-fix/trust-boundary-report.md`。
> main 未动（GitHub `39626a0`；本地/Gitee 独立仓 `668b296`）；aegis-v1.0.0 Tag（`220e326`）未动；未合并/未创建 Release。
> 外部能力诚实区分：attestation 校验/SQLite 原子消费/内容绑定 digest 已实现；人类身份/外部审批服务/KMS/runner secret 平台保护未接入（OB-18/19/20/21），期间 HIGH/CRITICAL 保持 BLOCKED。
> 权威远端 `github`=yuge-demo/aegis（`6e96a67..HEAD` fast-forward，0/0）；`origin`=Gitee 镜像。
> 提交纪律：按名单 git add，`.aegis/.aegis/` 保持未跟踪（diff 命中 0）。

## UNIFIED TRUST & EVIDENCE CLOSURE（v1.1.0，基线 02f65f5 → HEAD）

| # | 提交 SHA | 工作包 | 验证 |
|---|---|---|---|
| 29 | `e3f2caddac343f867ea26f50ba3a9f3bb8729aeb` | WP-01 Trusted Change Evidence Provider 接入统一引擎 | test_wp01_change_evidence 19 OK |
| 30 | `31ef72ef46366343d52c1e47fa7a739d00799f06` | WP-02 Source Manifest + Source Gate 接入 run_governance | test_wp02_source_integration 9 OK |
| 31 | `be337b16ffd40567ce54d21e0bf4ff7a6c7b432b` | WP-03 Checker 扫描覆盖契约 + 可信验证 | test_wp03_coverage 11 OK |
| 32 | `116f1039f39b1bcd4187e47e8761b4df7249c34e` | WP-04 Artifact↔Source Gate 身份绑定 + 包含关系修正 | test_wp04_artifact_binding 10 OK |
| 33 | `1e3e2bbeb876e859524ae4015407951cb4b63461` | WP-05 全量 Manifest + F3/TOCTOU 硬化 | test_wp05_toctou 10 OK |
| 34 | `f8211d6fb2e4b5363057492faeeb4d32e46b672d` | WP-06 Baseline 绑定 Source-Gate 可信扫描 | test_wp06_baseline_trust 5 OK |
| 35 | `14118a13c8104aee1e040491f1e86d38033fe897` | WP-07 Trusted Workflow 收口（workflow_run 默认分支权威） | test_wp07_workflow 8 OK |
| 36 | `2837f3fcf49dd9a467fb8959f6b6a9fc549344b7` | WP-08 真实 E2E + 集成缺口修复 | test_wp08_e2e 5 OK |
| 37 | （docs 提交，最终 HEAD） | WP-09/10 回归记录 + 交付文档 + Trace | 文档与实现一致 |

> 统一全量回归：**1757 OK (skipped=6)**，≈178.6s，exit 0（基线 1680，+77，无删减）。
> 真实 CLI `aegis.py run --mode full --json` 双根 git 夹具：正常 PR source gate PASS；违规 PR exit 4 FAIL；伪造空 diff 风险仍 HIGH。
> 报告 `final-acceptance-fix/unified-trust-evidence-report.md`；WP-07 部署前置 `docs/aegis-v1.1-wp07-workflow-deployment.md`。
> main 未动；aegis-v1.0.0 Tag 未动；未合并/未创建 Release；未改 budget-server/zichan-0324；未删历史 Finding/Baseline/ADR/Trace。
> 远程 GitHub Actions **尚未验证**（workflow_run 需文件在默认分支，需管理员合并 main——本轮未执行）。
> 外部能力诚实区分：人类身份/外部审批服务/KMS/runner secret 平台保护未接入（OB-18/19/20/21），期间 HIGH/CRITICAL 保持 BLOCKED。
> 权威远端 `github`=yuge-demo/aegis；`origin`=Gitee 镜像；feature 分支推送两远端一致。
> 提交纪律：按名单 git add，`.aegis/.aegis/` 保持未跟踪。

## WP-11 FINAL GATE INTEGRITY CLOSURE（F1/F2/F3，基线 1fa8039 → HEAD）

| # | 提交 SHA | 整改 | 验证 |
|---|---|---|---|
| 38 | `7da280eedbba5db3108ccf3589e30e54ab753855` | F1 完整 PR 身份强制 + F2 预期 Checker 完整性 + F3 扫描覆盖证据强制化（coverage/source_pipeline + WP-02/03 夹具强化 + WP-11 攻击测试） | test_wp11_gate_integrity 10 OK；canonical **1767 OK (skipped=6)** |
| 39 | （docs 提交，最终 HEAD） | unified-trust-evidence-report §6 / known-gaps §N / optimization-backlog / commit-list / development-trace 增补 | 文档与实现一致 |

> 统一全量回归：**1767 OK (skipped=6)**，≈185.7s，exit 0（基线 1757，+10，无删减）。
> WP-11 集成攻击 10/10：4 真实 CLI 身份（删 trusted_core_sha/repository_id/head_sha → BLOCKED；正常 PR PASS）
> + 6 真实 artifact 最终 aggregate_gate（删 Outcome/Artifact、scanned_paths 缺失/越界/计数不符 → BLOCKED；空范围 SKIPPED）。
> 报告 `final-acceptance-fix/unified-trust-evidence-report.md` §6。
> main 未动；aegis-v1.0.0 Tag 未动；未合并/未创建 Release；未改 budget-server/zichan-0324；未删历史 Finding/Baseline/ADR/Trace。
> 远程 GitHub Actions 仍未验证（workflow_run 需文件在默认分支，需管理员合并 main——本轮未执行，沿用 M6/OB-23）。
> 权威远端 `github`=yuge-demo/aegis；`origin`=Gitee 镜像；feature 分支推送两远端一致。
> 提交纪律：按名单 git add，`.aegis/.aegis/` 保持未跟踪。

## WP-12 FINAL SCHEDULER SKIPPED INTEGRATION CLOSURE（基线 bc780fc → HEAD）

| # | 提交 SHA | 整改 | 验证 |
|---|---|---|---|
| 40 | `e39594caf270212e43ad1c803434efeb46af30c5` | Scheduler EMPTY_SOURCE_SCOPE 闭环：可信 primary scope 裁决合法 SKIPPED；非空范围 fail-closed（自称 SKIPPED/缺 Outcome/Artifact/Manifest → BLOCKED）；Source Gate 三态（coverage/scheduler/source_pipeline） | test_wp12_scheduler_skipped 12 OK；canonical **1779 OK (skipped=6)** |
| 41 | `f2fb80a7b7ceb014743402f8b7c6682529779825` | WP-12 真实集成测试 12 项（card §4 场景 1–10 + 真实 CLI 11/12；真实 Scheduler→Source Pipeline→aggregate_gate，真实双根 git Java+MyBatis 夹具，无手工 Outcome 代替） | 12/12 OK（含 2 真实 CLI） |
| 42 | （docs 提交，最终 HEAD） | unified-trust-evidence-report §7（含 ADR WP12-D1/D2/D3）/ known-gaps §O / optimization-backlog / commit-list / development-trace 增补 | 文档与实现一致 |

> 统一全量回归：**1779 OK (skipped=6)**，≈227.6s，exit 0（基线 1767，+12，无删减）。
> WP-12 真实集成 12/12：真实 Scheduler→Source Pipeline→aggregate_gate + 2 真实 CLI（aegis.py run --mode full --json）；
> card §4 场景 1–10 全覆盖（无 Mapper XML 合法 SKIPPED / 有 XML 真实执行 / arch 不空跳 / 仅 SQL asset 真实判定 /
> 脚本缺失·Artifact 缺失·伪造空范围·删 Outcome·删 Manifest → BLOCKED / 全 SKIPPED 无假 PASS）。
> 报告 `final-acceptance-fix/unified-trust-evidence-report.md` §7。
> main 未动；aegis-v1.0.0 Tag 未动；未合并/未创建 Release；未改 budget-server/zichan-0324；未删历史 Finding/Baseline/ADR/Trace。
> 远程 GitHub Actions 仍未验证（沿用 M6/OB-23）；本轮未改服务端设置。
> 权威远端 `github`=yuge-demo/aegis；`origin`=Gitee 镜像；feature 分支推送两远端一致。
> 提交纪律：按名单 git add，`.aegis/.aegis/` 保持未跟踪。

## WP-13 PRODUCTION READINESS CLOSURE（基线 0ff9cd3 → HEAD）

| # | 提交 SHA | 整改 | 验证 |
|---|---|---|---|
| 43 | `c26e8fe` | WP-01 asset legacy 经 runtime_base 原子写；写失败 BLOCKED；baseline 消费者同源 | TestWP01 6/6 |
| 44 | `6868b00` | WP-01 测试（真实子进程双根） | 6 |
| 45 | `509d01e` | WP-02 Scan Manifest v2 + 合法 SKIPPED 分类 + fail-closed | TestWP02 9/9 |
| 46 | `1f75fa2` | WP-02 测试（真实双根链路） | 9 |
| 47 | `e6a49b7` | WP-03 governance.mode + baseline-aware gate（observe opt-in / enforce） | TestWP03 9/9 |
| 48 | `3485de1` | WP-03 测试（真实 propose/approve/apply + 策略矩阵） | 9 |
| 49 | `e4c35bf` | WP-04 完整主链路 E2E 最终断言 | 4 真实 CLI |
| 50 | `ee242e3` | WP-05 部署版/模板收敛 + 显式 --config + Fork/唯一 PR fail-closed | TestWP05 3/3 |
| 51 | `6d2319f` | WP-05 workflow 契约一致性测试 | 3 |
| 52 | （docs 提交，最终 HEAD） | ADR-0013 / Artifact Contract / Baseline Lifecycle / Trusted Runner Manual / known-gaps / backlog / commit-list / trace / report §8 | 文档与实现一致 |

> 统一全量回归：**1810 OK (skipped=6)**，≈256.8s，exit 0（基线 1779，+31，无删减）。
> 真实主链路：正常 PR PASS/LOW/exit0；违规 PR mapper FAIL/exit2；无 Mapper XML 合法 SKIPPED 不误拦；
> asset 写失败 BLOCKED/exit3；真实 baseline propose/approve/apply + enforce 历史 UNCHANGED→REVIEW。
> main `668b296` 未动；Tag `220e326` 未动；未合并/未创建 Release；未改业务项目；`.aegis/.aegis/` 未触碰。
> 远程 GitHub Actions 仍未验证（沿用 M6/M14/OB-23）；Fork PR 暂不支持（显式 BLOCKED，OB-26）。
