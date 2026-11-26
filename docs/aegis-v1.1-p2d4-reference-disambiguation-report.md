# AEGIS v1.1 — P2-D.4 Reference Disambiguation 报告

- **Task ID**: AEGIS-V11-P2-D.4
- **Risk**: MEDIUM
- **Base Commit**: `520fbba`（P2-D.3）
- **Branch**: `feature/aegis-v1.1-project-aware-governance`
- **目标**: 修复 F-50 —— 多个历史候选路径被错误归属给同一个删除消费者。
- **修改范围**: 仅 `.aegis/scripts/asset-check.py`、`.aegis/tests/test_asset_check.py`、本任务 Context / Report。Schema / Loader / Validator / Models / Architecture / Mapper / Health / Baseline / Gate / Hook / CI / 37 条治理规则均未改动。

---

## 1. F-50 修复前证据（base `520fbba`，真实子进程 + 独立临时 Git 仓库）

按任务卡 §2 场景：`project/seed.sql` 与 `project/module/seed.sql` 同时存在，
`module/src/test/DemoTest.java` 内 `String path = "seed.sql";`，先提交两文件再同时 staged 删除。

```
=== F-50 PRE-FIX EVIDENCE (base 520fbba) ===
execution_status: COMPLETED_WITH_FINDINGS
deleted_path=module/seed.sql source=staged consumers=['module/src/test/DemoTest.java'] count=1
deleted_path=seed.sql       source=staged consumers=['module/src/test/DemoTest.java'] count=1
consumer attribution multiplicity: {'module/src/test/DemoTest.java': 2}
DOUBLE-ATTRIBUTED consumers: {'module/src/test/DemoTest.java': 2}
missing_fixtures DELETED entries: [('module/seed.sql', ['module/src/test/DemoTest.java']), ('seed.sql', ['module/src/test/DemoTest.java'])]
F-50 REPRODUCED: True (one consumer attributed to >1 deleted asset)
```

证据工件：`$TMPDIR/p2d4-prefix-evidence.log`。

**根因**：旧 `build_deletion_impacts` 以「删除路径」为外层循环，对每条 `missing_fixtures`
独立做候选匹配——只要引用的任一候选键等于当前删除路径就把消费者计入该 impact。
当 bare 引用 `seed.sql` 的规范化候选集合同时含 `seed.sql` 与 `module/seed.sql` 且两者均被删时，
同一消费者被计入两条 impact → 双重归属。

**修复后**（同场景，真实子进程）：

```
deleted_path=module/seed.sql consumers=[] count=0
deleted_path=seed.sql        consumers=[] count=0
multiplicity: {}                      ← 无任何消费者被重复归属
deletion_ambiguous: 1                 ← 升级为 AMBIGUOUS finding，保留双候选 + 消费者 + 行号
gate classify: REVIEW                 ← 非静默 PASS
```

---

## 2. Reference Provenance 设计

`build_references` 为每条资源引用保留以下字段（旧键 `reference/test/language/status/resolved/candidates`
全部保留以兼容既有消费者）：

| 字段 | 含义 |
|---|---|
| `original_reference` | 原始引用字符串（如 `../resources/sql/seed.sql`） |
| `test_file` | 消费者测试文件项目根相对路径 |
| `module_id` | 所属模块 |
| `source_language` | 源语言（java/…） |
| `reference_line` | 引用首次出现的 1-based 行号（`_ref_line` 纯文本扫描，不执行任何内容） |
| `candidate_paths` | 规范化项目根相对候选路径（literal=候选键，wildcard=匹配集） |
| `candidate_resolution_basis` | 候选产生依据（`_resolution_basis`：unique-existing-internal / multiple-existing-internal / external-real-path / lexical-internal-candidates / wildcard-full-path） |
| `resolution_status` | RESOLVED / AMBIGUOUS / MISSING / OUT_OF_BOUNDS / WILDCARD |

约束落实：`candidate_paths` 必为规范化项目根相对路径；**禁止只保留 basename**；
**禁止以路径 suffix 作为唯一匹配依据**（匹配仍走 `_path_match` 全路径相等，F-45/F-47/F-49 不退化）。
`extract_references` 签名未动，`reference_line` 由新增 `_ref_line` 辅助计算，97 个既有测试零回归。

---

## 3. 三种 Git 删除状态（统一历史存在性接口 `_historical_exists`）

| 删除状态 | 删除前快照 | 判定命令（subprocess argv） |
|---|---|---|
| **staged** | Index 无、HEAD 有 → 用 **HEAD tree** | `git ls-tree -z --name-only HEAD -- <path>` |
| **unstaged** | 工作区无、Index 有 → 用 **Git Index** | `git ls-files -z -- <path>` |
| **committed** | HEAD 无 → 定位删除提交，读其**父提交 tree** | `git ls-tree -z --name-only <commit>^ -- <path>` |

要求落实：
- 全部 `subprocess` argv，**禁止 Shell 字符串拼接路径**。
- `git_deletions` 三条命令改用 **`-z`**（NUL 分隔、不引号），修复既有 `core.quotePath`
  把中文/空格路径转成八进制引号串导致删除键与候选不匹配的缺陷 → **支持空格与非 ASCII 路径**。
