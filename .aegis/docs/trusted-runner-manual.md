# AEGIS Trusted Runner 部署手册（WP-05）

> 适用版本：AEGIS v1.1（PRE-SYNC 卡 §6）
> 配套代码：`core/trust/runner.py` · `scripts/aegis-trusted-runner.py` ·
> `runners/github-actions/aegis-trusted-approval.yml` · `runners/local/`
> 测试：`tests/test_wp05_trusted_runner.py`

---

## 1. 定位与信任模型

AEGIS 的 HIGH/CRITICAL 治理动作需要**人类审批**。审批链路分三个角色，
职责单一、互不越权（EQ-04/05）：

| 角色 | 持有什么 | 做什么 | 不做什么 |
|---|---|---|---|
| **Approval Issuer**（独立审批签发方） | Ed25519 **私钥种子** | 人类审核后签发 `ApprovalRecord`（`issue_signed_approval`） | 不参与治理执行；私钥永不进入 runner/agent |
| **Trusted Runner**（本手册） | **runner secret**（HMAC 密钥）+ 审批人**公钥**表 | 生成 attested trust bundle、初始化受保护账本、向引擎注入 env | 不签发审批；不持有私钥；不运行 agent 代码 |
| **AEGIS Engine**（确定性引擎） | 无长期秘密 | `load_trust_context` 验证 HMAC 证明 → 验证审批签名 → 账本原子消费 | 不接受任何未证明的信任来源 |

信任边界（F1）：**只有被 runner secret HMAC 证明过的注入才是权威信任来源。**
普通项目环境变量、项目内配置文件（如 `.aegis/governance/approval-trust.yaml`）
一律不是信任来源——引擎 `load_trust_context` 对缺失/伪造/项目内来源
fail-closed（`ok=False`），HIGH/CRITICAL 动作保持 BLOCKED。

> ⚠️ **DEV-ONLY 警告**：`run-local`（本地 Trusted Runner）只是**开发验证**
> 工具。开发机上同一 OS 用户同时持有 secret、bundle 与 agent 进程，步骤隔离
> 只是建议性的。**它不是生产可信审批端点**。生产信任必须来自受保护 CI 环境
> （§3）或外部审批服务（§9）。

## 2. Trust Bundle 与证明流程

### 2.1 Bundle 格式（仅公钥）

```json
{
  "trusted_approvers": {"<key_id>": {"public_key": "<64-hex Ed25519 公钥>"}},
  "revoked_approval_ids": ["<approval_id>", "..."],
  "source_identity": "github-actions:<org>/<repo>",
  "trusted_run_id": "<run-id>-<attempt>",
  "ledger_path": "/protected/outside/project/ledger.db"
}
```

- `trusted_approvers`：**公钥**表。私钥种子永远不出现在 bundle、runner 代码
  或 agent 可读的任何位置。
- `source_identity` / `trusted_run_id`：必须非空，否则引擎拒绝
  （`source-unidentified`）。
- `ledger_path`：受保护消费账本路径（项目外）。

### 2.2 HMAC 证明（runner 身份不可伪造）

```
attestation = HMAC-SHA256(runner_secret, canonical_json(bundle))
canonical_json = json.dumps(bundle, sort_keys=True, separators=(',',':'), ensure_ascii=False)
```

实现**复用**引擎的 `core.engine.approval_trust.compute_attestation`
（`core/trust/runner.py:attest_bundle` 是其薄封装），runner 与引擎对同一
canonical 形式计算，无第二套实现。没有受保护 secret 就无法伪造证明：
篡改 bundle 任何一个字节 → HMAC 不匹配 → `attestation-invalid`。

### 2.3 注入 env（只交给引擎进程）

