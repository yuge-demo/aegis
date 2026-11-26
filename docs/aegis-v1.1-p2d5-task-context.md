# Task Context — AEGIS-V11-P2-D.5 (Consumer Historical Provenance)

- task_id: AEGIS-V11-P2-D.5
- agent: Hermes (default profile)
- base_commit: 1ec3ba1f1a3b29f65439ea7ecd1567bd0435dace
- branch: feature/aegis-v1.1-project-aware-governance
- risk_tier: MEDIUM
- lifecycle_stage: implementation (checker hardening)

## 1. 目标与缺陷

F-51：P2-D.4 的消歧只验证「资产在删除前是否存在」，未验证「消费者测试文件在删除前
是否存在、且当时是否已包含同一资源引用」。因此**删除之后新建的测试**或**删除之后才
新增的引用**，只要引用了被删资产，就会被错误归属为历史 DELETED 消费者。

Gate-1 复现（base 1ec3ba1，独立临时仓库，真实子进程）：
提交 seed.sql → git rm + commit 删除 → 删除后创建 DemoTest.java 引用 seed.sql →
`deletion_impacts[seed.sql].consumers=['module/src/test/DemoTest.java']`（count=1），
而该测试在删除前快照 HEAD^ 中 `git show` rc=128（不存在）。
证据：`$TMPDIR/p2d5-prefix-evidence.log`。

## 2. 适用规则（registry 过滤后）

| 规则 | 级别 | 适用理由 | 验证 |
|---|---|---|---|
| EQ-05 业务规则单一归属 | MUST | 历史消费者判定只在消歧层实现，不复制到 impacts/scan | 代码审阅 |
| EQ-08 错误路径分级 | MUST | 历史不可读→UNKNOWN(Tier2 安全降级)，绝不假装无消费者 | 单测 D/E + Gate |
| EQ-09 测试证据 | MUST | 122 项基线全保留 + 新增矩阵；canonical green 与 ad-hoc 区分 | unittest 425+ |
| EQ-11 安全 | MUST | subprocess argv，不执行历史代码，只读 tree/blob 元数据与内容 | 代码审阅 |
| EQ-06 删除治理 | MUST | 不删除任何文件；仅增补函数与测试 | git diff |
| ARCH-002/003 依赖图 | MUST | 不新增跨模块依赖；改动限于 asset-check 内部 | git diff |

N/A：Schema/Loader/Validator/Models、其他五个 Checker、Baseline、Gate、Hook/CI、
37 条治理规则——本任务不触碰（§7）。gate-check.py 冻结只读。

## 3. 设计决策

1. **引用为中心 + 历史消费者三重验证**：对每条 MISSING 删除引用的每个候选 c，
   先验资产历史存在（沿用 `_historical_exists`），再在同一删除事件快照中验：
   (a) 测试文件存在；(b) 测试文件历史内容包含同一 original_reference。
2. **快照复用资产删除事件的 basis**：staged→HEAD、unstaged→index、
   committed→删除提交父版本 `<c>^`。测试文件历史内容从**同一 basis** 读取，
   绝不从测试路径重新推导删除提交（避免错位）。合并/不可唯一识别→UNKNOWN。
3. **判定规则 A–F**：
   - A 资产+测试+引用删除前均在 → 参与唯一恢复 / AMBIGUOUS。
   - B 测试删除后才创建（快照中不存在）→ NO_RELATION。
   - C 测试删除前存在但引用删除后才增加（历史内容无此引用）→ NO_RELATION。
   - D 历史测试文件不可读 → UNKNOWN。
   - E 历史引用提取不可靠 → UNKNOWN。
   - F 多候选均符合历史测试引用 → 保留 AMBIGUOUS。
4. **NO_RELATION 自动降级为 plain missing**：scan_project 已将 NO_RELATION 计入
   plain_missing → 「NEW missing」标记（资产确实缺失，Gate REVIEW），消费者不进
   attributed。无需改 scan_project / _marker_lines / build_deletion_impacts。
