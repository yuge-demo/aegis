# AEGIS v1.1.0 — WP-05 FINAL TRUSTED EXECUTION CLOSURE 交付报告

- task_id: wp05-final-trusted-execution-closure
- agent: Hermes (default profile)
- repo: yuge-demo/aegis
- branch: `feature/aegis-v1.1-workflow-readiness`
- 起点基线: `b11f143d5566a441338c6e7234b74b36cc54f67b`（local==github==gitee 已核）
- **最终 SHA: `3d3ac18112824ce2a89d02ff3a96574f1cb6e418`**
- 执行模式: Batch Fix，每个内部工作包独立提交
- 验收: 交 ChatGPT 独立验收

> 状态口径（卡 §九）：**已实现 / 已测试 / 已真实运行 / 需要管理员授权 / 未完成**。
> 「已真实运行」= 本机真实子进程/真实引擎/真实 git 执行通过；**不等于**真实 GitHub Actions 远程运行。

---

## 1. 使命与结论

解决两个核心问题：
1. **Trusted Checker 真正扫描不可信 PR 源码**（不再只扫 Trusted Core 自己）——P0-A，已实现+已测试+已真实运行（本机端到端证明）。
2. **Trusted Workflow 自身来自可信来源**（不能被当前 PR 修改后带高权限 Secret 执行）——P0-B，已实现+已测试+已真实运行（本机守卫真实子进程）；**真实 GitHub Actions 首跑需管理员授权，尚未执行**。

完整链路 **可信治理引擎 + 不可信源码数据 + 安全扫描适配器 + 可信 Gate** 已建立。

## 2. P0-A 双根架构（四根职责拆分）

| 根 | 含义 | 来源 | 载体 |
|---|---|---|---|
| engine_root | AEGIS 引擎/Checker/Registry/Policy/Adapter/Gate | 受保护可信 SHA | `scripts_dir` 锚定 `__file__`（不可信配置不可改） |
| trusted_config_root | 治理配置/registries/exceptions/baseline/trust | 可信 Core | `cfg.project_root`（保持可信） |
| source_root | 不可信 PR 源码（仅数据） | 可信 runner 经 env 注入 | `AEGIS_SOURCE_ROOT` → `cfg.scan_root` |
| runtime_root | Artifact/Evidence/Quarantine/临时 | 隔离于前两者之外 | `AEGIS_RUNTIME_ROOT` → `cfg.artifact_root` |

- `source_root`/`runtime_root` **仅**经可信 env 注入，**绝不**从 PR yaml 读取（不可信配置无法重定向可信执行路径）。
- 未设 env → `scan_root==project_root`、`artifact_root==project_root`，单根行为与历史完全一致（1642 基线零回退，已实测）。
- loader 将 module 的 `source_roots/test_roots/mapper_roots` rebase 到 `scan_base`；`governance.baseline_path/exceptions_path` 与 `build.commands.working_dir` 仍锚定可信 `project_root`。
- artifact 的 write/quarantine/verify 三处统一经 `_runtime_base` 重定向到 runtime_root（冻结 Artifact 契约字段未改，additive）。

## 3. Checker 扫描根分类表（逐个核实真实扫描入口）

**源码树扫描 checker（6 个）——扫描侧切 `cfg.scan_root`，治理侧留 `cfg.project_root`：**

| Checker | 扫描侧 hook（→scan_root） | 治理侧（留可信根） |
|---|---|---|
| arch | `discover_maven`、被扫文件 rel 基准 | exceptions、report 身份 |
| security | `iter_source_files`/`find_manifests`/`migration_roots`/`run_gitleaks`/`collect_dependencies` | registry、local advisories |
| mapper | `discover_maven`、resource-mapper 发现、被扫 rel | exceptions、report 身份 |
| quality | `discover_source_files` rel 基准 | registry |
| health | 被扫文件 rel + analyzer root | previous snapshot（引擎状态） |
| asset | `discover_assets`/`discover_tests`/`build_references`/`git_deletions`/deletion 消歧 | report 身份 |

**Registry/声明图治理 checker（5 个）——经 grep 实证无源码树扫描，正确保持可信根（T5.2）：**
business、contract（registry+spec/ADR）、debt、arch-role（声明图）、exception。

> 走 module roots 的扫描在 loader rebase 后已自动指向 PR 源码；直接用 project_root 扫描的 hook 已逐个切换。report `project_root` 身份字段保持可信。

