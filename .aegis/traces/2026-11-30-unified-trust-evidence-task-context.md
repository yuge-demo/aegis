# Task Context — AEGIS v1.1.0 UNIFIED TRUST & EVIDENCE CLOSURE

- task_id: `unified-trust-evidence-closure`
- agent: Hermes (default)
- date: 2026-11-30
- repo: `yuge-demo/aegis`
- branch: `feature/aegis-v1.1-workflow-readiness`
- baseline (local = github = origin, verified): `02f65f5e49eeef9e02d410f7027d7ffeaca44cfa`
- historical test baseline: **1680 tests / skipped=6**（必须全保留）
- risk_tier: **HIGH**（跨模块治理引擎 + 可信证据链 + Gate 状态机 + 安全关键，硬触发：权限/信任边界、状态机、存量证据契约）
- execution: Batch Fix，依赖序推进，每 WP 独立提交；用户已授权持续推进（卡 §13）。

## 1. 适用规则（registry 选择，非全量加载）

| 规则 | 适用原因 | 验证 |
|---|---|---|
| EQ-05 单一权威 | 复用 resolve_change_evidence / aggregate_gate / verify_artifact / classify_gate，不另起分类 | grep 无重复业务规则 |
| EQ-08 错误分级 | 每个证据失败路径分 Tier1/2/3，fail-closed→BLOCKED/UNKNOWN，禁静默 catch | 攻击测试断言 |
| EQ-04 抽象命名 | 新模块命名真实能力（change_evidence / source_pipeline / coverage） | 评审 |
| EQ-06 删除治理 | 不删历史 Finding/Baseline/ADR/Trace；改前反向 grep | git diff 审查 |
| EQ-09 测试证据 | 每 WP 真实运行 + canonical 全量；PASS 需执行证据 | unittest exit 0 |
| EQ-10 持久契约 | Artifact Contract 加性变更，不破坏历史消费者 | 1680 回归 |
| EQ-11 安全 | 不可信 PR 仅作数据；禁执行 PR 代码/Hook/脚本；路径容器 | 攻击 E2E |
| ARCH-002/003 | 新模块依赖方向：engine→source_adapter/source_gate/change_evidence，不反向 | import 审查 |

## 2. 现状缺口（源码实证）

- `run_governance`（core/engine/run.py:31-139）：schedule_checkers→run_baseline_compare→aggregate_gate→resolve_change_evidence→risk→approval→evidence。**source_adapter / source_gate 完全未被调用**。
- `resolve_change_evidence`（risk.py:370）：基于 project_root 工作树 git + supplied floor；**无 PR base/head SHA 身份、无 workflow_run 交叉验证、无 trusted diff base..head**。
- `source_gate.verify_source_artifact`（source_gate.py:35）：已存在但**无调用方**；路径包含用 `os.path.normpath` 词法检查，未处理 realpath/symlink/runtime 重叠（卡 §5 要求修正）。
- `build_source_manifest`（source_adapter.py:103）：SOURCE_SUFFIXES 白名单（漏二进制/静态资产）；**无 pre/post 快照、无 mode/delete 检测**（卡 §6）。
- Checker artifact：scheduler 读 `summary.scanned_files/discovered_files`（scheduler.py:79-92）；**无 scanned_paths/skipped_paths/scan_status/source_manifest_digest 覆盖契约**（卡 §4）。
- Artifact 身份：verify_artifact 校验 run_id/project_id/checker_id/freshness/digest；**未绑定 trusted_core_sha/base_sha/head_sha/pr_number/repository_id**（卡 §5）。
- baseline_stage：从 verified core artifacts 建 scan-manifest；**未消费 Source Gate 验证结果**（卡 §7）。

## 3. 模块放置与依赖

新增（均 core/engine/，stdlib + 现有 core 依赖，无反向耦合）：
- `change_evidence.py` — Trusted Change Evidence Provider（WP-01）。依赖 runtime_paths、finding.identity；被 run.py 调用。
- `source_pipeline.py` — Source Manifest 统一接线 + Source Gate 影响最终 Gate（WP-02/04/05/06）。依赖 source_adapter、source_gate、change_evidence、baseline_stage、result；被 run.py 调用。
- `coverage.py` — Checker 扫描覆盖契约验证（WP-03）。依赖 source_adapter；被 source_pipeline 调用。

