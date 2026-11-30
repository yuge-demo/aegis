# Commit List — AEGIS v1.1 PRE-SYNC + FINAL WP-05

分支 `feature/aegis-v1.1-workflow-readiness`，基线远端 HEAD `fbf39a7`。
每工作包独立提交（卡 §12）。PRE-SYNC 代码/测试 SHA `8045e23`；§11 文档套 `2e9d18a`；
FINAL WP-05 工作流安全修复代码 SHA `f2d7951`。

| # | SHA | 工作包 | 变更 |
|---|---|---|---|
| 1 | `797db11ef255a091619599274ddc56ac7cba5561` | WP-01 统一 Checker Artifact Contract（单一权威路径表 + containment） | 16 files, +522/-26 |
| 2 | `c1c48bafbab200e08550cdccc11ceabe5f7172e7` | WP-03 Runtime Path Registry + 运行态隔离 | 4 files, +177/-8 |
| 3 | `629d15da25d216d30fd9d655f802a70cec539ffc` | WP-04 脚手架 `.aegis/.gitignore` 幂等安全合并 | 3 files, +139 |
| 4 | `c2ab725e59d5299ffb7f0756e42d1334d4071cb9` | WP-06 ledger 并发/重放错误语义区分 | 2 files, +146/-9 |
| 5 | `2c983319ad8fec5f51d3b8926106c1631ab1cb60` | WP-07 嵌套 `.aegis/.aegis/` 只读归属报告 | 4 files, +277 |
| 6 | `dccbed4fad159cf978818900992dc31d11a95aab` | WP-02 审批闸门 Baseline 生命周期 + 只读 COMPARE 接入 run | 7 files, +2514/-8 |
| 7 | `aca6f0d42acfda030c1b700e4c6ab916591b37a6` | WP-08 真实 Java+MyBatis E2E Fixture（卡 §9）+ 主链路 hook 修复 | 3 files, +392/-1 |
| 8 | `8045e23abf6ebcd744f87266dfd092d7a441ec00` | WP-05 可部署 Trusted Runner 包（卡 §6） | 8 files, +2066 |
| 9 | `ea91ce1a1f97f7db61f101305f55cd530c80f465` | docs: PRE-SYNC 交付报告（卡 §10/§13） | 1 file, +131 |
| 10 | `2e9d18ad0e9cb5f26b90aff15ef730734c17b9ae` | docs: PRE-SYNC §11 交付文件套（known-gaps/backlog/commit-list/Trace/ADR-0013 addendum） | 代码树相对 8045e23 无差异 |
| 11 | `f2d79516267fc4853c67ca050cd1920f3ed8ac58` | fix(wp05): Trusted 工作流安全边界（P0：固定可信 Core ref + PR 数据隔离 + fail-closed 守卫 + 14 安全测试） | 3 files |
| 12 | （本提交） | docs: FINAL WP-05 收尾（手册可信来源边界/commit-list/Trace/known-gaps/交付报告） | 文档增量 |

> 最终交付 HEAD = 第 12 行 docs 提交 SHA（推送后见两远端 feature 分支）。
> canonical 全量在 FINAL WP-05 代码态：**1642 tests OK（skipped=6），exit 0**
> （1628 历史保留 + 14 新工作流安全测试）。

## WP-05 FINAL TRUSTED EXECUTION CLOSURE（本轮，基线 b11f143 → 最终 3d3ac18）

