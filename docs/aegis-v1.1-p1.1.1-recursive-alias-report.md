# AEGIS v1.1 — P1.1.1 Recursive YAML Alias Protection 实施报告

- **Task ID**: AEGIS-V11-P1.1.1
- **Base Commit**: `025a30df187c1961f21c64c1b76b7d37149f2b15`（P1.1，保留不动，不 amend）
- **Branch**: `feature/aegis-v1.1-project-aware-governance`
- **Risk**: LOW（单模块 `.aegis/core`，无 Schema/接口变更，可逆）
- **日期**: 2026-11-24

## 1. 问题复现（Gate 1 实证）

独立审查报告的两个问题在 Base Commit 上逐一复现，均为 `RecursionError` 直接逃出 `load_config()`：

| 输入 | 泄漏点（traceback 最深帧） |
|---|---|
| 循环 Merge Alias：`governance: &g` + `<<: *g` | `loader.py:98 _reject_duplicate_keys`（沿 merge 源无限递归） |
| Mapping 自引用：`self_ref: &p` + `inner: *p` | `validator.py:199/206 scan_secrets`（循环 dict 无限递归） |
| Sequence 自引用：`modules: &m` + `- *m` | `validator.py:199/209 scan_secrets` |
| 嵌套循环别名：`cycle: &c` + `inner.back: *c` | `validator.py:199/206 scan_secrets` |

**根因**：
1. `_reject_duplicate_keys` 递归遍历 merge 源时没有任何祖先跟踪，自引用 merge 源导致无限递归；
2. PyYAML 允许构造循环 Python 对象（两阶段构造），循环结构穿过重复键预检与 `yaml.safe_load` 后进入 `validator.scan_secrets` 的递归遍历，再次无限递归。
两处都没有把 `RecursionError` 转换为结构化 issue 的机制（也不应该有——正确做法是让循环结构根本到不了递归遍历）。

## 2. 修复方案：构造前节点图循环检测

新增 `_check_recursive_aliases(text)`（`loader.py`），在 `load_config()` 的预检 try 块中**先于** `_check_duplicate_keys` 执行：

1. `yaml.compose(text, Loader=_AegisSafeLoader)` 只**组合节点图**，不构造任何 Python 对象——循环结构在这一步还只是节点引用，不存在循环 dict/list。
2. 别名在 compose 阶段解析为**与锚点完全相同的节点对象**。以 `id(node)` 维护**当前祖先路径集合**遍历节点图：容器节点（Mapping/Sequence）若重新出现在自己的祖先路径上即为循环，抛 `_RecursiveAliasError`（携带 1-based 行号）。
3. **identity 区分循环与共享**：子树遍历完成后把节点 id 移出路径集合，因此同一节点在兄弟分支合法重复出现（diamond 共享、共享 merge 源）不会误判；只有「自己是自己的祖先」才拒绝。
4. 循环文档在进入重复键预检、`yaml.safe_load`、validator 之前即被拒绝——`scan_secrets` 等业务规则**零改动**（边界要求）。
5. 捕获 `_RecursiveAliasError` → `ConfigIssue(STRUCTURE, RECURSIVE_YAML_ALIAS, "$", message)`，fail-closed（`config=None`），`load_config()` 返回接口不变。

**安全与纪律**：
- 正式解析仍为字面 `yaml.safe_load`（源码断言测试通过）；compose 仅组合，不添加/放宽任何构造器，`!!python/...` 拒绝行为不变（实测仍拒绝且不执行）。
- **不使用宽泛异常吞噬**：没有 catch `RecursionError`/`Exception`，是真正的循环检测；`_RecursiveAliasError` 是 `yaml.YAMLError` 子类，except 顺序置于通用 `yaml.YAMLError` 之前。
- merge key（`<<`）在节点图中就是普通键值对，其值节点若是祖先 Mapping/Sequence 同样被检出——循环 merge 源、循环 merge 序列（`<<: [*g]`）统一覆盖。

## 3. 语义声明

| 场景 | 行为 |
|---|---|
| self merge cycle / mapping 自引用 / sequence 自引用 / 嵌套循环 / 循环 merge 序列 / 双节点环 | 拒绝：单一 issue `RECURSIVE_YAML_ALIAS`（STRUCTURE），消息含行号，`config=None` |
| 共享非循环别名（同一锚点被多个兄弟分支引用） | 保持合法 |
| 共享 merge 源（同一锚定 mapping 被多处 merge） | 保持合法 |
| merge 标准语义（显式键覆盖合并默认值；多源先到优先） | 不变 |
| `load_config_or_raise` 遇循环输入 | 抛 `ConfigValidationError`（不是 RecursionError） |

## 4. 变更清单（对 Base `025a30d` 的 diff：3 文件，+207 / −3）

| 文件 | 变更 | 现行数 |
|---|---|---|
| `.aegis/core/errors.py` | +1：`Code.RECURSIVE_YAML_ALIAS` | 108 |
| `.aegis/core/loader.py` | +71/−3：模块 docstring P1.1.1 段、`_RecursiveAliasError`、`_check_recursive_aliases`、预检接线与 except 分支、typing `Set`；−3 为被替换的旧注释行 | 402 |
| `.aegis/tests/test_project_config.py` | +138：新增 `TestRecursiveAliasProtection`（10 测试）；**删除行 0** | 1142 |

