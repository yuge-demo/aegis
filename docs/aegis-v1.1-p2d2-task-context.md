# AEGIS v1.1 — P2-D.2 Task Context

- Task ID：AEGIS-V11-P2-D.2
- 标题：Asset Discovery Boundary & Deletion Provenance
- Risk：**MEDIUM**（用户已批准实施）
- 分支：`feature/aegis-v1.1-project-aware-governance`
- Base Commit：`c849b61`（P2-D.1）
- 目标：修复 F-44 / F-45 / F-46
- 日期：2026-11-26
- Agent：Hermes（default profile）

---

## 1. 风险分级（`.aegis/policies/risk-tiering.yaml`）

| hard_trigger | 命中 | 依据 |
|---|---|---|
| 修改核心业务规则 / 公共 API | 否 | 仅 Asset Checker 内部发现/解析/溯源逻辑；CLI 契约与工件 schema 向后兼容（新增键，不改既有键语义） |
| 修改持久化数据 schema | 否 | 不动 `.aegis/schema/`、Loader/Validator/Models |
| 跨模块依赖图变更 | 否 | 不新增 import 边界；`gate-check.py` 冻结 |
| 删除/移动/重命名文件 | 否 | 仅修改 2 个既有文件 + 新增 2 份文档 |
| 错误处理 / 状态转移行为变更 | **是** | 删除恢复新增 `tables_status`（RECOVERED/NOT_APPLICABLE/UNKNOWN）与 `provenance`；资产发现新增 `out_of_scope` Finding |
| 不可逆 / 外部动作 | 否 | 全部本地、可逆；不 push / 不 merge / 不 tag / 不 amend |

→ 命中「错误处理/状态转移」触发 MEDIUM。可逆本地工作，自主执行；提交前显式暂存本任务文件。

## 2. 适用规则选择（registry.yaml 算法）

生命周期阶段：implementation + verification。仅加载适用 MUST 规则的 definition_ref：

| 规则 | 级别 | 适用 | 验证手段 |
|---|---|---|---|
| EQ-05 业务规则单一归属 | MUST | 是 | 路径匹配/边界判定收敛到 `_path_match`/`_within_root`，不在多层重复 |
| EQ-06 删除治理 | MUST | 是 | 无文件删除；F-46 处理的是被治理项目的 git 删除，非本仓库文件删除 |
| EQ-08 错误分级 | MUST | 是 | 恢复失败 → 明确 UNKNOWN + reason（Tier 2 安全 fallback，记入 Finding，不静默 tables=[]）；外部链接 → OUT_OF_SCOPE Finding（非假 PASS） |
| EQ-09 测试证据 | MUST | 是 | 75 项 asset + 378 canonical 全绿；真实子进程 §8 11/11 |
| EQ-11 安全 | MUST | 是 | subprocess argv 不拼 shell；不读取项目外 SQL 内容；不执行历史 SQL（只读文本解析） |
| EQ-15/16 债务登记 | SHOULD | 是 | UNKNOWN_OWNER→Gate PASS 登记 P2-F；Schema 缺口（asset_roots/dialect）登记未解决 |
| ARCH-002/003 依赖图 | MUST | N/A | 无跨模块依赖变更（理由：仅单文件内部逻辑） |
| EQ-07 复杂度阈值 | SHOULD | 监控 | asset-check.py 999 行（< 阈值关注线，单文件内聚）；无 >100 行函数新增 |

## 3. 模块放置与依赖分析（Gate 1）

- 放置：全部改动落在 `.aegis/scripts/asset-check.py`（Asset Checker 单一归属）与 `.aegis/tests/test_asset_check.py`。
- 依赖：不新增对外依赖；`gate-check.py` 通过子进程消费 Asset Checker 工件，契约只增不改 → Gate 无需修改。
- 删除检查（EQ-06）：本任务不删除/移动/重命名任何仓库文件。

## 4. 验证计划（证明完成的证据）

1. Gate 1 复现 F-44/45/46（修复前证据 log）。
2. Asset 全量（保留原 51 + 新增 24 = 75）全绿。
3. canonical 全量（378）全绿；Health 72 / Mapper 103 / Arch 48 / Config 80 各自全绿。
4. §8 真实 Asset Checker 子进程联动 11 项（含 stdout 前 5000 字符关键标记、工件↔Summary↔legacy 一致）。
5. Gate test / Gate CI / Diff Check：与 HEAD pristine worktree 对照，区分既有基线差异 vs 真实回归。
6. `git diff --check` 无空白/冲突标记。

## 5. 范围冻结（任务 §10）

不动：Schema / Loader·Validator·Models / Arch·Mapper·Health·Baseline Checker / Gate / Hook·CI / 37 条规则。
`UNKNOWN_OWNER → Gate PASS` 登记 P2-F，不在本任务扩大修改。

## 6. 完成记录

见 `docs/aegis-v1.1-p2d2-asset-discovery-report.md`。最终状态：实现 + 测试 + 回归 + 联动验证完成，独立提交，等待验收。禁止提前进入 P2-E。