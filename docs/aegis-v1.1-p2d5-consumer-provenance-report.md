# AEGIS v1.1 — P2-D.5 Consumer Historical Provenance 报告

- task_id: AEGIS-V11-P2-D.5
- agent: Hermes (default profile)
- base_commit: `1ec3ba1f1a3b29f65439ea7ecd1567bd0435dace`（P2-D.4）
- branch: `feature/aegis-v1.1-project-aware-governance`
- risk_tier: MEDIUM
- 缺陷编号: **F-51**
- 状态: 实现 + 验证完成，**等待独立验收**（禁止进入 P2-E）

---

## 1. F-51 修复前证据

**根因**：P2-D.4 的 `disambiguate_deletion_refs` 只用 `_historical_exists` 验证
「**资产**在删除前是否存在」，未验证「**消费者测试文件**在删除前是否存在、且当时
是否已包含同一资源引用」。因此删除之后新建的测试、或删除之后才新增的引用，只要
引用了被删资产，就被错误归属为历史 DELETED 消费者。

**Gate-1 复现**（base `1ec3ba1`，独立临时 Git 仓库，真实 checker 子进程）：

1. 提交 `seed.sql`；2. `git rm` 删除；3. 提交删除；4. **删除之后**创建
`module/src/test/DemoTest.java`；5. 该测试引用 `seed.sql`；6. 运行真实 Asset Checker。

```
=== F-51 PRE-FIX EVIDENCE (base 1ec3ba1) ===
delete_commit=e3d6d7d6bd82c9e3f5e2e0d8ab9efe1264897ee5
test in pre-deletion snapshot (HEAD^)? rc=128 (non-zero => test created AFTER deletion)
execution_status=COMPLETED_WITH_FINDINGS rc=0
deleted_path=seed.sql source=committed consumers=['module/src/test/DemoTest.java'] count=1
consumer attribution multiplicity: {'module/src/test/DemoTest.java': 1}
F-51 REPRODUCED (post-deletion test wrongly attributed as DELETED consumer): True
summary.deletion_ambiguous=0 deletion_unknown=0
```

`git show <delete_commit>^:module/src/test/DemoTest.java` rc=**128** 证明该测试在
删除前快照中**不存在**，却被归属为 DELETED 消费者（count=1）。
证据日志：`$TMPDIR/p2d5-prefix-evidence.log`。

---

## 2. 历史测试内容验证（修复设计）

对每条 MISSING 删除引用的每个候选 `c`，在**同一删除事件快照**中同时验证三重条件：

1. **资产**删除前存在（沿用 `_historical_exists`，F-50）；
2. **测试文件**删除前存在（新增 `_snapshot_exists(root, basis, test_relpath)`）；
3. **测试文件历史内容**已包含同一 `original_reference`
   （新增 `_snapshot_content` 读历史 blob → `extract_references` 提取引用集合）。

绝不只依赖当前工作区测试内容。新增 `_historical_consumer(project_root, test_relpath,
reference, basis)` 返回三值语义：

| 条件 | status | 字段 |
|---|---|---|
| 测试+引用删除前均在 | `VALID` | `test_existed=True, ref_present=True` |
| 测试删除后才创建 | `NO_RELATION` | `test_existed=False` |
| 测试在但引用删除后才增加 | `NO_RELATION` | `test_existed=True, ref_present=False` |
| 历史测试文件不可读 | `UNKNOWN` | `reason=historical test file unreadable / content unreadable` |
| 历史引用提取不可靠 | `UNKNOWN` | `reason=historical reference extraction unreliable` |

消歧循环改为：仅 `VALID` 候选进入 `qualified`；任一 `UNKNOWN` 优先整体 UNKNOWN；
`qualified>=2`→AMBIGUOUS（F）；`qualified==1`→RESOLVED_UNIQUE 并归属；否则 NO_RELATION。
`NO_RELATION` 由 `scan_project` 既有逻辑自动落入 `plain_missing`→「NEW missing」标记
（资产确实缺失，Gate REVIEW），消费者不进 `attributed`。**修复完全集中在消歧层**，
未改 `build_deletion_impacts` / `scan_project` / `_marker_lines` / Gate。

证据落工件：`ref_results` 每候选新增 `consumer_evidence`，`_disambig_entry` 同步携带，
随 `deletion_disambiguation` 写入 `phase3-asset-gate.json`（`historical_evidence` 保留）。