| 环境变量 | 内容 | 来源 |
|---|---|---|
| `AEGIS_TRUST_PROVIDER` | inline bundle JSON（CI protected secret 场景） | runner 生成 |
| `AEGIS_TRUST_PROVIDER_FILE` | 受保护 bundle 文件路径（项目外） | runner 生成 |
| `AEGIS_TRUST_RUNNER_SECRET` | runner secret（**绝不打印**） | 受保护 secret 存储 |
| `AEGIS_TRUST_PROVIDER_ATTESTATION` | HMAC hex（公开值，可打印） | runner 计算 |
| `AEGIS_TRUST_OWNER_UID` | bundle 文件可信属主 uid（file 源必设） | runner uid |
| `AEGIS_APPROVAL_LEDGER` | 账本路径 | attested bundle |

`core/trust/runner.py:build_injection_env` 生成上述 dict。**该 dict 含
secret，只能交给确定性引擎子进程，绝不交给 agent 可读步骤、绝不打印。**

### 2.4 引擎侧验证（fail-closed，单一权威）

`load_trust_context(env, project_root)` 依次检查：provider 存在 →
secret + attestation 存在 → HMAC 匹配 → source/run_id 非空 →
（file 源）路径在项目外、非 group/world-writable、`st_uid == AEGIS_TRUST_OWNER_UID`。
任一失败：`ok=False`，reason ∈ `absent` / `attestation-missing` /
`attestation-invalid` / `source-unidentified`。账本在项目内 →
`in-project-rejected`。**Trust Context 缺失 ⇒ HIGH/CRITICAL BLOCKED。**

## 3. GitHub Actions 部署（生产参考实现）

参考工作流：`runners/github-actions/aegis-trusted-approval.yml`。

### 3.1 步骤隔离（Agent vs Runner）

```
job: agent（不可信）                 job: trusted-gate（受保护环境 aegis-trusted）
┌─────────────────────────┐         ┌──────────────────────────────────────────┐
│ 无 environment:          │  公共   │ environment: aegis-trusted               │
│ 无任何 secrets 表达式     │ 工件───▶│ permissions: contents: read              │
│ agent 代码/产物           │ (artifact)│ ① init-ledger（项目外，权限+属主检查）   │
│ 只能产出 changed-files/  │         │ ② gen-bundle（公钥来自受保护环境变量）     │
│ diff 等公共工件           │         │ ③ attest（secret 仅在本 job）            │
└─────────────────────────┘         │ ④ gate：仅运行确定性引擎 aegis.py run     │
                                    │    （bundle 文件 + attestation + secret   │
                                    │      直接来自环境 secret 存储）           │
                                    └──────────────────────────────────────────┘
```

隔离要点：

1. **agent job 没有 `environment:`，整个 job 内没有任何 secrets 表达式**——
   GitHub 不会把 `AEGIS_TRUST_RUNNER_SECRET` 注入该 job 的作用域。
2. 跨 job 边界只传递**公共工件**（upload/download-artifact：changed-files、
   diff）。secret、私钥、账本都不跨边界。
3. `trusted-gate` 只运行确定性代码（runner CLI + 引擎），**不运行 agent
   代码**；agent 产物只作为引擎的输入证据。
4. 触发器用 `pull_request`（**不是** `pull_request_target`）：fork PR 的代码
   由 GitHub 保证拿不到任何 secret。
5. 受保护文件放在 `${{ runner.temp }}/aegis-trust`（**项目工作区之外**）——
   引擎拒绝项目内信任文件；`AEGIS_TRUST_OWNER_UID` 设为 runner uid，引擎
   复核属主。

#### 3.1.1 可信代码来源边界（FINAL WP-05 P0 修复）

默认 `actions/checkout@v4` 在 `pull_request` 下检出 **PR 合并提交**——若 trusted-gate
用它，PR 自带的 runner 脚本/引擎/checker 命令就会带着 runner secret 执行。修复后：

- **可信 Core 固定来源**：trusted-gate 用 `ref: ${{ vars.AEGIS_TRUSTED_CORE_REF }}`
  检出受保护分支或明确 Git SHA，**绝不**默认 PR merge ref。本 job 执行的一切
  （runner CLI、引擎、`.aegis/aegis-project.yaml` 的 checker 命令、Hook、构建脚本）
  都来自该可信 checkout。
