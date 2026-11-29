# AEGIS v1.1.0 — FINAL TRUST BOUNDARY HARDENING 交付报告（F1 / F2 / F3）

> 基线：`6e96a6734d4316f9eecb3783024205e73773c3d8`（R1-B TRUST ROOT CLOSURE）
> 分支：`feature/aegis-v1.1-workflow-readiness` · 远端：`github`=yuge-demo/aegis
> 执行模式：Batch Fix，一次性完成 F1/F2/F3。最终由 ChatGPT 独立验收。
> 目标：真正关闭人工审批信任链中的**信任来源替换**、**并发重放**、**变更摘要遗漏**。

## 0. 提交与回归总览

| # | SHA | 范围 |
|---|---|---|
| F1 | `ac953619d629ae999ef115b795ad157309f05178` | 可信 Runner 注入的 attested Trust Provider 边界（+ F2 SQLite substrate，共享 trust-boundary 模块）+ run 接线 + 夹具 + F1 攻击测试 13 |
| F2 | `21a1ae8f9ba12ecf63ae141feaf9cb4263f8b4cb` | 跨进程原子消费证明套件（真实多进程）14 |
| F3 | `788885c68716b0341f7c29d06f784c52d428041f` | 内容绑定 change_digest + 一致性快照 + F3 测试 12 |
| 集成 | `675c9c04d8fd088e7c5d0b296735ef2a1816899f` | F1+F2+F3 完整审批链组合测试 7 |
| docs | （最终 HEAD） | ADR-0013 / known-gaps / backlog / commit-list / 本报告 / development-trace |

- **完整 canonical 回归：`1486 OK (skipped=6)`，144.382s，exit 0**（基线 1441，**+45，无删减**）。
  命令：`python3 -m unittest discover -s tests -t .`（workdir `.aegis`，项目 python3 3.10.5 + PyYAML）。
- **ad-hoc 真实 CLI/Hook + Core 攻击模拟：`10/10 PASS`，`HERMES_VERIFY_R1R5_REAL=PASS`，exit 0**。
- 未修改 main；未移动 `aegis-v1.0.0` Tag；未合并；未创建 Release；未碰 `.aegis/.aegis/`；未改其他会话未提交文件。

## 1. F1 — 可信信任根与账本来源不可被 Agent 替换

### 实现（`core/engine/approval_trust.py`）
权威信任源 = 受信任 Runner 注入的 **attested TrustContext**，而非项目配置或 Agent 普通环境变量：
- `compute_attestation(bundle, secret)` = `HMAC-SHA256(secret, canonical_json(bundle))`。
- `load_trust_context(env, project_root)` 校验链（任一不满足 → `ok=False` fail-closed）：
  1. 存在 provider 来源（`AEGIS_TRUST_PROVIDER` 内联 / `AEGIS_TRUST_PROVIDER_FILE` 文件）；
  2. 存在受保护 runner secret（`AEGIS_TRUST_RUNNER_SECRET`）+ attestation（`AEGIS_TRUST_PROVIDER_ATTESTATION`）；
  3. 文件来源：路径**项目外**、**非 group/world 可写**、**owner uid == 可信 uid**（`AEGIS_TRUST_OWNER_UID`，默认 0）；
  4. `hmac.compare_digest` 重算 attestation 必须匹配（常量时间比较）；
  5. `source_identity` / `trusted_run_id` 非空；公钥集合合法。
- **账本引用取自 attested bundle 的 `ledger_path`**（非独立 Agent 可设变量）→ Agent 无法把账本指向自控存储。
- `run_governance` 改用 `load_trust_context`；`TrustRoot(ctx.keys, ctx.provenance, ctx.ok, ctx.revoked)`；
  `ApprovalLedger(ctx.ledger_path, project_root)`。缺失/不可验 → HIGH/CRITICAL BLOCKED。
- 私钥**不**进入 AEGIS（引擎只持公钥 + 校验 attestation）。