---

## 3. 三种 Git 快照

测试文件历史内容与资产存在性**共用同一 basis**（避免从测试路径重新推导删除提交而错位）：

| 删除态 | basis | 资产/测试存在性 | 测试历史内容 |
|---|---|---|---|
| Staged | `HEAD` | `git ls-tree -z --name-only HEAD -- <path>` | `git show HEAD:<path>` |
| Unstaged | `index` | `git ls-files -z -- <path>` | `git show :<path>` |
| Committed | `<delete_commit>^` | `git ls-tree -z --name-only <c>^ -- <path>` | `git show <c>^:<path>` |

- 全部 `subprocess` argv，`-z` 破 quotePath，支持空格/非 ASCII 路径；**不执行历史代码**，
  只读 tree 元数据与 blob 文本。
- 合并删除提交（`rev-parse --verify -q <c>^2` rc0）或无法唯一识别删除提交→`UNKNOWN`，
  不猜父提交（沿用 F-46 守卫）。
- 抽出 `_snapshot_exists` / `_snapshot_content` 两个 basis 级助手，资产侧与消费者侧
  复用同一套快照解析（EQ-05 单一归属）；`_historical_exists` 重构为调用助手，
  basis 取值与 reason 文本契约不变。

---

## 4. 测试矩阵

原有 **122** 项 Asset 测试全部保留（零删除/弱化），新增 `TestP2D5ConsumerProvenance`
**16** 项 → Asset 共 **138** 项。全部 Git 场景使用独立临时仓库，`addCleanup` 清理。

| # | 测试 | 覆盖任务卡 §5 项 | 判定 |
|---|---|---|---|
| 01 | post_deletion_test_not_attributed | 删除后创建测试文件 | B → NO_RELATION，consumers=[] |
| 02 | post_deletion_reference_not_attributed | 删除后新增引用 | C → NO_RELATION，ref_present=False |
| 03 | pre_existing_test_and_ref_valid | 删除前已有测试和引用 | A → VALID 唯一恢复 |
| 04 | staged_historical_test_content | Staged 历史测试内容 | HEAD 有引用→VALID；工作区后加→NO_RELATION |
| 05 | unstaged_index_test_content | Unstaged Index 测试内容 | index 有引用→VALID（basis=index）；后加→NO_RELATION |
| 06 | committed_parent_test_content | Committed 父版本测试内容 | basis=`<c>^`，VALID |
| 07 | historical_test_unreadable_unknown | 历史测试文件不可读取 | D → UNKNOWN（monkeypatch git show 失败） |
| 08 | multi_candidate_historical_ref_ambiguous | 多候选历史引用 | F → AMBIGUOUS，双候选 consumer_evidence=VALID |
| 09 | test_modified_and_deleted_same_commit | 测试修改与资产删除同一次提交 | 父版本无此引用→NO_RELATION，basis endswith `^` |
| 10 | extraction_unreliable_unknown | （E 补充）历史引用提取不可靠 | E → UNKNOWN（monkeypatch extract_references 抛异常） |
| g1 | historical_consumer_recovered_review | §6 历史消费者正确恢复 | Gate REVIEW + 「NEW missing (deleted)」 |
| g2 | post_deletion_test_not_attributed | §6 删除后新建测试不归属 | consumers=[]，REVIEW，无「(deleted)」标记 |
| g3 | post_deletion_reference_not_attributed | §6 删除后新增引用不归属 | consumers=[]，REVIEW |
| g4 | unknown_not_pass | §6 UNKNOWN 不静默 PASS | 真实损坏 HEAD 测试 blob→REVIEW + UNKNOWN |
| g5 | ambiguous_not_pass | §6 AMBIGUOUS 不静默 PASS | REVIEW + AMBIGUOUS + MISSING |
| g6 | summary_finding_consistency_and_evidence | §6 Summary 与 Findings 一致 | 四计数相等 + consumer_evidence 落工件 |

---

## 5. Gate 联动（不修改 gate-check.py）

`gate-check.py` 冻结只读，MD5 `f5b3726f17878199ffa4eb9827b7354f`（修复前后一致）。
门禁语义靠含 `MISSING`/`UNKNOWN`/`AMBIGUOUS` 的 stdout 标记表达，由冻结
`classify_gate("asset", …, "ci")` 判 REVIEW，绝不静默 PASS。