- **fail-closed 守卫**：`runners/github-actions/verify-trusted-source.sh` 在
  `AEGIS_TRUSTED_CORE_REF` 未设置、或检出 HEAD 等于 PR head/merge SHA 时拒绝运行
  （exit 1）。**人工环境审批不能替代可信代码来源验证。**
- **PR 源码隔离为数据**：PR 源码单独检出到 `pr-source-data/`（ref 为 PR head），
  仅作扫描数据——绝不执行、绝不 source、绝不作为配置/脚本权威。公共工件
  （changed-files/diff）同样仅作数据传入 `--changed-files`/`--diff-file`。
- **信任根不可被 PR 覆盖**：trust 文件在 `runner.temp`（项目外）；可信 Core 与 PR
  数据目录分离，PR 文件无法覆盖 runner 脚本/验证引擎/信任根。
- **secret 不接触不可信代码处理**：runner secret 仅在 attest/gate 步骤 env；PR 数据
  下载/检出步骤无 secret。不可信代码（PR 脚本）从不执行，故从不接触 secret。

### 3.2 一次性仓库配置

1. **Settings → Environments → New environment**：名称 `aegis-trusted`；
   启用 **Required reviewers**（人类审批门禁：受保护 job 需人工批准才运行）。
2. **Environment secret**：`AEGIS_TRUST_RUNNER_SECRET`。
   生成：`openssl rand -hex 32`（≥32 字节随机 hex；存入后不再回显）。
3. **Environment variable**：`AEGIS_TRUST_APPROVER_PUBLIC_KEYS`，JSON：
   `{"<key_id>": {"public_key": "<64-hex 公钥>"}}`。
   公钥来自你的 Approval Issuer / IdP（§9）；**绝不放私钥**，也绝不从
   agent 可编辑的仓库文件读取。
4. **可信 Core 来源**：environment variable `AEGIS_TRUSTED_CORE_REF` —— 受保护
   分支名或明确 commit SHA，承载可信 AEGIS Core，**绝不**填 PR ref。trusted-gate
   据此检出可信代码；`verify-trusted-source.sh` 守卫拒绝未设置或解析到 PR 代码。
5. **最小权限**：workflow 与两个 job 均只声明 `permissions: contents: read`。
6. 将参考工作流复制到 `.github/workflows/`，按仓库实际调整 agent 步骤与
   `--config` 路径。

### 3.3 工作流中的 secret 引用（仅 trusted-gate job）

attest 步骤与 gate 步骤通过 GitHub secrets 表达式引用环境 secret：
`${{ secrets.AEGIS_TRUST_RUNNER_SECRET }}`；审批人公钥通过受保护环境变量：`${{ vars.AEGIS_TRUST_APPROVER_PUBLIC_KEYS }}`。
GitHub 对注册 secret 自动做日志掩码；runner CLI 另保证 secret
不进 argv、不进输出（§7）。

### 3.4 审批消费

gate 步骤默认**不带** `--approval`：HIGH/CRITICAL 且无有效审批 → 引擎
exit 4（`REQUIRED_NOT_SATISFIED`，BLOCKED）。人类审批由独立 Approval Issuer
带外签发（私钥在 Issuer 侧），将 `approval.json` 作为受保护工件传入后
追加 `--approval path/to/approval.json`；引擎验签 + 账本原子消费，
重放/吊销/过期均拒绝（F2）。

## 4. 本地 Trusted Runner（DEV-ONLY）

CLI：`scripts/aegis-trusted-runner.py`（子命令与退出码见 §10）。

```bash
# 初始化受保护账本（项目外；检查目录权限+属主）
python3 scripts/aegis-trusted-runner.py init-ledger \
  --path /protected/ledger.db --project-root /path/to/project

# 生成公钥 bundle（受保护文件，0600，项目外）
python3 scripts/aegis-trusted-runner.py gen-bundle \
  --approver lead-ed25519-1=<64-hex 公钥> \
  --source-identity local-dev --run-id dev-1 \
  --ledger /protected/ledger.db --out /protected/bundle.json \
  --project-root /path/to/project

# HMAC 证明（secret 只从环境变量读取，绝不进 argv）
# （先由受保护存储把 runner secret 注入环境变量；不回显、不进 argv）
python3 scripts/aegis-trusted-runner.py attest \
  --bundle /protected/bundle.json --out /protected/attestation.txt

# 端到端本地验证（dev-only）：自动完成上述全部 + 运行引擎
python3 scripts/aegis-trusted-runner.py run-local \
  --config /path/to/project/.aegis/aegis-project.yaml \
  --approver lead-ed25519-1=<64-hex 公钥> -- --tier HIGH
```