| # | SHA | 工作包 | 变更 |
|---|---|---|---|
| 13 | `360ecdd` | WP-A 双根配置模型 + loader rebase + 隔离 runtime artifact | core/models,loader,engine/artifact,scheduler + trace |
| 14 | `531107c` | Source Adapter + Source Gate（不可信源码扫描完整性 + 攻击 21–28） | +source_adapter,source_gate,18 测试 |
| 15 | `0ccc899` | WP-A2 源码树 scanner 切 scan_root（arch/security/mapper/quality）+ 威胁模型 trace | 4 checker + threat-model.json |
| 16 | `81d97eb` | WP-A2 health/asset 切 scan_root；registry checker 保持可信根 | 2 checker |
| 17 | `6e07461` | P0-A 端到端证明（可信引擎实扫不可信 PR 源码） | +test_wp05_dualroot_scan |
| 18 | `224f077` | P0-B 可信 workflow 来源隔离（workflow_run + 双守卫） | +pr-scan.yml,重写 trusted-approval.yml,+2 守卫,测试演进 |
| 19 | `3d3ac18` | WP-C 空 PR fail-closed 端到端证明 | dualroot 测试 +1 |

> **最终 SHA `3d3ac18112824ce2a89d02ff3a96574f1cb6e418`**；22 文件 +1779/-201。
> canonical 全量：**1680 tests OK（skipped=6），exit 0**（1642 历史 + 18 source-adapter + 5 dualroot + 15 workflow 净增）。
> 真实 GitHub Actions 远程首跑需管理员授权，尚未执行（不宣称远程 CI 已验证）。

## 远端与 main 区别（卡 §4）
- GitHub 权威 `github` = https://github.com/yuge-demo/aegis.git
- Gitee 镜像 `origin` = https://gitee.com/adees_undefined/aegis
- 推送后两远端 **feature 分支** SHA 一致（MIRROR_CONSISTENT=YES）。
- **main 分叉说明**：本地 main 与 Gitee main = `668b296f2481a1de325319a523125721aaa2cf1e`；
  **GitHub main = `39626a0742eb6eb00f143c9f37dac47e782877c2`**（与本地/Gitee 不同源，
  系远端 main 另行推进）。本轮**不修改、不推送任何 main**；功能分支基于本地 main
  `668b296` 谱系，与 GitHub main `39626a0` 的区别仅在于远端 main 的独立演进，
  不影响本功能分支的交付与验收。
- Tag `aegis-v1.0.0`（`220e326`）未移动。

## WP-13 — PRODUCTION READINESS CLOSURE（基线 `0ff9cd3`）

| # | 提交 | 内容 | 验证 |
|---|---|---|---|
| 43 | `c26e8fe` | WP-01 代码：asset legacy 经 runtime_base 原子写；写失败 BLOCKED；baseline 消费者同源 | TestWP01 6/6 |
| 44 | `6868b00` | WP-01 测试 | 6 真实子进程 |
| 45 | `509d01e` | WP-02 代码：Scan Manifest v2 + 合法 SKIPPED 分类 + fail-closed block | TestWP02 9/9 |
| 46 | `1f75fa2` | WP-02 测试 | 9 真实双根链路 |
| 47 | `e6a49b7` | WP-03 代码：governance.mode + baseline-aware gate（observe opt-in / enforce） | TestWP03 9/9 |
| 48 | `3485de1` | WP-03 测试（真实 propose/approve/apply + 策略矩阵） | 9 |
| 49 | `e4c35bf` | WP-04 测试：完整主链路 E2E 最终断言 | 4 真实 CLI |
| 50 | `ee242e3` | WP-05 代码：部署版/模板收敛 + 显式 --config + Fork/唯一 PR fail-closed | TestWP05 3/3 |
| 51 | `6d2319f` | WP-05 测试：workflow 契约一致性 | 3 |
| 52 | （docs 提交） | ADR-0013 / Artifact Contract / Baseline Lifecycle / Trusted Runner Manual / known-gaps / backlog / commit-list / trace / 最终报告 | 文档与实现一致 |

> canonical 全量：**1810 OK (skipped=6)**，≈256.8s，exit 0（1779 历史 + 31 新增，零删减）。
> 保护：main `668b296` 未动、Tag `220e326` 未动、未合并/未发布、未改业务项目、`.aegis/.aegis/` 未触碰。
