# Installation / Gitignore（WP-04）

`aegis-install.py init` 的脚手架与 Git 忽略规则。实现：`core/install/scaffold.py`
（`_merge_gitignore` / `_gitignore_block`），运行态路径权威：`core/engine/runtime_paths.py`。

## 1. `.aegis/.gitignore` 管理块

WP-04 采用**幂等、非覆盖**的安全合并：仅维护一个带标记的 managed 块，
管理条目为（相对 `.aegis/`）：

```
state/
evidence/
```

- `state/`：runs/ 、quarantine/ 、ci/ 、aegis-version.lock 等纯运行态。
- `evidence/`：运行证据。
- 已存在用户 `.aegis/.gitignore` 时**安全合并**，不覆盖、不删除用户自定义规则。
- 重复 `init` 幂等。

## 2.  tracked vs 运行态（明确边界）

| 文件类型 | Git 管理 |
|---|---|
| Project Contract | 是 |
| 治理策略（policies/governance） | 是 |
| ADR | 是 |
| 正式 Baseline | 是 |
| Finding 历史记录 | 按存储策略管理 |
| Runtime Artifact | 默认否（quarantine + 新鲜度管理） |
| Quarantine | 否（state/） |
| 临时 CI diff | 否 |
| 缓存和临时文件 | 否 |

**关键设计**：`assessments/` 保持 tracked——它是正式 Baseline / Finding 历史的权威之家
（card §4「保留正式 Baseline」「不得简单忽略整个 `.aegis/`」）。运行态 artifact 不靠
 blanket ignore，而由 quarantine 隔离 + 新鲜度校验管理；纯运行态目录 `state/`、`evidence/`
进入 managed ignore 块。`aegis-version.lock` 位于 `state/`，不被误认为业务代码修改。

## 3. 与 WP-03 协同

`runtime_paths.py` 集中化 Runtime Path Registry，`risk.py` 的 change_digest 排除
assessments/evidence/state 运行态，但**不排除** policies/governance 真实配置变更与用户源代码变化。
Quarantine 不导致下一次执行风险误升档；CI diff 临时文件不污染摘要。

## 4. 测试
`tests/test_wp04_scaffold_gitignore.py`（90 行）：新项目初始化、已存在 gitignore、
用户自定义规则、重复初始化幂等、Runtime 文件不出现在 Git 变更、治理配置可提交、
Baseline/ADR 不被忽略。