或直接用示例脚本：`runners/local/run-local-example.sh`（见该目录 README）。

`run-local` 的 `prepare_local_run`：项目外新建 0700 工作目录 → 初始化账本 →
生成 bundle → HMAC 证明 → 构造注入 env → **仅**把 env 交给 `aegis.py run`
子进程；子进程输出经 `redact_secrets` 脱敏；stdout/stderr 只打印
presence 级摘要（`secret_source: env|ephemeral-dev`），并始终打印
`DEVELOPMENT-VERIFICATION ONLY` 横幅。未提供 secret 时在内存中生成一次性
dev secret（不落盘、不打印）。

**限制**：同一 OS 用户拥有全部材料 ⇒ 隔离是建议性的；仅限开发验证。

## 5. 最小权限（Least Privilege）

- **CI 权限**：workflow/job 仅 `contents: read`；不申请 write/packages/
  id-token 等无关 scope（接 IdP/KMS 时按需单独加 `id-token: write`，§9）。
- **secret 作用域**：runner secret 只绑定受保护 environment，不放在
  repo/org 级；agent job 无 environment ⇒ 拿不到。
- **人工门禁**：受保护环境启用 Required reviewers。
- **文件权限**：受保护目录 0700、bundle/账本文件 0600，属主 = 可信 uid；
  runner 初始化时显式检查并收紧（`_check_dir` / `init_protected_ledger` /
  `write_protected_bundle`），group/world-writable 或属主不符 ⇒ 拒绝。
- **引擎输入最小化**：gate 步骤只拿到 attested bundle + attestation +
  secret + 公共工件；不挂载 agent 可写路径作为信任来源。
- **本地**：dev-only；工作目录在项目外；不用于生产审批。

## 6. Agent vs Runner 步骤隔离（契约）

| 维度 | Agent 步骤 | Trusted Runner / Gate 步骤 |
|---|---|---|
| 运行内容 | agent 代码（不可信） | 确定性 runner CLI + 引擎 |
| secret 可见性 | 无（job 无 environment/secrets 表达式） | runner secret 仅此可见 |
| 私钥 | 永不可见 | 永不可见（私钥只在 Issuer） |
| 可写信任材料 | 否（项目内文件被引擎拒绝） | 受保护目录（项目外，权限+属主检查） |
| 跨边界传递 | 公共工件（changed-files/diff/approval.json*） | 同左 |

\* `approval.json` 含签名但**不含私钥**；其权威来自 Issuer 签名 + 账本消费，
不来自传输通道。

不可伪造性论证：runner 身份 = HMAC(bundle, secret)。agent 拿不到 secret
（作用域隔离）⇒ 无法为篡改后的 bundle 生成有效 attestation；即便 agent
写入项目内"信任文件"，引擎也拒绝（in-project / 无 attestation）。
本地 dev 场景例外已明示（§4）。

## 7. Secret 泄漏防护

1. **私钥永不进 runner/agent**：runner 只接收公钥（`generate_bundle` 契约）；
   签发能力（`issue_signed_approval`）属于独立 Issuer。
2. **secret 不进 argv**：CLI 只从 `--secret-env` 指定的环境变量读取
   （argv 对其他进程可见）；`attest`/`run-local` 均如此。
3. **secret 不进输出**：`diagnose` 只报告 presence；`run-local` 摘要只含
   `secret_source`；子进程 stdout/stderr 经 `redact_secrets` 替换为
   `[REDACTED]`（防御纵深）。
4. **诊断最终兜底**：`diagnose` 对报告所有字符串叶子按受保护值脱敏。
5. **CI 掩码**：GitHub 对注册 secret 自动日志掩码；secret 不写入 artifact、
   output 或跨 job 传递。
