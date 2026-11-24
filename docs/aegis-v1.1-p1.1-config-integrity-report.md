# AEGIS v1.1 — P1.1 配置完整性加固交付报告

- **Task ID**: AEGIS-V11-P1.1
- **Risk**: LOW（快车道；改动面限 `.aegis/core` + 测试，无新表/接口/状态机）
- **Base Commit**: `6845d9ddad24ce91a115a41c1751eff17cdb5a87`（P1/I-01）
- **Branch**: `feature/aegis-v1.1-project-aware-governance`
- **日期**: 2026-11-24
- **状态**: 实施完成，等待用户验收。**未合并 main、未推送远端、未创建 Tag、未进入 P2。**

---

## 1. Git 检查（任务卡 §一）

| 检查项 | 结果 |
|---|---|
| 当前 HEAD（实施前） | `6845d9ddad24ce91a115a41c1751eff17cdb5a87` = Base Commit ✓ |
| 当前分支 | `feature/aegis-v1.1-project-aware-governance` ✓ |
| git status（实施前） | 仅 Phase 0 两份未跟踪文档（assessment/roadmap），归属上一阶段，**未覆盖、未清理、未混入本次提交** |
| main | `668b296f2481a1de325319a523125721aaa2cf1e`，提交前后未动 ✓ |
| aegis-v1.0.0 Tag | `aegis-v1.0.0^{commit}` = `668b296f…`，提交前后未动 ✓ |
| 活动 Git Hook | 无（`.git/hooks/` 仅 sample）→ Hook 结果 N/A |

## 2. 三个问题的根因与修复（Gate 1）

### F-26 YAML 重复键（`.aegis/core/loader.py`）

- **根因**：原 `loader.py:101` 裸 `yaml.safe_load`。PyYAML SafeLoader 默认允许
  重复 Mapping Key，后值静默覆盖前值，配置错误不可见。
- **修复**：新增 `_AegisSafeLoader(yaml.SafeLoader)`，**仅重写 `construct_mapping`**，
  在构造期对每个 Mapping 的显式键做逐映射查重；`_check_duplicate_keys()` 以该
  子类驱动一次**构造预检**（`get_single_data()` + `dispose()`，构造结果丢弃）。
  正式解析入口**仍为 `yaml.safe_load`**（原测试 `test_no_cwd_no_exec_safe_yaml_only`
  硬断言该字面量，且 SafeLoader 安全构造器一个未动）。
- **安全属性**：未添加任何不安全构造器；`!!python/object/apply` 等标签仍被
  SafeLoader 拒绝且不执行（新增测试复验，marker 文件未生成）。
- **错误信息**：`DUPLICATE_YAML_KEY`（STRUCTURE），消息含重复键 repr 与
  **两处 1-based 行号**（first defined at line N, repeated at line M）。
- **alias / merge key 语义（明确拍板）**：
  - 任意深度、任意 Mapping 的**显式重复键** → 拒绝（含经 alias 解析到同一键的情形）；
  - `<<` 合并键保留标准 YAML 语义：合并值是默认值，**显式键合法覆盖合并默认值，
    不算重复**；多个合并源按先到优先（earlier wins）；
  - 每个合并源 Mapping——**无论锚定还是内联匿名**——自身的显式键都被递归查重
    （源内重复键同样拒绝，含合并序列中的源）。注意：PyYAML `flatten_mapping`
    会把内联源直接拼接进父 Mapping 而不单独构造它，因此查重必须在 flatten
    **之前**递归遍历合并源（发现与修复过程见 §8）；
  - `&anchor` / `*ref` 别名合法；不同 Mapping 中同名（甚至同值）字段**不误判**
    （逐映射 `seen` 字典，非全局键集）。
- **合法模板不破坏**：`templates/project/aegis-project.yaml.template`（87 行，
  无重复键/alias/merge）新增测试实测加载 OK。

### F-27 非法 UTF-8（`.aegis/core/loader.py`）

- **根因**：原 `loader.py:94` 只 catch `OSError`；`UnicodeDecodeError` 是
  `ValueError` 子类，直接逃出 `load_config()`。
- **修复**：读取改 `encoding="utf-8-sig"`（容忍并剥离 UTF-8 BOM）；在 `OSError`
  之前捕获 `UnicodeDecodeError` → 结构化 `ConfigIssue(STRUCTURE,
  CONFIG_ENCODING_ERROR, "$", …)`，消息为受控文本（含非法字节偏移区间，
  **不泄露原始 Python 异常/Traceback**）。
