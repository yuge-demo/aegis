# AEGIS v1.1 PRE-SYNC 交付报告

- 仓库：`yuge-demo/aegis`（GitHub 权威）／镜像 `adees_undefined/aegis`（Gitee）
- 分支：`feature/aegis-v1.1-workflow-readiness`
- 执行模式：Batch Fix（一次性完成全部工作包）
- 基线远端 HEAD：`fbf39a7`
- **代码/测试 SHA：`8045e23abf6ebcd744f87266dfd092d7a441ec00`**
- 最终验收：ChatGPT 独立验收（本报告随附证据）

> 本轮只解决实际运行阻塞及同步前必要问题，不启动第二轮优化。

---

## 1. 测试记录（卡 §10）

| 项 | 值 |
|---|---|
| 命令 | `python3 -m unittest discover -s tests -t .`（cwd=`.aegis`）|
| 测试总数 | **1628** |
| PASS | **1622** |
| FAIL | **0** |
| ERROR | **0** |
| SKIPPED | **6**（环境条件跳过，非失败）|
| 耗时 | **171.592s** |
| 退出码 | **0** |
| Git SHA | `8045e23abf6ebcd744f87266dfd092d7a441ec00` |

- 全量 canonical 套件由父 Agent 独立重跑核实（非子代理自报）。
- 6 个 SKIPPED 为环境条件跳过（`skipIf/skipUnless`，分布于 debt/security/project-config/finding-normalizer 等模块），不计为失败。
- 历史测试未删减；新增 WP-01~WP-08 测试全部纳入同一 discover 套件。
- 单元测试通过**不替代**真实主链路集成测试——见 §3 真实运行证据。

## 2. 工作包提交（卡 §12，每包独立提交）

| WP | 提交 | 内容 |
|---|---|---|
| WP-01 | `797db11` | 统一 Checker Artifact Contract（单一权威路径表 + containment 校验）|
| WP-03 | `c1c48ba` | Runtime Path Registry + 运行态输出隔离 |
| WP-04 | `629d15d` | 脚手架 `.aegis/.gitignore` 幂等安全合并 |
| WP-06 | `c2ab725` | ledger 并发/重放错误语义区分 |
| WP-07 | `2c98331` | 嵌套 `.aegis/.aegis/` 只读归属报告 |
| WP-02 | `dccbed4` | 审批闸门 Baseline 生命周期（propose/review/approve/apply）+ 只读 COMPARE 接入 aegis run |
| WP-08 | `aca6f0d` | 真实 Java+MyBatis E2E 验收夹具（卡 §9）+ 主链路 hook 修复 |
| WP-05 | `8045e23` | 可部署 Trusted Runner 包（卡 §6）|

## 3. 真实主链路运行结果（卡 §9 / §13）

全部经**真实入口**驱动：真实 CLI（`aegis.py run`）、真实安装 hook（`aegis-install.py init --git-hook`）、真实 `git commit`、真实审批闸门 API。无 Mock 虚假路径。E2E 套件 `tests/test_e2e_fixtures.py` 共 **13 用例全绿**。

### Fixture 1 — 清洁新初始化项目（真实 full 主链路）
```
aegis.py run --config <proj> --mode full --json
returncode = 0   overall = PASS   risk_tier = LOW
core-four: arch=PASS mapper=PASS asset=PASS health=PASS
baseline.state = NOT_INITIALIZED   （明确识别，未假装豁免）
```
- 正常项目不因 Artifact 路径问题 BLOCKED；无真实问题时 PASS；LOW 风险未被误升档。
- 7 个未采纳域 `NOT_ADOPTED → applicable=False`，不参与聚合（WP-08 修复），故清洁全 Registry 得 PASS 而非 SKIPPED。