- **不执行历史 SQL**，只读 tree 元数据 / 文件内容。
- 历史证据不可获取 → `exists=None`（**UNKNOWN**）。
- **合并提交**（`git rev-parse --verify -q <commit>^2` 成功）或**无法唯一识别删除提交**
  （`_find_delete_commit` 返回 None）→ 明确 UNKNOWN，**绝不猜测父提交**。

---

## 4. 多候选消歧规则（`disambiguate_deletion_refs`，引用中心）

对每条 MISSING 引用：取规范化候选 → 保留对应当前删除事件的候选 → 在**该事件自己的删除前快照**中
按完整项目相对路径精确检查存在性：

| 情况 | 条件 | 处理 |
|---|---|---|
| **A** | 恰好一个候选删除前存在 | `RESOLVED_UNIQUE` → 恢复唯一消费者，归属该删除资产 |
| **B** | ≥2 候选删除前均存在 | `AMBIGUOUS` → 输出全部候选路径，**不把消费者同时归属多个删除资产**，保留原始引用 + 行号 |
| **C** | 无候选存在 | `NO_RELATION` → 不建立删除消费者关系（仍为普通 missing） |
| **D** | 快照不可读 / 查询失败 | `UNKNOWN` → **不能当成无消费者**，保留消费者与位置，计入 finding |

`build_deletion_impacts` 改为消费 `disambig["attributed"]`（仅唯一归属），返回 `(impacts, broken)`
**二元组 arity 保持不变**（既有直接调用测试不受影响）。`scan_project` 据 `ref_results` 组装 missing：
唯一→broken(DELETED)，AMBIGUOUS/UNKNOWN→专属 finding，NO_DELETION/NO_RELATION→普通 missing。
新增工件字段 `deletion_disambiguation={ambiguous, unknown, ref_results}` 保留完整候选与逐候选历史证据。

F-44～F-49 全部保留：外部符号链接隔离、内部符号链接识别、完整项目相对路径匹配、合法内部相对引用、
不用 basename/suffix 猜测、历史 DDL 正确恢复、SQL 注释/字符串假 DDL 不识别、F-49 内部优先策略不退化
（400 既有测试全绿佐证）。

---

## 5. 测试矩阵

基线 `520fbba` Asset 测试 **97** 个，全部保留、未删除或弱化。新增 **25** 个（`TestP2D4Disambiguation`），
Asset 合计 **122**。所有 Git 场景用独立临时仓库，`addCleanup` 清理。

| # | 场景 | 测试 | 结果 |
|---|---|---|---|
| 1 | 只有一个历史候选存在 | test_01_unique_historical_candidate | PASS |
| 2 | 两个候选历史都存在 | test_02_two_candidates_both_exist_ambiguous | PASS |
| 3 | 两个候选均已删除 | test_03_two_candidates_both_deleted_no_double | PASS |
| 4 | staged 用 HEAD | test_04_staged_uses_head | PASS |
| 5 | unstaged 用 Index | test_05_unstaged_uses_index | PASS |
| 6 | committed 用删除提交父版本 | test_06_committed_uses_delete_parent | PASS |
| 7 | 历史快照无法读取 | test_07_history_unreadable_unknown | PASS |
| 8 | 删除资产非原始引用目标 | test_08_deleted_asset_not_ref_target | PASS |
| 9 | 同名不同目录 | test_09_same_name_different_dirs | PASS |
| 10 | 嵌套目录相对引用 | test_10_nested_dir_relative_ref | PASS |
| 11 | 测试目录相对引用 | test_11_test_dir_relative_ref | PASS |
| 12 | 项目根相对引用 | test_12_project_root_relative_ref | PASS |
| 13 | 同一消费者引用多个资产 | test_13_one_consumer_multiple_assets | PASS |
| 14 | 多消费者引用同一资产 | test_14_multiple_consumers_same_asset | PASS |
| 15 | 路径含空格和中文 | test_15_spaces_and_chinese_path | PASS |
| 16 | 删除提交是合并提交 | test_16_merge_delete_commit_unknown（真实子进程 evil-merge） | PASS |
| 17 | 历史候选多个但删除事件不同 | test_17_multiple_candidates_different_events | PASS |
| 18 | 合并提交守卫（单元） | test_18_merge_guard_unit | PASS |
| G1 | 唯一候选→Gate REVIEW | test_g1_gate_unique_review | PASS |
| G2 | 多候选→AMBIGUOUS 非 PASS | test_g2_gate_ambiguous_not_pass | PASS |
| G3 | 历史不可读→UNKNOWN 非 PASS | test_g3_gate_unknown_not_pass | PASS |
| G4 | Summary 与 Finding 数量一致 | test_g4_summary_finding_consistency | PASS |
| G5 | stdout 前 5000 字符保留标记 | test_g5_stdout_markers_within_5000 | PASS |
| G6 | JSON 工件保留完整候选 + 历史证据 | test_g6_artifact_full_candidates_and_evidence | PASS |
| G7 | Reference Provenance 字段齐全 | test_g7_reference_provenance_fields | PASS |