- **接口不变**：`load_config()` 返回类型与三分类（STRUCTURE/PATH/ENVIRONMENT）
  不变；读取异常仍 `CONFIG_READ_ERROR`(ENVIRONMENT)、缺失仍
  `CONFIG_NOT_FOUND`(ENVIRONMENT)、空文件仍 `NOT_A_MAPPING`(STRUCTURE)。
- **行为变化（有意）**：BOM 文件原先触发 `YAML_PARSE_ERROR`，现合法加载。

### F-28 深度不可变（`.aegis/core/models.py`）

- **根因**：原 `models.py:57`（`Governance.checker_settings`）与 `:69`
  （`ProjectConfig.technology`）是可变 Mapping 字段；`dataclass(frozen=True)`
  只阻止属性重绑定，内部 dict/list 仍可改，且与输入共享引用。
- **修复**：新增模块级 `deep_freeze()`（Mapping→`MappingProxyType` 包**新 dict**；
  list/tuple→tuple；set→frozenset；逐层**复制**）与 `thaw()`（逆向，供序列化）；
  四个模型（Command/Module/Governance/ProjectConfig）各加 `__post_init__`，
  经 `_freeze_container_fields()` 用 `object.__setattr__` 冻结全部容器字段。
- **选型**：采用任务卡建议的 `MappingProxyType`（标准库、零依赖），不造自定义
  FrozenMapping。因其不可被 `json.dumps` 直接序列化，每个模型新增递归
  `to_dict()`（内部 `thaw`）；`summary()` 形状与 `ConfigResult.to_dict()` /
  `ConfigIssue` 接口**逐字未动**。
- **隔离性**：冻结即复制——构造后修改原始输入 dict/list 不影响模型（新增测试实证）。
- **frozen 保留**：四个 dataclass 仍 `frozen=True`，属性重绑定仍抛
  `FrozenInstanceError`（新增测试实证）。

## 3. Gate 2 — 职责与 API 兼容性

| 面 | 结论 |
|---|---|
| `load_config(config_path, *, check_environment=False) -> ConfigResult` | 签名、返回接口未变 |
| `load_config_or_raise(...) -> ProjectConfig` | 未变 |
| `ConfigResult`（ok / issues_by_category / to_dict）、`ConfigIssue`（category/code/field/message/to_dict） | 逐字未动 |
| 模型字段名/类型/默认值/访问方式（含 `config_file`、`technology`、`checker_settings`、`module()`/`command()`/`summary()`） | 未变；仅新增 `__post_init__`/`to_dict` |
| `validator.py` | **零改动** |
| `aegis-project.schema.yaml` | **零改动**（未发现必须兼容的错误） |
| 六个 Checker / gate-check.py / baseline-check.py / Git Hook / CI / 治理规则 | **零改动** |
| 错误码 | 仅新增 2 个：`DUPLICATE_YAML_KEY`、`CONFIG_ENCODING_ERROR`（均 STRUCTURE）；三分类体系不变 |
| 职责边界 | Loader 只管读取/预检/编排；查重逻辑内聚于 Loader 的 SafeLoader 子类；冻结内聚于 Models；Validator 无新职责 ✓ EQ-02/04/05 |
| EQ-08 | 新错误路径全部 Tier 1（结构化拒绝、fail-closed、无静默恢复）；无 Tier 2 兜底 |
| EQ-07 | loader.py 221→337 行、models.py 100→214 行，均远低于阈值；无 >100 行函数 |
| EQ-06 | 无文件删除/移动/重命名 → 不适用 |
| EQ-11 | 安全构造器未放松、无命令/代码执行、gitleaks PASS（见 §5） |
| 依赖 | 零新增（仅 stdlib：types/collections.abc/dataclasses.fields） |

## 4. 回归测试（任务卡 §五）

```
python3 -m unittest discover -s .aegis/tests -t .aegis
Ran 70 tests in 0.269s
OK
SUITE_EXIT=0
```

- **原有 38 个测试：逐字未动**（`git diff` 该文件删除行 = 0，纯追加），全部通过。
- **新增 32 个**（3 个测试类，全部临时目录 `tempfile.TemporaryDirectory`，
  不依赖任何真实业务仓库/数据库）：