加性修改：
- `risk.py` resolve_change_evidence 增 `trusted_pr` 关键字参数（默认 None＝历史行为不变）。
- `source_adapter.py` 增全量 manifest 模式 + pre/post 快照 + mode/delete/symlink（保留旧函数签名向后兼容）。
- `source_gate.py` 路径包含修正（realpath + 词法双重）+ 11 项检查 + base_sha/trusted_core_sha/repository_id。
- `result.py` GovernanceResult 增 `source_gate`/`change_evidence` 证据字段（加性，to_dict 增键）。
- `run.py` 插入 source_pipeline 调用 + trusted change evidence；overall 受 source gate block 影响。
- 6 源码 checker（arch/mapper/asset/health/quality/security）artifact 增覆盖字段（加性 summary）。
- `baseline_stage.py` 消费 source-gate 验证后的 manifest（Source Gate 失败→不得可信 PASS）。

## 4. 关键设计决策（正反论证后最小可行）

1. **加性 + 单根回退**：所有新接线在 `AEGIS_SOURCE_ROOT` 未注入（本地单根）时退化为不改变历史 1680 行为；PR 身份检查仅在可信 PR context 存在时强制。正：保历史基线；反：可能漏单根攻击——缓解：单根仍跑 manifest 对应 + TOCTOU + 容器检查（这些对正常 fixture 通过）。
2. **Source Gate 真改最终 Gate**：source_pipeline 返回 `.block`，run.py `if source_stage.block and overall != BLOCKED: overall = BLOCKED`，与 bl_stage 同构。
3. **可信变更证据权威**：PR 模式下 base..head trusted diff 为权威，supplied/工作树为 floor union，空 diff 不能缩小范围；无 trusted context 时 HIGH/CRITICAL 不得 PASS。
4. **覆盖契约区分四量**：manifest file_count ≠ checker discovered ≠ checker processed ≠ applicable scope；零扫描/必需模块缺失→BLOCKED/UNKNOWN。
5. **TOCTOU 诚实**：pre/post 快照 + 目录二次校验 + mode/delete/symlink；不能证明一致→UNKNOWN/BLOCKED，不声称 stat 解决一切。
6. **全量 manifest**：默认全量普通文件 + 排除目录（.git/build/node_modules/.aegis/assessments|evidence|state），保留 suffix 子集函数供 checker 覆盖用。

## 5. 工作包依赖序与验证

WP-01 change_evidence → WP-02 source_pipeline 接线 → WP-03 coverage → WP-04 source_gate 闭环 → WP-05 TOCTOU/全量 manifest → WP-06 baseline 集成 → WP-07 workflow 收口 → WP-08 E2E 攻击（真实 git fixture + `aegis.py run --mode full --json`）→ WP-09 回归（1680 保留 + 新增入 canonical）→ WP-10 交付文档。

每 WP：实现→针对性 ad-hoc/单测→canonical 抽查→独立提交。WP-09 跑 canonical 全量 + 真实 CLI/Checker/Git/Source Gate/Artifact Gate/Baseline/Hook/攻击。

## 6. Git 安全边界

仅功能分支；不改 main、不移 Tag、不合并、不 Release、不动 budget-server/zichan-0324、不删历史记录、不碰 `.aegis/.aegis/`（他会话）。远程 GitHub Actions 首跑需管理员授权→标记部署前置，不伪造远程结果。

## 7. 停止条件（卡 §14，十项全满足）

Trusted Change Evidence 接入 / Source Manifest 接入 / Source Gate 真改 Gate / 覆盖可验证 / Artifact 绑真实 PR SHA / Baseline 只接受可信扫描 / 四类 PR 真实 E2E / 历史测试全保留 / 镜像一致 / 文档 Trace 与最终 SHA 一致。完成后停止，交 ChatGPT 验收。