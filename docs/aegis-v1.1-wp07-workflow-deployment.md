# AEGIS v1.1 — WP-07 Trusted Workflow 部署前置与信任边界

状态：**代码与本地结构验证已完成；远程 GitHub Actions 尚未验证（需管理员）。**

## 1. 工作流文件

| 文件 | 触发 | 信任角色 |
|---|---|---|
| `.github/workflows/aegis-pr-scan.yml` | `pull_request`（PR head，不可信） | 仅产公共辅助数据 `changed-files.txt` / `change.diff`（artifact `pr-aux-data`），**非权威** |
| `.github/workflows/aegis-trusted-gate.yml` | `workflow_run`（默认分支权威） | 可信门禁：自算可信 diff + Source Manifest + Artifact 身份 + Baseline + Gate |

## 2. 默认分支权威机制（card §8）

GitHub 的 `workflow_run` 触发器**只有当该工作流文件存在于默认分支时才会生效**。因此
`aegis-trusted-gate.yml` 必须先合并到默认分支（main），`workflow_run` 才能被触发。
触发后 job 以**默认分支的工作流定义与权限**运行（可信核心），绝不使用 PR 携带的工作流副本。

## 3. 部署前置条件（需仓库管理员，尚未执行）

1. 将 `aegis-trusted-gate.yml` 与 `aegis-pr-scan.yml` 合并到默认分支 main。
   —— 本轮**严禁擅自修改/合并 main**，故此步骤列为部署前置，未执行。
2. 确认仓库 `Actions` 权限允许 `workflow_run` 触发与 `actions: read` / `pull-requests: read`。
3. 确认 `GITHUB_TOKEN` 可读取关联 PR 元数据（`gh api repos/.../pulls/{n}`）。

**在上述管理员步骤完成前，远程 Actions 路径标记为「尚未验证」。本文件不声称任何远程运行结果。**

## 4. 信任边界（已在代码与本地结构测试中验证）

- PR 身份（repository_id / pr_number / base_sha / head_sha / workflow_run_id /
  run_attempt / trusted_core_sha）由可信 job 从 `workflow_run` 事件 + 可信 GitHub API
  交叉验证后，经 **env 注入**（`AEGIS_*`）。引擎只读 env，绝不读 agent JSON / PR yaml。
- 可信核心 checkout 默认分支到 `trusted-core/`；不可信 PR head checkout 到隔离
  `pr-source/`（`AEGIS_SOURCE_ROOT`）；artifact/证据写入隔离 `aegis-runtime/`
  （`AEGIS_RUNTIME_ROOT`）。三者互不覆盖。
- 上游 `pr-aux-data` 仅以数据下载（`continue-on-error`），**绝不**作为权威变更证据。
  可信门禁用 `core.engine.change_evidence` 自算 `git diff --no-ext-diff --no-textconv
  --find-renames --binary base head`，伪造空 diff 无法缩小可信范围。
- 上游 conclusion 非 success 时门禁 fail-closed（不运行）。

## 5. 本地验证证据

- `tests/test_wp07_workflow.py`：8 项结构信任属性断言（workflow_run 触发、默认分支
  checkout、env 键全集匹配 `PR_ENV_KEYS`、source/runtime 隔离、上游仅数据、full CLI）。
- 两个工作流 YAML 经 `yaml.safe_load` 解析通过。
- 真实远程运行：**未执行 / 未验证**（部署前置条件未满足）。