**TestDuplicateKeyDetection（17，F-26）**
1. `test_duplicate_project_id_rejected` — 重复 project_id，消息含键+两处行号
2. `test_duplicate_governance_mode_rejected` — 重复 governance.mode
3. `test_nested_duplicate_field_rejected` — 嵌套重复 enabled
4. `test_same_field_name_different_mappings_ok` — 不同映射同名/同值不误判
5. `test_alias_scalar_value_ok` — YAML alias 合法
6. `test_duplicate_key_via_alias_rejected` — alias 键重复拒绝
7. `test_merge_key_override_ok` — merge 默认值被显式键合法覆盖
8. `test_merge_multiple_sources_earlier_wins` — 多合并源先到优先
9. `test_duplicate_explicit_key_with_merge_rejected` — merge 存在时显式重复仍拒绝
10. `test_duplicate_inside_merge_source_rejected` — 锚定合并源内部重复拒绝
11. `test_duplicate_inside_inline_flow_merge_source_rejected` — 内联 flow 合并源内部重复拒绝
12. `test_duplicate_inside_inline_block_merge_source_rejected` — 内联 block 合并源内部重复拒绝
13. `test_duplicate_inside_inline_merge_sequence_rejected` — 合并序列中某源内部重复拒绝
14. `test_inline_merge_override_without_duplicates_ok` — 内联合并+显式覆盖无重复仍合法
15. `test_python_tag_still_rejected_and_not_executed` — 原拒绝行为保持，未执行
16. `test_template_still_loads` — 合法模板不破坏
17. `test_duplicate_keys_accumulate_single_issue_and_fail_closed` — fail-closed，无部分配置

**TestEncodingAndReadErrors（7，F-27）**
18. `test_invalid_utf8_bytes_structured` — 非法字节→STRUCTURE/CONFIG_ENCODING_ERROR，无异常泄露
19. `test_encoding_error_never_escapes` — load_config 返回不抛；or_raise 抛 ConfigValidationError
20. `test_empty_file_not_a_mapping` — 空文件→NOT_A_MAPPING(STRUCTURE)
21. `test_normal_utf8_chinese_ok` — 正常 UTF-8（中文）OK
22. `test_utf8_bom_tolerated` — BOM 容忍并剥离
23. `test_missing_file_environment` — 缺失→CONFIG_NOT_FOUND(ENVIRONMENT)
24. `test_unreadable_file_environment` — chmod 000→CONFIG_READ_ERROR(ENVIRONMENT)（root 下 skipIf）

**TestDeepImmutability（8，F-28）**
25. `test_top_level_mapping_mutation_fails` — 顶层 Mapping 修改 TypeError
26. `test_deep_mapping_mutation_fails` — 深层 Mapping 修改 TypeError
27. `test_nested_list_mutation_fails` — 嵌套 List→tuple，append/下标写失败
28. `test_original_input_mutation_isolated` — 原始输入后续修改不影响模型
29. `test_model_json_serializable` — to_dict/summary/ConfigResult.to_dict 均可 json.dumps
30. `test_serialization_deterministic` — 多次序列化一致（含 sort_keys 与跨实例）
31. `test_frozen_dataclass_preserved` — 四模型属性重绑定仍 FrozenInstanceError
32. `test_deep_freeze_and_thaw_roundtrip` — 冻结类型正确、thaw 往返一致

- **Pyright**：本机无 pyright CLI（`which pyright` 缺失，任务卡条件「如果原环境
  已配置」不满足）→ 以编辑器 LSP（Pyright 引擎）诊断替代：四个改动文件
  **0 错误 0 警告**。新增测试中故意的非法 mutation 用 `Any`/`cast` 标注视图，
  运行时断言未弱化。

## 5. Gate 3 — 门禁与基线比较

| 证据 | 结果 |
|---|---|
| 全量测试 | 70/70 OK，0.269s，SUITE_EXIT=0（§4） |
| Diff 审查 | 代码 4 文件 +623/−3（对 Base）；删除行仅 3 行且均为预期替换（`utf-8`→`utf-8-sig` 一行、models 两行 import）；测试文件零删除 |
| `gate-check.py test`（故障注入） | **9/10 PASS**；唯一 FAIL = `S6_complexity_growth`（got BLOCKED）——与 P1 基线相同，**历史失败** |
| `gate-check.py ci`（全量） | gitleaks ✓PASS / build ✗FAIL / arch ✗FAIL / baseline ✓PASS / asset ✗FAIL / mapper ✓PASS / health ✓PASS；OVERALL FAIL |
| 与 P1 基线逐项比对 | `phase5-1795491687.json`（本次最终态）vs `phase5-1795488793.json`（P1）：**七个 checker 状态逐项 IDENTICAL=True** |
| 与 main 基线 | main 基线 `phase5-1795488343.json` 同为 build/arch/asset FAIL 模式 |
| gitleaks | PASS（ci 内执行，0.2s）→ EQ-11 证据 |
| 独立 ad-hoc 验证 | `hermes-verify-` 临时脚本 **27/27 PASS**（exit 0，跑完即清理）：F-26×11 / F-27×6 / F-28×8 / API×2，含内联 merge 边界与合法语义保持；与套件互为佐证，不互相冒充 |
| Hook | **N/A（未安装活动 Hook）**，按证据政策不写 PASS |