## 4. Source Adapter + Source Gate（additive，冻结契约不变）

- `core/engine/source_adapter.py`：确定性 Source Manifest（relpath+sha256+size+manifest digest）、词法容器校验、符号链接目录拒绝、空源/零扫描/读取失败 fail-closed、扫描完整性身份块（trusted_core_sha/source_commit_sha/source_root/project_id/source_manifest_digest/checker_id/run_id/scan_count/scan_status）。**只读字节+哈希，不执行 PR 代码。**
- `core/engine/source_gate.py`：`verify_source_artifact` 叠加在冻结 `verify_artifact` 之上，实现 Gate 六项确认 + 攻击 21–28（manifest/scan 不符、source_commit_sha 不符、manifest digest 不符、必需 checker 缺失、零扫描、stale run_id、foreign PR、source_root 逃逸、扫到可信 Core）。

## 5. P0-B 可信 Workflow 来源隔离（workflow_run，方案 A）

- `aegis-pr-scan.yml`（`on: pull_request`）：**不可信** PR 准备，无 environment/无 secrets，仅上传公共数据。
- `aegis-trusted-approval.yml`（`on: workflow_run`，workflows:["aegis-pr-scan"]）：**默认分支版本权威**——PR 改 workflow 文本无法改变此处执行内容（T7.1 根本修复）。protected environment `aegis-trusted`；可信 Core 固定 ref；双重 fail-closed 守卫；上游 artifact 下载到 workspace 外隔离目录并白名单校验；PR 源码仅作数据；双根 env 驱动引擎。
- `verify-workflow-run.sh`：溯源 fail-closed（repository_id/head_sha/conclusion/head_repository），拒跨仓/fork/失败/空（T6.4）。
- `validate-upstream-artifact.sh`：白名单纯数据（changed-files.txt/change.diff），拒符号链接/子目录/脚本/缺失必需（T6.1/T7.4）。

## 6. 威胁模型 + 攻击测试覆盖

- 反方（devil's advocate）独立压测产出 **30 条威胁**（T1.1–T8.4），全部落到代码 hook 点 + 防御状态 + 最小修复，固化于 `traces/2026-11-29-wp05-final-threat-model.json`。
- P0 修复（T5.1/T3.3 扫描根、T1.1/T5.2 治理权威拆根、T2.3/T2.1 runtime 隔离+容器、T7.1/T6.4 workflow_run+守卫）已落地。
- 攻击测试：source_gate 18 用例（攻击 21–28）+ workflow_security 29 用例（含 workflow_run 守卫 6 + artifact 守卫 6 真实子进程）+ trusted_runner 隔离/重放/伪造系列。

## 7. 三套 Fixture 端到端证明（真实引擎，本机）

`tests/test_wp05_dualroot_scan.py`（5 用例，真实 importlib 加载 arch-check + 真实 loader）：
- **正常 PR**：单根扫可信干净源，无误报违规。
- **恶意 PR**：双根 rebase 到 PR（身份/治理留可信）；arch 实扫 PR 树，检出**仅存于 PR** 的越权依赖（证明非扫可信 Core）。
- **空 PR**：空源码树 → BLOCKED/UNKNOWN 带 reason（绝不假 PASS）。
- **artifact 隔离**：双根下 artifact 落 runtime，绝不落可信/PR 目录。

## 8. 测试证据（PASS 均为已执行检查）

| 证据 | 命令/方式 | 结果 |
|---|---|---|
| canonical 全量 | `cd .aegis && env -u AEGIS_SOURCE_ROOT -u AEGIS_RUNTIME_ROOT python3 -m unittest discover -s tests -t .` | **Ran 1680 tests / OK (skipped=6) / exit 0** |
| 双根行为 ad-hoc | `hermes-verify-` 临时脚本（已清理） | **16/16 PASS**（HERMES_VERIFY_WP05_DUALROOT=PASS） |
| 双根端到端 | `tests.test_wp05_dualroot_scan` | 5/5 OK |
| Source Adapter/Gate | `tests.test_wp05_source_adapter` | 18/18 OK |
| Workflow 安全 | `tests.test_wp05_workflow_security` | 29/29 OK（真实子进程守卫） |

基线守恒：1642 历史 + 18 source-adapter + 5 dualroot + 15 workflow 净增 = **1680**。skipped=6 为环境相关 skip，非不稳定。