**Canonical suite**：`python3 -m unittest discover -s .aegis/tests -t .aegis` → **Ran 425 tests — OK**（exit 0）。
各模块：Architecture 48 / Health 72 / Mapper 103 / Config 80 / Asset 122 = 425。

**真实子进程 Ad-hoc**（`$TMPDIR/hermes-verify-p2d4-postfix.py`，证据 `$TMPDIR/p2d4-postfix-evidence.log`）：
**22/22 PASS**（F-50 无重复归属 / 唯一恢复 / 空格中文 / 多消费者 / 一消费者多资产 + Gate 联动）。
Ad-hoc 与 canonical 分别记录，不互相替代。

---

## 6. Gate 联动（不修改 gate-check.py）

冻结 `gate-check.py`（md5 `f5b3726f17878199ffa4eb9827b7354f`，git diff 为空）契约：
`classify_gate("asset")` 对 stdout 含 `MISSING`/`NEW missing` → REVIEW；artifact `execution_status=UNKNOWN` → UNKNOWN。

- AMBIGUOUS/UNKNOWN 删除引用作为含 `MISSING` 的 finding 计入 `missing_fixtures` 与 `has_findings`，
  `_marker_lines` 输出 `MISSING unique deletion resolution (AMBIGUOUS): …` /
  `MISSING deletion history (UNKNOWN): …` → 冻结 Gate 给 **REVIEW**，**非静默 PASS**。
- 既有 `NEW missing` / `NEW missing (deleted)` 兼容标记继续有效。
- Summary 与 Finding 数量一致（`missing_fixtures`/`deletion_impacts`/`deletion_ambiguous`/`deletion_unknown`
  各等于对应列表长度，test_g4 断言）。
- stdout 前 5000 字符保留关键标记（test_g5：40 条普通 missing + AMBIGUOUS 仍在窗口内）。
- JSON 工件 `deletion_disambiguation` 保留完整候选与逐候选历史证据（test_g6）。

**Gate test（10 故障注入）**：9/10 PASS。S6_complexity_growth=BLOCKED 为**冻结 Gate 既有基线差异**——
S6 仅调用 `classify_gate("health", "REVIEW-tier: …", "ci")`，完全不经过 asset-check；gate-check.py 字节未改，
故 S6 在基线 `520fbba` 必然同结果，与 F-50 无关。

**Gate CI（全 7 checker）**：OVERALL BLOCKED。在治理框架仓库自身上跑业务 checker，
build/arch/mapper/asset 因无业务项目配置而 FAIL、health BLOCKED，属框架仓库基线行为。
**asset 输出经隔离 worktree 对照基线 `520fbba` 逐字相同**（仅 project_root 路径差异），
均 BLOCKED / CONFIG_NOT_FOUND / rc=2 → 证实非 P2-D.4 回归。

**Git Diff Check**：`git diff --check` exit 0（无空白错误）。

---

## 7. Git Commit

- 提交信息：`fix(aegis): disambiguate deleted asset references`
- 分支：`feature/aegis-v1.1-project-aware-governance`，基础 `520fbba`。
- 仅显式暂存本任务 4 文件：`.aegis/scripts/asset-check.py`、`.aegis/tests/test_asset_check.py`、
  `docs/aegis-v1.1-p2d4-task-context.md`、`docs/aegis-v1.1-p2d4-reference-disambiguation-report.md`。
- 未 amend `520fbba`；未改 main（`668b296`）；未合并；未推送；未创建 Tag（`aegis-v1.0.0`=`220e326`）。
- 提交 hash 见交付回执（commit 内容含本报告，hash 于提交后确定）。
- 修改后 `asset-check.py` md5 `f16373943120f019a1742e6181746bdc`（1251 行）；
  `test_asset_check.py` 1777 行 / 122 测试方法。

---

## 8. 未解决问题（记录至 P2-F，不擅自修改 Gate）

1. **冻结 Gate 的 AMBIGUOUS/UNKNOWN 语义粒度**：当前借道 `MISSING` 兼容标记触发 REVIEW，
   能保证非静默 PASS，但 Gate 无法区分「普通 missing」与「删除消歧 AMBIGUOUS/UNKNOWN」的独立门禁 tier。
   若需独立语义（如 AMBIGUOUS 专属 REVIEW 原因码），需 P2-F 扩展 Gate，本任务不擅改。
2. **S6_complexity_growth 基线差异**：冻结 `classify_gate("health", "REVIEW-tier:…", "ci")` 返回 BLOCKED
   而非预期 REVIEW，属 health 分支既有行为，与 asset 无关，留待 P2-F 统一核对。
3. **框架仓库 Gate CI 基线 BLOCKED**：治理框架仓库无业务项目配置，业务 checker 自然 FAIL/BLOCKED，
   非缺陷；如需框架自检绿灯，需 P2-F 提供框架专用 fixture 配置。

以上均不阻塞 F-50 修复验收。完成后停止，等待独立验收，**不提前进入 P2-E**。
