# Commit List — AEGIS v1.1 PRE-SYNC

分支 `feature/aegis-v1.1-workflow-readiness`，基线远端 HEAD `fbf39a7`。
每工作包独立提交（卡 §12）。代码/测试 SHA `8045e23`；文档增量至 `ea91ce1`。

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

> §11 文档套（artifact-contract / baseline-lifecycle / installation-gitignore /
> known-gaps / optimization-backlog / commit-list / Development Trace / ADR-0013 addendum）
> 于交付报告之后补充提交，SHA 见最终交付回执。

## 远端
- GitHub 权威 `github` = https://github.com/yuge-demo/aegis.git
- Gitee 镜像 `origin` = https://gitee.com/adees_undefined/aegis
- 推送后两远端 feature 分支 SHA 一致（MIRROR_CONSISTENT=YES）。
- main / Tag 未推送、未修改。