### 来源验证报告（必须测试 10 项 → 全覆盖，`test_f1_trust_provider.py` 13 例）
| 攻击 | 结果 | 证据 |
|---|---|---|
| Agent 替换项目公钥 | BLOCKED | 项目 yaml 仅声明，无 attested 注入 → `ok=False`（`test_agent_replaces_project_pubkey_not_authority`） |
| Agent 伪造 inline trust root | BLOCKED | 受保护 secret 不变，篡改 bundle → `attestation-invalid`（`test_forged_inline_root_cannot_forge_attestation`） |
| Agent 替换 trust root file 路径 | BLOCKED | 项目内路径 → `in-project-rejected`（`test_in_project_provider_file_rejected`） |
| Agent 指向自控外部账本 | BLOCKED | 改 `ledger_path` 不重算 attestation → `attestation-invalid`（`test_swapped_ledger_reference_breaks_attestation` / `test_agent_cannot_attest_own_ledger`） |
| 信任根路径位于项目内部 | BLOCKED | `in-project-rejected` |
| 账本路径位于项目内部 | BLOCKED | `ApprovalLedger` `in-project-rejected`（`test_ledger_reference_inside_project_rejected_at_ledger`） |
| 文件权限不符合策略 | BLOCKED | group/world 可写 → `permission-rejected`（`test_world_writable_file_permission_rejected`） |
| 信任来源缺失 | BLOCKED | `absent`（`test_trust_source_missing_blocks`） |
| Runner 无法证明信任来源 | BLOCKED | 缺 attestation → `attestation-missing`；owner 不符 → `owner-rejected`；source 空 → `source-unidentified` |
| 正常受信任 Runner 注入 | OK | `ok=True`，keys/source/run_id/ledger_path 齐全（`test_normal_trusted_runner_injection_ok` / `test_protected_file_source_ok`） |

### 信任边界假设（诚实披露）
attestation 的强度依赖 **runner secret 受平台保护**（CI protected variable / root-owned 受保护文件），
Agent 步骤不可读取/覆盖该 secret。引擎职责是**校验 attestation + 来源约束并 fail-closed**。
普通本地 CLI 无受信任注入 → `absent` → HIGH/CRITICAL BLOCKED（已测）。
「Agent 完全拥有 Runner 环境（含 secret）」等价于「Agent 拥有受信任 Runner」，超出威胁模型（Runner 按定义可信）；
生产须由 CI 平台/受保护文件保证 secret 不可被 Agent 覆盖（见 known-gaps M1 / OB-21）。

## 2. F2 — 审批账本跨进程原子消费

### 实现（`ApprovalLedger`，SQLite）
- `sqlite3.connect(timeout=30)` + `PRAGMA journal_mode=WAL`；表 `consumed(approval_id PRIMARY KEY, nonce, …)`、
  `nonces(nonce PRIMARY KEY)`、`revoked(approval_id PRIMARY KEY)`、`audit(…)`。
- `consume()`：单事务 `BEGIN IMMEDIATE` → 先查撤销 → 查 approval_id 已消费 → 查 nonce 已用 →
  INSERT consumed/nonces/audit → `COMMIT`；`IntegrityError`/`DatabaseError` → `ROLLBACK` + `LedgerError`（fail-closed）。
- 初始化探针 `BEGIN IMMEDIATE; ROLLBACK` 验证可写；corrupt/read-only/unwritable/in-project → `available=False`。
- 撤销优先于消费；审计行保留；项目内普通 DB 拒绝。

### 并发测试原始结果（真实独立进程，subprocess，非线程）
`test_f2_ledger_atomic.py`（14 例）+ ad-hoc 5 进程竞争：
- 2 进程同 approval_id：`['OK','ERR']` → **恰 1 成功**。
- 6 进程同凭证：`OK×1, ERR×5`。
- 4 进程同 nonce 不同 approval_id：`OK×1, ERR×3`。
- ad-hoc 5 进程同凭证原始 stdout：`['ERR','ERR','ERR','OK','ERR']` / `['OK','ERR','ERR','ERR','ERR']`（运行间胜者位置随机，恒 1 个 OK）。
- 崩溃事务回滚：子进程 INSERT 后 `os._exit(1)`（未 COMMIT）→ 新连接 `is_consumed=False`，凭证仍可消费（无部分消费残留）。
- 撤销后消费 → `LedgerError`；消费后再用 → `LedgerError`；多次启动（新连接）仍识别已消费。
- corrupt DB → `available=False, provenance=corrupt`；read-only DB → `available=False`；写失败 → `LedgerError`；项目内 → `in-project-rejected`。