5. **保持既有契约**：`build_deletion_impacts` 仍返回 2 元组；`_historical_exists`
   的 basis 取值（HEAD/index/`<c>^`）与返回结构不变；`extract_references` 签名不动。
6. **证据落工件**：ref_results 每候选增 `consumer_evidence`，随
   `deletion_disambiguation` 写入 phase3-asset-gate.json。

## 4. 修改范围

仅：`.aegis/scripts/asset-check.py`、`.aegis/tests/test_asset_check.py`、
本 Context、`docs/aegis-v1.1-p2d5-consumer-provenance-report.md`。

## 5. 验证计划（Gate 3 证据）

- canonical：`python3 -m unittest discover -s .aegis/tests -t .aegis`（裸命令，exit 0）。
- 基线 122 项 Asset 全保留；新增 F-51 矩阵（§5 九项 + Gate 联动）。
- 真实子进程 ad-hoc：历史消费者恢复 / 删除后新建测试不归属 / 删除后新增引用不归属 /
  UNKNOWN·AMBIGUOUS 不静默 PASS / Summary==Findings。
- gate-check.py 相对基线 diff 0 行；git diff --check exit 0。
- 独立临时 Git 仓库，测试结束清理。

## 6. Git 约束

独立提交 `fix(aegis): validate historical asset consumers`；只显式暂存本任务文件；
不 amend 1ec3ba1；不修改 main；不推送；不合并；不创建 Tag。完成后停止等待独立验收，
禁止进入 P2-E。

## 7. 执行证据（Gate 3，已实测）

| 检查 | 命令 | 结果 |
|---|---|---|
| canonical 全量（裸命令） | `python3 -m unittest discover -s .aegis/tests -t .aegis` | exit 0，**Ran 441 tests — OK**（425 基线 + 16 新） |
| Asset 测试数 | `grep -c 'def test_' test_asset_check.py` | **138**（122 基线全保留 + 16 新） |
| 新类单跑 | `discover … -k TestP2D5ConsumerProvenance -v` | 16/16 OK |
| ad-hoc 真实子进程 | `hermes-verify-p2d5-postfix.py`（已自删，留 log） | **ADHOC_VERIFY: 6/6 PASS** |
| 冻结 Gate 自检 | `python3 .aegis/scripts/gate-check.py test` | 9/10（S6 既有基线差异，asset 相关 S3/S7 PASS） |
| Gate 冻结 | `md5 -q gate-check.py` | `f5b3726f17878199ffa4eb9827b7354f`（未变） |
| 改动面 | `git diff --stat` | 仅 asset-check.py + test_asset_check.py（+447/−51） |

证据日志：`$TMPDIR/p2d5-prefix-evidence.log`（F-51 复现）、
`$TMPDIR/p2d5-postfix-evidence.log`（修复后 6/6）。
既有非本轮差异：Gate S6_complexity_growth（health 复杂度）与 CI OVERALL BLOCKED
（治理框架仓库自身无业务 aegis-project.yaml）——P2-D.4 已用 `520fbba` worktree
原位对照证实为基线既有，非本轮回归。

## 8. Development Trace

- task_id: AEGIS-V11-P2-D.5 ｜ agent: Hermes ｜ risk_tier: MEDIUM
- applied_rules: EQ-05/06/08/09/11、ARCH-002/003
- design_decisions: 见 §3（消歧层单点修复 + 快照 basis 复用 + A–F 三值判定）
- changed_files: `.aegis/scripts/asset-check.py`、`.aegis/tests/test_asset_check.py`、
  `docs/aegis-v1.1-p2d5-task-context.md`、`docs/aegis-v1.1-p2d5-consumer-provenance-report.md`
- verification_evidence: canonical 441/441 OK；ad-hoc 6/6 PASS；gate test 9/10（S6 基线既有）
- exceptions: 无新增技术债；Gate 无法表达 AMBIGUOUS/UNKNOWN 精细语义沿用 P2-F 记录
- final_status: 实现+验证完成，待独立验收（禁止进入 P2-E）