6. **半写入清理**：bundle 写入失败时删除半成品文件，不留可被篡改的残片。

## 8. 受保护存储检查（fail-closed）

`init_protected_ledger` / `write_protected_bundle` / `prepare_local_run`
在创建任何东西**之前**检查：

| 检查 | 违反后果（错误码） |
|---|---|
| 路径在项目工作区内 | `LEDGER_IN_PROJECT` / `BUNDLE_IN_PROJECT` / `WORKDIR_IN_PROJECT` |
| 目录 group/world-writable | `LEDGER_PERMISSION` / `BUNDLE_PERMISSION` |
| 目录属主 ≠ 可信 uid | `LEDGER_OWNER` / `BUNDLE_OWNER` |
| 已存在文件属主/权限不符 | `LEDGER_OWNER` / `LEDGER_PERMISSION` / `BUNDLE_*` |
| 账本不可用（引擎判定） | `LEDGER_UNAVAILABLE` |

可信 uid 默认当前 euid（`--owner-uid` 可显式指定）。引擎侧对 file 源另有
独立复核（`AEGIS_TRUST_OWNER_UID`，默认 0）——runner 检查与引擎检查互为
纵深，任一失败即拒绝。CLI 将上述错误映射为 exit 2。

## 9. 外部 IdP / KMS 接入（当前 UNCONNECTED — 显式部署步骤）

WP-05 代码**不发起任何外部 IdP/KMS 调用**；以下为接入部署步骤。
接入点都在 Issuer/Runner 侧，**引擎验证逻辑不变**（签名 + HMAC + 账本）。

### 9.1 审批人身份接 IdP（OIDC）

1. 在 IdP（如企业 OIDC Provider）注册 Approval Issuer 为机密客户端，
   获取 client_id/凭证（存 Issuer 侧受保护存储）。
2. 定义映射：IdP `groups`/`roles` claim → 允许审批的 principal 集合；
   审批人 `sub` → `ApprovalRecord.approver_principal`。
3. Issuer 签发前验证人类 OIDC `id_token`（签名、`aud`、`exp`、`auth_time`、
   `amr` 含 MFA），确认其属于审批组，再用 Ed25519 私钥签发审批。
4. 将对应**公钥**发布到受保护环境变量 `AEGIS_TRUST_APPROVER_PUBLIC_KEYS`
   （§3.2）；以 `key_id` 支持轮换；吊销走 bundle `revoked_approval_ids`
   与账本 `revoke`。
5. 引擎侧零改动：仍按现有 F1/F2 验证。

### 9.2 runner secret 接 KMS / Secret Manager

1. 在 KMS（AWS KMS / GCP KMS / Vault transit 等）创建密钥，启用审计。
2. 将 runner secret 存为 KMS 密文或 Vault secret（版本化、访问策略最小化）。
3. 为受保护 runner job 配置**工作负载身份**（如 GitHub OIDC federation：
   job 级 `permissions: id-token: write`，云侧信任策略限定
   repo + environment `aegis-trusted`），避免长期静态云密钥。
4. trusted-gate job 启动时用工作负载身份向 KMS/Vault 换取 secret，
   注入本 job 环境 `AEGIS_TRUST_RUNNER_SECRET`（**绝不**注入 agent job）。
5. 轮换：KMS 侧新版本 → 更新环境 secret → 下一次 run 自动使用新 HMAC 密钥
   （旧 attestation 随之失效，符合 fail-closed）。
6. （未来扩展，非 WP-05）以 KMS MAC 替代本地 HMAC 需引擎侧新增验证路径，
   须另立卡片评审；当前保持 `compute_attestation` 单一实现。

### 9.3 账本持久化（多 runner 场景）

当前为受保护 SQLite（单机/单 job 原子消费）。多 runner 共享审批池时：
将账本置于受保护共享卷（权限+属主检查不变），或另立卡片迁移到中心化
账本服务；**不得**退回项目内 JSON 存储（引擎已拒绝）。

## 10. 诊断与排障