**历史失败 vs 本次新增**：build/arch/asset FAIL 与 S6 FAIL 均为 v1.0.0 原有
Checker 问题（本仓库无 Java 构建等，Phase 0 已审计、P1 已记录，属 I-03/I-04
范围），**本次零新增失败**。gate-check 退出码恒 0 为 v1.0.0 历史行为，
OVERALL 以日志/报告 JSON 为准。

## 6. Git 提交（任务卡 §八）

- 提交信息：`fix(aegis): harden project config integrity`
- 逐文件显式 `git add`（**未用 `git add .`**），共 5 个文件：
  1. `.aegis/core/errors.py`
  2. `.aegis/core/loader.py`
  3. `.aegis/core/models.py`
  4. `.aegis/tests/test_project_config.py`
  5. `docs/aegis-v1.1-p1.1-config-integrity-report.md`（本文件）
- Phase 0 两份文档保持未跟踪，未混入。
- **Commit SHA**：本文件与代码同批入库，无法自引最终 SHA；**最终 SHA 以
  `git log -1 --format=%H` 为准**，并在交付对话中同步给出。
- 测试数量：**70**（原 38 + 新 32）。
- Gate 结果：Gate 1/2/3 通过（§2/§3/§5）；ci OVERALL FAIL 为历史基线，逐项一致。
- Hook 结果：**N/A（未安装）**。
- 新增测试：32（清单见 §4）。
- 本提交在验收前 amend 过一次：ad-hoc 验证发现内联合并源内部重复键漏检（§8），
  修复并补 4 个回归测试后仍为**单一独立提交**；未推送，amend 无远端影响。
- 剩余问题：见 §7。
- 未合并 main、未推送远端、未创建 Tag。

## 7. 剩余问题（不在本次范围）

1. build/arch/asset 历史 FAIL 与 S6_complexity_growth 历史 FAIL → I-03/I-04。
2. `governance.checker_settings` 已声明已冻结但**未接线**到 Checker（P1 遗留）。
3. symlink 词法边界 → I-02。
4. 用户口径「37 条治理规则」vs registry 实测 35 条（EQ16/UER16/ARCH3）→ 待用户确认，本次未改规则。
5. gate-check 退出码恒 0（v1.0.0 历史行为）→ 后续阶段处理。
6. pyright CLI 缺失 → 如需独立静态门禁，后续安装配置。

## 8. 过程记录（诚实留痕）

实施首轮曾尝试整文件重写 loader/models，导致 API 漂移
（`validate_semantics` 签名、`ConfigResult` 位置、`_materialize_checker_settings`
丢失等），套件 38 tests → 24 errors。随即 `git checkout HEAD --` 回滚两文件，
改为**基于原文的逐段定向 patch**（本轮 §2 方案），一次通过 66/66。
教训：对已有测试硬约束（源码字面量断言、函数签名）的模块，禁止整文件重写。

验收前独立 ad-hoc 验证（27 项）又发现一处真实漏检：**内联匿名合并源**
（`<<: {mode: a, mode: b}`、block 内联、合并序列中的源）内部的重复键未被拒绝。
根因：PyYAML `flatten_mapping` 把内联源拼接进父 Mapping 而**不单独构造**它，
原查重只在 flatten 前检查父 Mapping 显式键；canonical 测试未暴露是因为其合并源
均为锚定源（作为独立 Mapping 被查到）。修复：查重抽为递归
`_reject_duplicate_keys()`，在 flatten 前遍历每个合并源自身的显式键；补 4 个
回归测试，70/70 全绿、ad-hoc 27/27 全绿、合法 merge 语义（显式覆盖/先到优先）
实测保持。另诚实留痕：首轮 ad-hoc 12/25 的失败是**脚本自身夹具形状错误**
（`project.*`/`build.commands` 误写为顶层字段），修正夹具后才暴露上述真实缺口。

## 9. 规则适用小结（EQ）

- 适用：EQ-02/04/05（职责内聚）、EQ-07（复杂度远低于阈值）、EQ-08（错误全
  Tier 1 结构化）、EQ-09（70 测试实证）、EQ-11（安全构造器未放松+gitleaks）、
  EQ-14（PASS 均有执行证据）、EQ-15/16（剩余问题已登记 §7）。
- 不适用：EQ-06（无删除）、ARCH-002/003（无跨模块依赖变化，core 内部）。
- 治理规则编号零新增；Schema 零改动；六个 Checker 零改动。