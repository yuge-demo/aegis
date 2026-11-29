# WP-07 — Nested `.aegis/.aegis/` Ownership Report (read-only)

- 日期：2026-11-29
- 范围：只读归属检查。**未删除、未移动、未修改**任何文件（任务卡 §1：不触碰其他会话遗留 `.aegis/.aegis/`，除非先确认归属并获得明确授权）。
- 工具：`.aegis/scripts/aegis-ownership-report.py`（严格只读，退出码恒 0，是报告不是门禁）。
- 机器可读证据：`docs/aegis-v1.1-delivery/nested-aegis-ownership-report.json`。

## 结论

`.aegis/.aegis/` 是**其他会话遗留的未跟踪运行态产物（runtime-exhaust）**，不是有意初始化的脚手架，也不含任何权威配置 / Baseline / Finding / ADR 记录。本轮**保持原样不动**，清理需归属人明确授权。

## 证据

| 项 | 值 |
|---|---|
| 路径 | `.aegis/.aegis` |
| Git 跟踪 | 未跟踪（`git ls-files` 为空；`git status` 显示 `?? .aegis/.aegis/`） |
| 文件数 / 体积 | 5 个文件 / 3941 字节 |
| 项目配置 | 无 `aegis-project.yaml`（排除“有意脚手架”） |
| 分类 | runtime-exhaust（仅 `assessments/` 与 `state/` 输出） |

文件清单与来源判定：

| 文件 | 字节 | mtime (UTC) | 来源判定 |
|---|---|---|---|
| `assessments/contract/contract-scan.json` | 849 | 2026-11-29T04:49:05Z | contract-check 运行产物，`project_root` 指向 `…/aegis/.aegis`，`execution_status=UNKNOWN`（`'NoneType' object is not iterable`），version `1.1.0-wpc` |
| `state/ci/phase5-1795746954.json` | 773 | 2026-11-27T02:35:54Z | CI 运行态，version `0.5.0-draft`，overall BLOCKED |
| `state/ci/phase5-1795748447.json` | 773 | 2026-11-27T03:00:47Z | 同上 |
| `state/ci/phase5-1795750457.json` | 773 | 2026-11-27T03:34:17Z | 同上 |
| `state/ci/phase5-1795750463.json` | 773 | 2026-11-27T03:34:23Z | 同上 |

成因：当 Checker / CI 以 `.aegis/` 自身为工作目录（project root）运行时，会在其下再写出一层 `.aegis/`，形成嵌套运行态产物。contract-scan 的 `project_root` 字段与 11-29 的 mtime 表明今日另一会话曾以 `.aegis` 为根跑 contract-check；11-27 的 `state/ci` 来自更早会话的 CI 运行。

## 处置

- 本轮动作：**无**（保持原样）。符合 §1「不触碰其他会话遗留 `.aegis/.aegis/`」与「不删除历史 Finding/Baseline/ADR/Trace/Artifact」。
- 建议：如需清理，先由归属会话确认授权，再**仅**删除该嵌套运行态目录（不得递归删除顶层 `.aegis/` 的任何权威内容）。
- 防复发：WP-03 运行态目录隔离（Runtime Path Registry）+ WP-04 `.aegis/.gitignore` 幂等合并已将 `state/`、`evidence/` 运行态产物排除出版本控制与变更证据，降低嵌套运行态污染进入提交的概率。

## 复现

```sh
python3 .aegis/scripts/aegis-ownership-report.py /Users/lianyu_1/GHXXB/aegis
```