### Fixture 2 — 历史债务项目 + 审批闸门 Baseline 生命周期
```
真实 full 扫描（建基线前）: returncode=2 overall=FAIL findings=14 baseline=NOT_INITIALIZED
PROPOSE（真实 CLI baseline propose）: rc=0, proposal 加载成功, load_issues=[]
审批闸门:
  未审批 apply        -> ok=False，正式基线未写入
  AI 审批             -> 拒绝，原因 BASELINE_AI_APPROVE_FORBIDDEN
  可信人工 approve+apply -> state=APPROVED, apply ok=True, 正式基线写入
COMPARE（未改动）      : scan_state=COMPLETE, view_counts={UNCHANGED:14}（历史完整保留）
COMPARE（解决1+新增1） : view_counts={NEW:4, NOT_COMPARABLE:2, UNCHANGED:12}
                         counts={EXISTING:12, NEW:4, NOT_COMPARABLE:2}
```
- 历史问题不因扫描路径变化/文件重命名/Finding 重构而静默消失：删除 mapper 后 digest 变化 → `ARTIFACT_DIGEST_CHANGED` → `NOT_COMPARABLE`（RESOLVED=0 为正确 fail-closed 行为，非静默解决）。
- 复用现有 Finding 身份与归一化机制（稳定 `afid1:` 身份）。
- 无 Baseline 项目明确 `NOT_INITIALIZED`；扫描证据不可信时 Baseline 不 PASS。

### Fixture 3 — 清洁项目 + 真实 pre-commit hook
```
真实 run: overall=PASS risk_tier=LOW returncode=0
真实安装 hook: install rc=0
真实 git commit（清洁正常提交，经过 hook）: returncode=0
hook 输出: AEGIS_GATE: PASS   （未错误阻止正常提交）
```

### Fixture 4 — 故障注入一律 fail-closed（6 用例）
| 用例 | 故障 | 结果 |
|---|---|---|
| `test_zero_file_scan_blocked` | 扫描零文件 | BLOCKED |
| `test_corrupt_baseline_blocked` | Baseline 损坏 | BLOCKED |
| `test_missing_checker_blocked` | Checker 缺失 | BLOCKED |
| `test_artifact_missing_fail_closed` | Artifact 缺失 | fail-closed |
| `test_evidence_identity_error_fail_closed` | 证据身份错误 | fail-closed |
| `test_git_failure_not_blind_low` | Git 状态失败 | 不盲判 LOW |

## 4. 主链路修复（WP-08）

1. **未采纳域聚合**：`scheduler.py` 对 `NOT_ADOPTED` 域置 `applicable=False`。`aggregate_gate` 仅聚合 applicable，避免清洁全 Registry 被未采纳域拖成 SKIPPED（违反 §9）。核心 required checker 不走该分支，fail-closed 不受影响。
2. **收窄豁免**：`baseline_stage.py` 仅当「`mode==incremental` + `BASELINE_NOT_INITIALIZED` + `fr.status==SCAN_INCOMPLETE` + 无 missues + 无 build_issues」（有效但部分的增量扫描且无正式基线）不 block；真实完整性失败（artifact 缺失/损坏/身份不匹配）与正式基线下的不可信扫描一律 fail-closed（§F）。`BASELINE_CORRUPT_OR_MISMATCHED` 始终 block。

## 5. WP-05 Trusted Runner（卡 §6）

构建于既有 F1 信任边界之上（`approval_trust.py`、`trust_fixtures.py` **未改动**）：
- `core/trust/runner.py`：PUBLIC-only bundle 生成、HMAC attestation（复用 `compute_attestation`）、受保护 ledger 初始化（复用 `ApprovalLedger`）、env 注入与只读 secret-safe 诊断。fail-closed 的项目外/权限/属主校验；secret 永不打印、永不接受于 argv、全输出脱敏。
- `scripts/aegis-trusted-runner.py`：`init-ledger / gen-bundle / attest / run-local / diagnose` CLI。
- `runners/github-actions/aegis-trusted-approval.yml`：`pull_request`（fork 安全）参考工作流；不可信 agent job（无 secrets）+ 受保护 `aegis-trusted` gate job；跨边界仅 PUBLIC artifact；`runner.temp` 信任存储；`contents:read` 最小权限。
- `runners/local/` + `docs/trusted-runner-manual.md`：部署与信任边界指南。
- `tests/test_wp05_trusted_runner.py`：**51 用例全绿**（bundle/attestation 往返、受保护存储 fail-closed、CLI 子进程、重放消耗）。

## 6. 保护项核验（卡 §1）

| 保护项 | 状态 |
|---|---|
| `main` | `668b296` 未修改 |
| `aegis-v1.0.0` Tag | `220e326` 未移动 |
| 合并/发布 | 未执行 |
| 其他会话未提交文件 | 未修改 |
| budget-server / zichan-0324 业务代码 | 未触碰 |
| 嵌套 `.aegis/.aegis/` | 未打开（WP-07 仅只读归属报告）|
| 历史 Finding/Baseline/ADR/Trace/Artifact | 未删除 |

