# 本地 Hook / CI 验证报告（代码级 + 真实运行）

## A. 本地 pre-commit Hook

模板：`.aegis/templates/hooks/pre-commit`；安装位 `<project>/.aegis/hooks/pre-commit`；
激活经 `aegis-install init --git-hook` 写入 `.git/hooks/pre-commit` 委托包装。

核实结论（`tests/test_r5_gates.py::TestHookContract`，9 用例 + 真实运行）：

| 核实项 | 结论 | 证据 |
|---|---|---|
| 实际调用统一引擎 | ✅ | `python3 "$AEGIS_HOME/scripts/aegis.py" run --mode incremental` |
| 正确传递退出码 | ✅ | `set +e; ...; rc=$?; set -e; exit "$rc"`（逐字传播） |
| 阻止 FAIL | ✅ | stub exit 2 → hook rc 2 |
| 阻止 BLOCKED/UNKNOWN | ✅ | stub exit 3 → hook rc 3 |
| 阻止审批未满足 | ✅ | stub exit 4 → hook rc 4 |
| 无静默绕过 | ✅ | 空暂存 + exit 2 仍 rc 2；缺配置/缺核心→exit 1 |
| 保护已有用户 Hook | ✅ | `_copy_if_absent` → `SKIPPED_EXISTS`，用户内容原样 |
| 喂入真实变更证据 | ✅ | `git diff --cached`→`--changed-files/--diff-file`；stub 记录到暂存文件名 |

真实运行：安装模板到临时 git 项目，暂存 benign 文件，`AEGIS_HOME` 指向真实 `.aegis`，
运行 Hook → 真实引擎输出 `AEGIS_GATE: BLOCKED`，rc=3（源缺失项目 fail-closed，正确）。

**R1/R5 协同修复**：Hook 现将暂存变更（`git diff --cached`）作为风险证据喂入引擎，
自动风险识别据真实变更定档——避免无证据时盲目 UNKNOWN 升级，也杜绝调用方降级。
临时文件经 `trap ... EXIT` 清理。

## B. CI

模板：`.aegis/templates/ci/aegis-ci.yaml`（name `AEGIS Governance`，job `aegis`）。
仓库自身 CI：`.github/workflows/aegis-ci.yml`（name `AEGIS CI`，job `unit-tests`，
跑 canonical 套件，矩阵 Py3.10/3.11/3.12 × PyYAML6.0.3/6.0.4）。

核实结论（`TestCiTemplateContract`，7 用例）：

| 核实项 | 结论 | 证据 |
|---|---|---|
| 执行统一治理入口 | ✅ | run 步骤 `aegis.py run --mode full` |
| 完整适用治理域 | ✅ | `full_registry`（核心四 + 7 域），非 `--only` 子集 |
| 阻止失败合并 | ✅ | 非零退出使 job 失败；gov 步骤无 `continue-on-error` |
| 区分 SKIPPED 与 PASS | ✅ | 两者 exit 0（语义经 result.overall 区分），FAIL/BLOCKED/UNKNOWN 非零 |
| 上传可追溯证据 | ✅ | `--evidence` + `actions/upload-artifact@v4` `if: always()` |
| Checker 缺失 fail-closed | ✅ | required/adopted 缺失→BLOCKED→exit 3→job 失败 |
| 变更证据 | ✅ | `Collect change evidence` 步骤 + `--changed-files/--diff-file` |
| Required Status Check 名一致 | ✅ | job id `aegis` 稳定；required check 须匹配该 job 名 |

**代码级验证 ≠ 远程运行**：CI 模板已解析 + 步骤断言 + 本地真实引擎验证；**未在真实
GitHub Actions runner 上执行**（需推送触发，属远程 CI 运行证据，本轮未取得）。

## C. GitHub 服务端

见 `github-protection-report.md`。**本地 Hook/CI 不等于服务端强制**——已如实报告，
未冒充服务端已启用。