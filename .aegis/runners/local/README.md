# Local Trusted Runner（仅开发验证 / DEV-ONLY）

> ⚠️ **DEVELOPMENT-VERIFICATION ONLY — 不是生产可信审批端点。**
> 本地开发机上，同一个 OS 用户同时持有 runner secret、trust bundle 与 agent
> 进程，步骤隔离只是"建议性"的：任何本地进程理论上都能读到 secret。
> 生产环境的信任必须来自受保护的 CI 环境（见 `runners/github-actions/`）
> 或外部审批服务。完整说明见 `docs/trusted-runner-manual.md`。

本目录提供 AEGIS WP-05 的本地可信运行示例，用于在开发机上**验证**
HIGH/CRITICAL 审批链路（F1 信任注入 + F2 防重放账本）是否按预期工作。

## 文件

| 文件 | 说明 |
|---|---|
| `run-local-example.sh` | 示例脚本：读取环境变量中的审批人**公钥**，调用 `aegis-trusted-runner.py run-local` |
| `../../scripts/aegis-trusted-runner.py` | CLI：`gen-bundle` / `attest` / `init-ledger` / `diagnose` / `run-local` |

## 快速开始

```bash
# 1) 审批人公钥（来自你的 Approval Issuer / IdP；绝不能是私钥种子）
export AEGIS_TRUST_KEY_ID="lead-ed25519-1"
export AEGIS_TRUST_APPROVER_PUB="<64-hex Ed25519 公钥>"

# 2) （可选）runner secret：从受保护来源放入环境变量。
#    未设置时 run-local 会在内存中生成一次性 dev secret（不落盘、不打印）。
#    注意：secret 永远不作为命令行参数传递。

# 3) 运行（PROJECT_ROOT 缺省为本仓库根目录）
./run-local-example.sh /path/to/project -- --tier HIGH --changed-files files.txt
```

`run-local` 会：

1. 在**项目外**新建受保护工作目录（默认 OS 临时目录，0700、属主校验）；
2. 初始化受保护 SQLite 消费账本（`ApprovalLedger`，目录权限 + 属主检查）；
3. 生成仅含**公钥**的 trust bundle（0600，项目外）；
4. 用 `compute_attestation` 计算 HMAC-SHA256 证明；
5. 仅把**证明后的注入 env** 交给确定性的 `aegis.py run` 子进程（引擎），
   并对子进程输出做 secret 脱敏；
6. 透传引擎退出码（0 PASS/REVIEW · 2 FAIL · 3 BLOCKED · 4 需要审批未满足）。

## 边界与限制（务必阅读）

- **dev-only**：本地运行不能作为生产审批依据；HIGH/CRITICAL 的真实审批必须
  由独立 Approval Issuer 签发（私钥永不进入 runner/agent），并在受保护 CI
  环境中消费。
- **普通项目环境变量不是信任来源**：引擎只接受通过 HMAC 证明的注入
  （`load_trust_context` fail-closed）；项目内文件会被直接拒绝。
- **受保护存储检查**：路径必须在项目外、目录/文件不得 group/world-writable、
  属主必须等于可信 uid（默认当前 euid），任一违反即拒绝（exit 2）。
- **secret 卫生**：CLI 不接受 secret 命令行参数；`diagnose` 只报告
  presence/provenance/reason/权限/属主，绝不回显 secret。

## 诊断

```bash
python3 ../../scripts/aegis-trusted-runner.py diagnose --project-root /path/to/project
```

输出 JSON：`trust_context.ok/provenance/reason`、provider 文件权限与属主、
账本可写性、secret/attestation 仅 presence 标志。详见手册 §诊断。
