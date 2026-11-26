# AEGIS v1.1 — P2-D.4 Task Context

- **Task ID**: AEGIS-V11-P2-D.4
- **Agent**: Hermes (default profile)
- **Base Commit**: `520fbba`（P2-D.3，已核验为当前 HEAD）
- **Branch**: `feature/aegis-v1.1-project-aware-governance`
- **Risk Tier**: MEDIUM（任务卡指定；单模块 asset-check + tests + docs，可逆，无 schema/gate/其他 checker 改动）
- **main**: `668b296`（不动） / **Tag aegis-v1.0.0**: `220e326`（不动）
- **asset-check.py MD5（基线）**: `b5832084f7f917371b6d9a0acd9f3605`

## 1. 适用规则（registry 过滤后）

| 规则 | 级别 | 适用理由 | 验证 |
|---|---|---|---|
| EQ-05 单一业务规则归属 | MUST | 消歧算法只落在 asset-check，不复制到其他 checker | diff 范围审查 |
| EQ-06 删除治理 | MUST | 不删除任何文件；仅改函数体 | git diff 无 D 状态 |
| EQ-07 复杂度 | SHOULD | build_deletion_impacts 重构后保持函数内聚 | 行数/分支审查 |
| EQ-08 错误分级 | MUST | 历史查询失败 → UNKNOWN（Tier-2 安全降级，显式 reason，不静默） | ad-hoc + 单测 |
| EQ-09 测试证据 | MUST | 保留 97 asset / 400 全量；新增 17 场景 | unittest discover exit 0 |
| EQ-11 安全 | MUST | subprocess argv，无 shell 拼接；不执行历史 SQL；只读 tree/内容 | 代码审查 + 空格/中文路径测试 |
| EQ-15/16 债务登记 | SHOULD | Gate 语义缺口（若有）记 P2-F | 报告未解决问题节 |
| ARCH-002/003 依赖图 | MUST | 不新增跨模块依赖；gate-check 冻结只读 | import 审查 |

N/A：EQ-10（无持久化 schema 变更，artifact 新增字段为向后兼容扩展）、UER-*（无 UI）。

## 2. 问题陈述（F-50）

`build_deletion_impacts` 以「删除路径」为中心遍历，对每条 MISSING 引用用 `_path_match`
独立匹配每个删除路径。bare 引用 `seed.sql`（module 测试）的规范化候选集合同时含
`seed.sql`（project-root 基准）与 `module/seed.sql`（module-root 基准）。当两个候选
**同时被删除**时，同一消费者 `DemoTest.java` 被归属到**两个**删除资产（双重归属）。

根因：缺少「引用为中心」的历史快照消歧—— lexical 候选未用删除前历史存在性过滤，
且一个引用可匹配多个删除事件而无 AMBIGUOUS 收敛。

## 3. 设计决策

### 3.1 Reference Provenance（每条资源引用记录）
`references[]` 增补：`original_reference`、`test_file`、`module_id`、`source_language`、
`reference_line`（新增 `_ref_line` 辅助，不改 `extract_references` 签名）、
`candidate_paths`（规范化项目根相对路径）、`candidate_resolution_basis`、`resolution_status`。
禁止只留 basename；禁止 suffix 唯一匹配（沿用 F-45 `_path_match` 全路径相等）。

### 3.2 统一历史存在性接口 `_historical_exists(root, relpath, source)`
返回 `{exists: True/False/None, basis, reason}`（None=UNKNOWN）：
- **staged**：`git cat-file -e HEAD:<path>`（HEAD tree）。
- **unstaged**：`git cat-file -e :<path>`（Index）。
- **committed**：`_find_delete_commit` 定位删除提交；若为合并提交（`<c>^2` 可解析）
  或无法唯一定位 → UNKNOWN（不猜父提交）；否则 `git cat-file -e <c>^:<path>`（父 tree）。
- 全程 subprocess argv；空格/非 ASCII 路径作为单一 argv 传递；不执行 SQL；
  git 不可用/查询失败 → UNKNOWN + reason。

### 3.3 消费者消歧（引用为中心）
对每条 MISSING 引用：取规范化候选 ∩ 删除路径集（精确全路径）；对每个被删候选按其
删除事件快照查历史存在性：
- **A** 恰好一个候选删除前存在且对应当前删除资产 → 唯一消费者归属该删除。
- **B** ≥2 候选删除前均存在 → AMBIGUOUS：输出全部候选，保留原始引用+位置，
  **不**把消费者同时归属多个删除资产。
- **C** 无候选存在 → 不建立删除消费者关系（普通 missing）。
- **D** 快照不可得/查询失败 → UNKNOWN（不当作无消费者）。
reverse_index 的精确 RESOLVED 消费者恢复保留（全路径相等，无 F-50 风险）。

### 3.4 Gate 联动（不改 gate-check.py）
AMBIGUOUS/UNKNOWN 消歧结果作为含 `MISSING` 的 marker + 计入 `has_findings` →
`execution_status=FINDINGS` → 冻结 Gate `classify_gate("asset")` → REVIEW（非 PASS）。
现有 DELETED 兼容标记保留；summary 计数与 finding 一致；stdout 前 5000 字符含关键标记；
JSON 工件保留完整候选 + 历史证据。Gate 语义缺口（若有）记 P2-F。

## 4. 修改范围
仅 `asset-check.py`、`test_asset_check.py`、必要 fixtures、本 Context/Report。
不动 Schema/Loader/Validator/Models/Architecture/Mapper/Health/Baseline/Gate/Hook/CI/37 规则。

## 5. 验证计划
- 基线 97 asset / 400 全量保留并通过。
- 新增 17 场景（任务卡 §7）独立临时 Git 仓库，真实子进程。
- 冻结 Gate ad-hoc：唯一→唯一消费者；多候选→AMBIGUOUS；历史不可读→UNKNOWN；
  不重复归属；UNKNOWN/AMBIGUOUS 非静默 PASS；summary==finding；stdout 标记。
- 全跨模块回归（Health/Mapper/Architecture/Config/Gate test/Gate CI/Diff）。
- 独立 Commit `fix(aegis): disambiguate deleted asset references`，不 amend/不 push/不动 main/不建 Tag。

## 6. 停止条件
报告生成后停止，等待独立验收；禁止进入 P2-E。