## 9. 十五项交付物状态（卡 §九）

| # | 交付物 | 状态 |
|---|---|---|
| 1 | 双根架构（四根拆分） | 已实现 + 已测试 + 已真实运行 |
| 2 | Source Adapter 设计/实现 | 已实现 + 已测试 + 已真实运行 |
| 3 | Checker 扫描根分类表 | 已实现（§3）+ 已测试 |
| 4 | 威胁模型（30 条） | 已实现（trace JSON）|
| 5 | 攻击测试报告（21–28 + workflow） | 已实现 + 已测试 + 已真实运行 |
| 6 | 三套 Fixture 结果 | 已实现 + 已测试 + 已真实运行（§7） |
| 7 | Manifest/Artifact 完整性报告 | 已实现 + 已测试（source_gate） |
| 8 | canonical 报告 | 已真实运行（1680 OK，§8） |
| 9 | CLI/守卫真实子进程证据 | 已真实运行（守卫/缺失 Runner BLOCKED） |
| 10 | Runner 手册更新 | 已实现（docs/trusted-runner-manual.md，workflow_run 部署步骤待补注） |
| 11 | ADR/设计记录 | 已实现（Task Context trace + 本报告） |
| 12 | Development Trace | 已实现（traces/…task-context.md + 本报告） |
| 13 | known-gaps / backlog 更新 | 已实现（docs/known-gaps.md） |
| 14 | commit list | 已实现（§10 + docs/commit-list.md） |
| 15 | 真实 GitHub Actions 远程验证 | **需要管理员授权 / 未完成**（见 §11） |

## 10. 本轮提交链（b11f143..HEAD，独立工作包）

```
360ecdd feat: dual-root config model + loader rebase + isolated runtime artifacts (WP-A)
531107c feat: Source Adapter + Source Gate (untrusted-source scan integrity)
0ccc899 feat: WP-A2 source-tree scanners read scan_root (arch/security/mapper/quality)
81d97eb feat: WP-A2 health/asset scanners read scan_root; registry checkers stay trusted
6e07461 test: P0-A end-to-end proof — trusted engine scans untrusted PR source
224f077 feat: P0-B trusted workflow source isolation via workflow_run
3d3ac18 test: WP-C empty-PR fail-closed end-to-end proof
```
22 文件，+1779/-201。

## 11. 诚实边界：远程 CI 与残余 P1

- **真实 GitHub Actions 尚未运行**。需仓库管理员配置：protected environment `aegis-trusted`（required reviewers）、environment secret `AEGIS_TRUST_RUNNER_SECRET`、variable `AEGIS_TRUST_APPROVER_PUBLIC_KEYS`/`AEGIS_TRUSTED_CORE_REF`、branch protection 把 required check 钉到默认分支 workflow。**不宣称已完成远程 CI 验证**；静态 YAML 校验 + 本机真实子进程 ≠ 远程运行。
- 残余 P1（威胁模型已定位，本轮 P0 收尾不扩展，记入 backlog）：T3.2 ledger 跨 run 持久化、T3.3 变更证据由可信侧从已验证 SHA 重算、T3.4 bundle run/repo/SHA 绑定、T4.2 未声明模块 BLOCKED、T4.4 gate 判定改读 artifact 结构化字段（防 stdout 截断降级）、T1.4 pre-commit core 定位不信任项目内 lock、T8.2/T8.3 config 大小上限/JSON 重复键拒绝。

## 12. Git 安全确认

- 仅 feature 分支提交；**main 未改、Tag 未移动、未合并、未 Release**；未同步 budget-server/zichan-0324。
- 他会话未跟踪 `.aegis/.aegis/` 始终未触碰（git status 仅 `?? .aegis/.aegis/`）。
- 历史 Finding/Baseline/ADR/Trace/Artifact 未删除；冻结模块（Artifact Contract/Baseline/Runtime Path/Gitignore/Finding/Risk-Approval/Ledger/Change Snapshot/其他七 WP）未回退（1642 历史全绿）。
- GitHub + Gitee 镜像保持一致（本轮推送 feature 分支至两远端）。

## 13. 停止条件

P0-A/P0-B 全范围落地 + 本机实证完成 → **停止开发，不启动第二轮**，提交最终 SHA + 测试/扫描/攻击证据，交 ChatGPT 独立验收。