## 3. F3 — 真实变更摘要包含未跟踪文件内容

### 实现（`core/engine/risk.py`）
- `resolve_change_evidence` 用 `git status --porcelain -uall`（展开未跟踪目录为逐文件）建 status_map；
  `_snapshot_manifest` 对每个有效文件计 `path + status + mode(oct) + sha256(真实字节)`；
  删除→`deleted`、缺失→`absent`、不可读→`unreadable`（置 unreadable，不静默跳过）、目录→聚合内容哈希。
- 读前/读后 `stat(st_size, st_mtime_ns)` 比对 + 采集后**重采 git status** 比对 → 任一漂移 `unstable`。
- `uncertain = unstable or unreadable`；`change_evidence_digest` payload 纳入排序 manifest（`chg1:` + sha256(canonical_json)）。
- Git 失败 → `no-trusted-baseline` / `git-status-failed`（uncertain，绝不出可信 LOW）；引擎产物（assessments/evidence）排除。

### 真实变更摘要验证报告（必须测试 12 项 → 全覆盖，`test_f3_change_snapshot.py`）
新建/已暂存/未暂存内容变化、删除、重命名、文件模式变化、二进制内容变化 → digest **均改变**；
不可读文件 → `uncertain` + `sha256=unreadable`；采集期间变化（mock 重采漂移）→ `uncertain/unstable`；
Git 失败（非 git 目录）→ `uncertain/no-trusted-baseline`；引擎产物不污染（含/不含 assessments digest 相等）；
相同文件集重复计算 digest 稳定。
- 回归修复：未跟踪**目录**（如 `.aegis/governance/`）原被 `read_bytes` 误判 unreadable→HIGH；
  改 `-uall` 展开 + 目录聚合分支后，benign LOW 用例恢复（`test_low_benign_autonomous` 绿）。

## 4. 集成（F1+F2+F3 组合，`test_f123_integration.py` 7 例）
真实 Git 采集 → change_digest → 外部人工签发 → Trust Provider 校验 → Ed25519 验签 → SQLite 原子消费 → Gate：
- 正链：HIGH `approval_satisfied=True`；二次再用 → `APPROVAL_ALREADY_CONSUMED`。
- 断链均 BLOCKED：伪造 provider / 缺 provider → `APPROVAL_TRUST_ROOT_UNAVAILABLE`；
  错 digest → `APPROVAL_CHANGE_MISMATCH`；坏签名 → `APPROVAL_SIGNATURE_INVALID`；项目内账本 → `APPROVAL_LEDGER_UNAVAILABLE`。
- Gate 已消费凭证在**独立进程**重放 → `ERR`（跨进程防重放）。

## 5. 真实 CLI / pre-commit Hook（ad-hoc，项目 python3 子进程）
- CLI HIGH 无审批 → **exit 4** + `REQUIRED_NOT_SATISFIED`。
- CLI HIGH 有效绑定审批（--json）→ `risk_tier=HIGH, approval_satisfied=True`。
- CLI LOW benign（--json）→ `risk_tier=LOW, approval_required=False`。
- 真实 pre-commit Hook（喂暂存 HIGH，传播退出码）→ **exit 4** + `APPROVAL_MISSING`。
- 注：observe 未采纳域的 overall gate 为 UNKNOWN（exit 3，R3 采纳语义，非本批缺陷）；
  安全关键的 HIGH 阻断 exit 4 与审批满足判定均真实验证。

## 6. 边界与未接入（诚实，沿用 OB-18/19/20）
密码学验证 / attestation 校验 / SQLite 原子消费 / 内容绑定 digest **已实现并真实测试**。
人类身份认证、外部审批服务、KMS/OS-keychain 信任根、生产级高可用账本**未接入**；
runner secret 的平台级保护依赖 CI/受保护文件部署（OB-21）。期间相关 HIGH/CRITICAL 保持 BLOCKED。
GitHub 服务端强制 / 远程 CI 运行证据仍待 Admin 授权 / 推送后采集（OB-15/16）；本轮未改服务端设置。