**canonical（裸命令，exit 0）**：

```
$ python3 -m unittest discover -s .aegis/tests -t .aegis
Ran 441 tests in 38.739s
OK
```

441 = 425 基线（Health 72 / Mapper 103 / Arch 48 / Config 80 / Asset 122）+ 16 新。

**ad-hoc 真实子进程（独立于 canonical，脚本已自删，留 log）**：

```
[PASS] S1_historical_consumer_recovered consumers=['module/src/test/DemoTest.java'] gate=REVIEW
[PASS] S2_post_deletion_test_not_attributed consumers=[] gate=REVIEW
[PASS] S3_post_deletion_reference_not_attributed consumers=[] gate=REVIEW
[PASS] S4_unknown_not_silent_pass gate=REVIEW unknown=1
[PASS] S5_ambiguous_not_silent_pass gate=REVIEW ambiguous=1
[PASS] S6_summary_findings_consistent missing=1/1 impacts=1/1
ADHOC_VERIFY: 6/6 PASS
```

证据日志：`$TMPDIR/p2d5-postfix-evidence.log`。

**冻结 Gate 自检**：`python3 .aegis/scripts/gate-check.py test` → **9/10 PASS**；
唯一失败 `S6_complexity_growth`（health 复杂度，与 asset 无关）为基线既有差异
（P2-D.4 已用 `520fbba` worktree 原位对照证实）；asset 相关 `S3_delete_referenced`、
`S7_historical_suppressed` 均 PASS，无回归。

---

## 6. Git Commit

- 独立提交：`fix(aegis): validate historical asset consumers`
- 只显式暂存本任务 4 文件：`.aegis/scripts/asset-check.py`、
  `.aegis/tests/test_asset_check.py`、`docs/aegis-v1.1-p2d5-task-context.md`、
  `docs/aegis-v1.1-p2d5-consumer-provenance-report.md`
- 改动面：asset-check.py + test_asset_check.py（+447 / −51）
- **不** amend `1ec3ba1`；**不**修改 main（`668b296f…`）；**不**推送；**不**合并；
  **不**创建 Tag（`aegis-v1.0.0`=`220e3264…` 未动）。
- 未触碰：Schema / Loader / Validator / Models / 其他五个 Checker / Baseline /
  Gate / Hook / CI / 37 条规则（§7）。

---

## 7. 未解决问题

1. **Gate 精细语义**：冻结 Gate 只能以含 `MISSING` 的标记统一表达 REVIEW，无法区分
   AMBIGUOUS / UNKNOWN / NO_RELATION 的精细门禁语义。沿用 P2-D.4 记录，留待 **P2-F**
   处理，本任务不擅自修改 Gate。
2. **既有基线差异（非本轮引入）**：Gate `S6_complexity_growth` 9/10、CI OVERALL
   BLOCKED（治理框架仓库自身无业务 `.aegis/aegis-project.yaml`）。P2-D.4 已用
   `520fbba` worktree 原位对照（rc=2，输出仅 `project_root` 两行差异）证实为基线既有。
3. **Pyright 静态噪声**：`scan()` Optional 下标、模块属性 monkeypatch
   （`ac.extract_references` / `ac.subprocess.run`）报 reportOptionalSubscript /
   reportAttributeAccessIssue，与 P2-D.4 同类，非运行期错误，canonical 全绿。
4. **历史引用提取可靠性**：`_historical_consumer` 以 `extract_references` 对历史 blob
   文本提取引用；若历史测试使用动态拼接/非常规字面量，提取可能漏判→按 E 走 UNKNOWN
   兜底（已测）。更完备的历史引用解析留待后续阶段。

---

## 8. 结论

F-51 已修复：删除之后新建的测试、删除之后才新增的引用，不再被错误归属为历史 DELETED
消费者；历史消费者恢复、三种 Git 快照、A–F 判定、UNKNOWN/AMBIGUOUS 不静默 PASS、
Summary==Findings 均经真实子进程验证。122 项基线零回归，canonical 441/441 OK，
ad-hoc 6/6 PASS，Gate 冻结未动。**完成后停止，等待独立验收，禁止进入 P2-E。**