EQ-07：loader.py 402 行（<800 阈值）；新增函数均 <100 行。未触碰：Schema、validator 业务规则、六个 Checker、gate-check/baseline-check、Hook、CI、治理规则、v1.0.0（main/tag 始终 `668b296f…`）。

## 5. 验证证据（Gate 3）

1. **全量回归**：`python3 -m unittest discover -s .aegis/tests -t .aegis` → **Ran 80 tests / OK / exit 0**（原 70 个零删除零弱化 + 新增 10）。
2. **新增测试（10）**：
   1. `test_self_merge_cycle_rejected`
   2. `test_mapping_self_reference_rejected`
   3. `test_sequence_self_reference_rejected`
   4. `test_nested_cyclic_alias_rejected`
   5. `test_cyclic_merge_sequence_rejected`
   6. `test_shared_non_cyclic_alias_still_valid`（diamond 共享序列，两模块 source_roots 相等）
   7. `test_shared_merge_source_still_valid`（锚定模块 mapping 被第二模块 merge）
   8. `test_normal_merge_semantics_unchanged`（覆盖 + 先到优先）
   9. `test_load_config_never_raises_on_cyclic_inputs`（5 种循环输入：load_config 必返回、or_raise 必抛 ConfigValidationError）
   10. `test_recursive_alias_fail_closed_with_line`（单一 issue、STRUCTURE、消息含 line）
3. **gate-check test**：`Results: 9/10 PASS`，唯一非 PASS 为 `S6_complexity_growth` got BLOCKED（v1.0.0 历史遗留，与 P1/P1.1 完全一致）。日志 `/tmp/p111-gate-test.log`。
4. **gate-check ci 基线比对**：`phase5-1795492862.json`（本次）vs `phase5-1795491687.json`（P1.1 终版）→ **PER-CHECKER IDENTICAL: True**：gitleaks PASS / build FAIL / arch FAIL / baseline PASS / asset FAIL / mapper PASS / health PASS。build/arch/asset 为 v1.0.0 历史失败（I-03/I-04 范围），**零新增失败**。日志 `/tmp/p111-gate-ci.log`。
5. **独立 ad-hoc 验证（非 suite green）**：`hermes-verify-` 临时脚本 **15/15 PASS，exit 0**，跑完即清理——6 种循环形态（含双节点环）结构化拒绝 ×6、diamond 共享/共享 merge 源保持合法 ×2、merge 语义不变 ×2、F-26 重复键与内联 merge 源查重无回归 ×2、F-27 编码错误无回归 ×1、模板可加载 ×1、python tag 拒绝且不执行 ×1。
6. **Pyright**：本机无 pyright CLI（条件不满足，同 P1.1）；以 LSP 诊断替代——首轮报 `yaml.compose` Optional 收窄 1 条 ERROR，已按既有 `_MappingNode` 模式在函数内加 `if yaml is None: return` 守卫消除，后续 patch 无新诊断。
7. **Hook**：仓库无活动 Git Hook，结果 N/A（同 P1/P1.1）。

## 6. 提交纪律

- 独立提交 `fix(aegis): reject recursive YAML aliases`，**保留 P1.1 原提交 `025a30d`，不 amend**。
- 只暂存本次 4 个文件（errors.py / loader.py / test_project_config.py / 本报告）；未用 `git add .`；Phase 0 两份文档仍保持未跟踪，未混入。
- 不合并 main、不推送远端、不创建 Tag；不进入 P2。

## 7. 剩余问题（诚实留痕）

- build/arch/asset checker FAIL 与 `S6_complexity_growth` BLOCKED：v1.0.0 历史遗留，属 I-03/I-04，非本次引入。
- pyright CLI 缺失：以 LSP 诊断替代（见 §5.6）。
- `walk()` 本身是递归实现：对**极深但非循环**的合法文档，其深度上限与任何递归解析 pass 相同（Python 递归限制）；循环输入在祖先重现处即被拒绝，不会无限递归。如未来需要支持超深文档，可改迭代遍历（记录为备选，不在本次范围）。
- `governance.checker_settings` 已声明未接线、symlink 词法边界等遗留项维持 P1.1 报告口径。

## 8. Gate 结论

- **Gate 1（设计授权）**：PASS——两问题复现取证，根因明确，方案为构造前 identity 循环检测，不触碰边界。
- **Gate 2（实施审查）**：PASS——Loader 职责内聚（预检层新增一个组合期检查），Validator/Models 零改动，API 兼容（80 测试含全部原接口断言），EQ-08 错误路径全部结构化（无吞噬）。
- **Gate 3（质量授权）**：PASS——80/80 实证、diff 审查（+207/−3，测试零删除）、CI 与 P1.1 基线逐项一致、ad-hoc 15/15；历史失败已区分。

**完成后停止，等待用户验收；不进入 P2。**