## 7. 未决事项与限制（诚实声明）

- **GitHub Actions 工作流**仅做 `yaml.safe_load` + 隔离结构静态断言，**未在真实 Actions 环境执行**（需真实 GitHub 仓库 environment，本机无法 provision）。
- 6 个 SKIPPED 为环境条件跳过；canonical skipped 计数在 6/7 间波动系环境相关 skip，非测试不稳定。
- E2E 13 用例依赖 mtime 新鲜度与真实 git，仅本机多次全绿；CI/其他环境稳定性待真实 CI 验证。
- Gitee 镜像一致性以推送后远端 SHA 核对为准（见交付回执）。

## 8. 停止声明（卡 §13）

1. 停止开发。2. 不进入第二轮。3. 不同步 budget-server / zichan-0324。4. 完整测试报告（本文件）。5. 真实 Java+MyBatis 主链路运行结果（§3）。6. Baseline 生命周期运行结果（§3 Fixture 2）。7. 最终 Git SHA（见交付回执）。8. 交 ChatGPT 独立验收。

**不允许再以单元测试全部通过作为完整交付的替代**——本报告同时附真实主链路集成证据。

## 9. 交付文件索引（卡 §11）

| 文件 | 状态 |
|---|---|
| `docs/aegis-v1.1-presync-delivery-report.md` | 本测试报告 |
| `docs/artifact-contract.md` | WP-01 Artifact Contract |
| `docs/baseline-lifecycle.md` | WP-02 Baseline 生命周期 |
| `docs/installation-gitignore.md` | WP-04 Installation / Gitignore |
| `docs/trusted-runner-manual.md` | WP-05 Trusted Runner 使用手册 |
| `docs/known-gaps.md` | 已实现/已测试/真实Fixture/需外部权限/仍未接入 分级 |
| `docs/optimization-backlog.md` | 第二轮 backlog（本轮不做） |
| `docs/commit-list.md` | 工作包提交清单 |
| `traces/2026-11-29-aegis-v11-presync-hermes.yaml` | Development Trace |
| `governance/adr/ADR-0013-...md` | PRE-SYNC addendum（保留 R1–R5 原文） |
| Universal Governance Blueprint | N/A（本轮无结构性蓝图变更，additive） |

## 10. FINAL WP-05 — Trusted 工作流安全边界修复（基线 `2e9d18a`）

**P0**：原 `trusted-gate` 用默认 `actions/checkout@v4`，在 `pull_request` 下检出 PR 合并提交，
使不可信 PR 自带的 runner 脚本/引擎/checker 命令带着 runner secret 执行。

**修复**（仅工作流安全边界，不重构其他治理模块）：
- 可信 Core 固定 `ref: ${{ vars.AEGIS_TRUSTED_CORE_REF }}`（受保护分支/SHA，绝不 PR merge）。
- fail-closed 守卫 `runners/github-actions/verify-trusted-source.sh`：ref 未设 / HEAD==PR head|merge ⇒ exit 1。
- PR 源码隔离到 `pr-source-data/`（仅扫描数据，绝不执行/source/作配置权威）。
- runner/引擎/checker 命令均来自可信 checkout；secret 仅 attest/gate 步骤；公共 artifact 不含 secret。
- 人工环境审批不能替代可信代码来源验证。

**新增测试**：`tests/test_wp05_workflow_security.py` **14 用例**（8 静态边界 + 4 守卫真实 git 子进程
+ 2 缺失 Runner HIGH/CRITICAL BLOCKED 真实引擎子进程）。

**回归**：canonical 全量 **1642 tests OK（skipped=6），exit 0**（1628 历史保留 + 14 新）。
代码 SHA `f2d79516267fc4853c67ca050cd1920f3ed8ac58`。

**远程 CI**：真实 GitHub Actions **尚未运行**，**不宣称已完成远程 CI 验证**；远程首跑须管理员
完成 `trusted-runner-manual.md` §3.2 配置后另行验收。

**main 区别**：本地/Gitee main `668b296`；GitHub main `39626a0`（独立演进）。本轮不动 main，
仅推送 feature 分支；两远端 feature SHA 一致。

**停止**：完成后停止，不扩大范围；交 ChatGPT 独立验收。