```bash
python3 scripts/aegis-trusted-runner.py diagnose --project-root /path/to/project
```

输出 JSON（绝不含 secret/私钥）：`trust_context.{ok,provenance,reason,
source_identity,trusted_run_id,approver_key_ids,ledger_path}`、
`runner_secret.present`、`attestation.present`、provider 文件
`{mode,owner_uid,inside_project,group_or_world_writable}`、账本
`{exists,available,provenance,dir.writable,...}`、`warnings`。
诊断是只读报告（exit 0）；门禁裁决以引擎为准。

| reason / provenance | 含义 | 处置 |
|---|---|---|
| `absent` | 无 provider 注入 | 检查 trusted job 是否运行、env 是否注入 |
| `attestation-missing` | 有 bundle 无 secret/attestation | 检查 secret 作用域与 attest 步骤 |
| `attestation-invalid` | HMAC 不匹配（bundle 被篡改或 secret 错） | 重新 attest；核对 secret 版本 |
| `source-unidentified` | source_identity/trusted_run_id 为空 | gen-bundle 必填两字段 |
| `in-project-rejected` | 账本/bundle 在项目内 | 移到项目外受保护目录 |

CLI 退出码：`0` 成功 · `1` 用法/输入错误 · `2` 信任设置被拒（fail-closed）·
`run-local` 透传引擎码（`0` PASS/REVIEW · `2` FAIL · `3` BLOCKED ·
`4` 需要审批未满足）。

## 11. 验证

```bash
cd .aegis
python3 -m unittest tests.test_wp05_trusted_runner     # WP-05 专项
python3 -m unittest tests.test_wp05_workflow_security  # WP-05 工作流安全边界（FINAL）
python3 -m unittest discover -s tests -t .             # 全量 canonical（须保持绿）
```

> **远程 CI 验证状态**：真实 GitHub Actions **尚未运行**。本轮仅完成本地安全验证
> （工作流静态边界检查 + 守卫脚本真实子进程 + 缺失 Runner HIGH/CRITICAL BLOCKED
> 真实引擎子进程）。**不得宣称已完成远程 CI 验证**；远程首跑须由管理员完成 §3.2
> 配置后另行验收。

专项测试覆盖：bundle→attestation 往返（`load_trust_context ok=True`）、
篡改 bundle/secret ⇒ `ok=False`、项目内 provider 拒绝、group/world-writable
与错误属主拒绝、Trust Context 缺失 ⇒ HIGH/CRITICAL BLOCKED（真实 fixture
项目 + 引擎子进程）、diagnose 不泄漏 secret/私钥、受保护账本权限+属主检查、
本地 runner 端到端 attested env、CLI 真实子进程（gen-bundle/attest/
init-ledger/diagnose/run-local）。

## WP-13 WP-05 — Trusted Workflow 收敛与 Fork 处置

- **单一权威**：`.github/workflows/aegis-trusted-gate.yml` = 仓库**部署版**；
  `.aegis/runners/github-actions/aegis-trusted-approval.yml` = 可复用**部署模板**。
  两者关键安全不变量（workflow_run 触发、Trusted Core checkout、显式 `--config`、
  dual-root source/runtime 隔离、不执行 PR 源内脚本）由
  `TestWP05WorkflowConvergence` 一致性测试保证。
- **部署版加固**：显式 `--config .aegis/aegis-project.yaml`（不依赖仓库根默认配置）；
  要求**恰好一个**关联 PR（多 PR/空 PR → fail-closed）；base repo id 必须等于可信事件 repo；
  fork PR（head repo ≠ base repo）→ 显式 `FORK_PR_UNSUPPORTED` fail-closed 并披露；
  API head SHA 必须等于 `workflow_run.head_sha`（陈旧/伪造事件 → fail-closed）。
- 仍保持：`workflow_run` 默认分支权威；不执行 PR 提供的治理脚本；不改 main。
- **未验证**：远程 GitHub Actions 仍未运行（workflow_run 需文件在默认分支，需管理员合并，
  OB-23）；Fork PR 暂不支持（显式 BLOCKED，OB-26）。
