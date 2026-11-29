# GitHub 服务端保护状态报告 + 正式保护策略（待授权）

仓库：`yuge-demo/aegis`（remote `github` = https://github.com/yuge-demo/aegis.git）。

## 一、实际读取结果（READ-ONLY，未做任何修改）

| 读取项 | 方法 | 结果 | 可信度 |
|---|---|---|---|
| 仓库可达性 | 匿名 `GET /repos/yuge-demo/aegis` | **HTTP 200**（公开仓库） | 已确认 |
| Repository Rulesets | 匿名 `GET /repos/yuge-demo/aegis/rulesets` | **HTTP 200，`[]`** | **已确认：无任何 ruleset** |
| main classic branch protection | 匿名 `GET /repos/.../branches/main/protection` | **HTTP 401 Requires authentication** | **未确认（需 auth）** |
| 功能分支保护 / Required Status Checks / 管理员绕过 | `gh api`（未登录） | `gh auth login` 提示 | **未确认（需 auth）** |

环境：`gh auth status` → "You are not logged into any GitHub hosts"。无 `GH_TOKEN`。

### 诚实结论
- **Rulesets：确认无**（匿名 API 返回空数组，可重复验证）。
- **Classic branch protection：无法确认**——匿名读取需认证（401）。在取得 auth 前，
  **不能声称 main/功能分支已受保护或未受保护**；本轮如实标记为"未验证"。
- **Required Status Checks / 管理员绕过 / 未受保护写入入口**：均需认证读取，未确认。
- 本轮**未修改**任何保护规则、Ruleset、Required Status Checks、管理员绕过权限
  （卡片安全限制：不得擅自修改）。

## 二、正式保护策略（建议，等待仓库管理员明确授权后实施）

目标分支：`main`（及未来正式发布分支，如 `release/**`）。

### 方案 A — Branch Protection（classic）
对 `main`：
- Require a pull request before merging（≥1 approval，dismiss stale reviews）。
- Require status checks to pass before merging，且 branches up to date。
  - Required check：**`aegis`**（CI 模板 `AEGIS Governance` workflow 的 job 名）；
    若采用仓库自身 `AEGIS CI` workflow，则 required check 为对应 job 名
    （`Unit tests (Python 3.10)` 等矩阵名，或聚合 job）。**名称必须与实际 workflow
    job 名逐字一致**，否则 required check 永远 pending。
- Require conversation resolution。
- Do not allow bypass（含 administrators）——除非明确授权管理员绕过。
- Restrict pushes（禁止直接 push main）。

### 方案 B — Repository Ruleset（推荐，更细粒度）
- Target：`main` + `release/**`（include）。
- Rules：restrict deletions / restrict force-pushes / require linear history /
  require pull request（≥1 approval）/ require status checks `aegis` /
  block force pushes。
- Bypass list：空（不授权任何绕过）。

### 所需权限
- 仓库 **Admin** 角色（或 fine-grained PAT 含 `Administration: read/write`、
  `Contents: read`）。读取保护需 `Administration: read` 或经典 `repo` scope。
- 实施需管理员明确授权（本轮不执行）。

### 验证方法（授权实施后）
1. 认证读取：`gh api repos/yuge-demo/aegis/branches/main/protection` 应返回 200 +
   `required_status_checks.contexts` 含 `aegis`。
2. `gh api repos/yuge-demo/aegis/rulesets` 应返回非空，target 含 main。
3. 负向测试：开一个故意 FAIL 的 PR，确认 required check 失败时**合并被阻止**；
   管理员尝试绕过应被拒（若未授权绕过）。
4. 确认无未受保护写入入口（direct push main 被拒）。

## 三、本轮边界声明

服务端设置如需管理员授权，本报告提供完整配置方案、所需权限、目标分支与验证方法，
**等待明确授权**。本轮已完成本地 Hook 与 CI 的**代码级 + 真实运行**验证
（见 `hook-ci-report.md`）。**未配置/未确认服务端保护时如实报告，不冒充已强制执行。**