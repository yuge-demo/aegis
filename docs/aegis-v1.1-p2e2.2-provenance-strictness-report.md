# AEGIS v1.1 — P2-E.2.2 历史来源严格性加固报告

> Historical Provenance Strictness（BL-06 / BL-07 / BL-08 + AD-09 / AD-10）

| 项 | 值 |
|---|---|
| 批次 | P2-E.2.2（BL-06 当前 Checker Version · BL-07 历史 Profile 覆盖 · BL-08 Digest 连续性） |
| Base Commit | `a10d30752dd533a9ce64edea717d0dc6eaa79ee8` |
| 分支 | `feature/aegis-v1.1-project-aware-governance` |
| 风险档 | MEDIUM |
| 最终 HEAD | `1592c45778d468de6303f81c0e233ff52b2e249c` |
| 架构决策 | AD-09（Digest 双缺失兼容）· AD-10（CLI 本地确定性 Digest） |
| 执行模式 | 单批次独立验证、独立提交 |
| 日期 | 2026-11-28 |

---

## 1. 执行前检查（已通过）

- HEAD/branch：起始 HEAD = `a10d307`，分支 `feature/aegis-v1.1-project-aware-governance`。
- `main` = `668b296f2481a1de325319a523125721aaa2cf1e`（未动）；Tag 仅 `aegis-v1.0.0`（未动）。
- upstream 差异：起始 `0 20`（未推送）。
- 保留未跟踪项（全程未触碰）：`.aegis/.aegis/`、`docs/aegis-v1.1-p2e-gate1-baseline-assessment.md`、`docs/aegis-v1.1-batch-a-baseline-hardening-report.md`。
- Batch A 五提交（`6b24eff`→`e1f365e`→`9a4ff88`→`6e85125`→`a10d307`）完整保留，未修改。
- 源冲突已先报告并由用户拍板 AD-09 / AD-10（治理技能锁定的「Digest 双缺失保持 happy-path RESOLVED」与本卡 BL-08 严格性冲突 → AD-09 调和；CLI 当前侧 digest 来源 → AD-10 本地计算）。

## 2. 提交（单项独立 Commit，parent 关系已核验）

```
a10d307 (base)
  └─ 1592c45  fix(aegis): require complete historical provenance   (P2-E.2.2)
```

- Parent = `a10d307`（**未 amend**）；未修改 main；未推送（upstream `0 21`）；未合并；未创建 Tag。
- 改动恰为 5 个在范围内文件（`git show --numstat`）：

| 文件 | +/− | 性质 |
|---|---|---|
| `core/baseline/provenance.py` | +190 / −0 | 新增（AD-10 计算 + AD-09 seal） |
| `core/baseline/lifecycle.py` | +67 / −26 | `_resolved_guard` BL-06/07/08 加固 |
| `core/baseline/__init__.py` | +8 / −1 | 导出 5 个 provenance API |
| `scripts/baseline-check.py` | +11 / −3 | AD-10 接线（计算并传入当前 digest） |
| `tests/test_baseline_lifecycle.py` | +311 / −1 | A5 fixture 升级 + 33 新测试 |

`py_compile`（5 文件）OK；`git diff --check HEAD~1 HEAD` OK。

---

## 3. BL-06 — 当前 Checker Version 必须有效

- **修复前**：`_resolved_guard` 仅校验历史侧 `checker_versions`；当前版本缺失 / None / 空串 / 类型错误未被独立拦截（仅 freshness 间接标记）。
- **修复后**（Core 独立守卫，`lifecycle.py:206-215`）：当前 `checker_version` 缺失 / None → `CURRENT_CHECKER_VERSION_UNKNOWN`；非字符串 / 空白串 → `CHECKER_VERSION_INVALID`。即便 freshness `complete=True`，Core 仍独立阻断（纵深防御，满足「不能只在 CLI 层保护」）。
- 历史↔当前版本一致性（`CHECKER_VERSION_CHANGED`）保留。

## 4. BL-07 — 历史 Profile 覆盖必须可证明

- **修复前**：`if sf.profile is not None and base_prov.profiles and ...` —— 空 tuple 短路放行（空列表被当作全覆盖）。
- **修复后**（`lifecycle.py:225-231`）：历史 `profiles` 缺失 / 空 / 非 tuple/list / 含非字符串元素 → `BASELINE_PROFILE_COVERAGE_UNKNOWN`；目标 Profile 不在历史范围 → `HISTORICAL_PROFILE_NOT_COVERED`。**禁止把空列表解释为全覆盖**。当前 Profile 覆盖空 → `PROFILE_NOT_COVERED`（保留）。

## 5. BL-08 + AD-09 — Digest 连续性与 Legacy Compatibility Path

- **修复前**：config / ruleset / artifact 三段均「baseline 记录了才校验」，单方缺失不阻断。
- **修复后**（`_prov_format_ok` + `_digest_continuity`，`lifecycle.py:113-139`；守卫调用 `lifecycle.py:235+`），逐维度（config / ruleset / artifact）：
  - **双方均缺失** → Legacy Compatibility Path（`lifecycle.py:130`）：**非自动成功**，继续执行 Checker Version / Module / Profile / Execution Status / Finding Identity 等全部其余守卫。
  - **历史缺失、当前存在** → `HISTORICAL_PROVENANCE_INCOMPLETE`（`lifecycle.py:132`）。
  - **历史存在、当前缺失** → `CURRENT_PROVENANCE_INCOMPLETE`（+ 既有 `*_DIGEST_UNVERIFIED` 向后兼容，`lifecycle.py:134`）。
  - **格式错误**（非字符串 / 空白）→ `PROVENANCE_INVALID`（`lifecycle.py:136`）。
  - **不一致** → `CONFIG_DIGEST_CHANGED` / `RULESET_DIGEST_CHANGED` / `ARTIFACT_DIGEST_CHANGED`（保留既有 reason）。
- **格式校验口径**（读盘依据）：Core 连续性「格式有效」= 非空字符串（`_prov_format_ok`），兼容 A2 既有测试使用的 `"cfg-A"` / `"rs-A"` 占位 digest；严格 `^[0-9a-f]{64}$` 仅用于**新 Baseline 创建**（`seal_new_baseline`）。
- **旧 Baseline 只读**：不自动补算、不自动修改（ad-hoc / 单测断言 `metadata.config_digest` / `ruleset_digest` / `artifact_digests` 比较前后不变）。旧格式迁移留 P2-E.3。

## 6. AD-10 — CLI 本地确定性 Digest（`core/baseline/provenance.py`）

- `config_digest_payload(cfg)`（`:70`）→ `compute_config_digest(cfg)`（`:113`）：经 `core.loader` 验证的 `ProjectConfig`，抽取影响治理行为的字段（modules / governance / technology / build 等），路径**项目相对化**（`_rel`，`:59`），`canonical_json`（NFC + sorted keys + 紧凑分隔符，复用 `finding.identity`，EQ-05 单一规范化归属）后 SHA-256。
- `ruleset_files(profiles, aegis_dir)`（`:122`）→ `compute_ruleset_digest(...)`（`:142`）：当前启用规则定义文件（`_RULESET_ALWAYS` governance 三件 + standards/policies + 按 `applicable_profiles` 推导的 profile），按**项目相对路径排序**，规范化内容后 SHA-256。
- **四禁**：不猜测 cwd（`aegis_dir` 由脚本自身位置推导）、不用机器绝对路径（payload 全相对）、不用时间戳、不用临时文件（仅读取既有文件）。
- **确定性 / 敏感性**：相同配置与规则 → 相同 digest；配置（module/profile）或规则内容实质变化 → digest 变化（单测 + ad-hoc 实证）。
- `seal_new_baseline(...)`（`:161`，AD-09）：新正式 Baseline 必须含完整且格式合法（64-hex / `aart1:`）的三类 digest，否则拒绝创建并返回结构化 issues；旧 Baseline 不经此路径。
- **CLI 接线**（`baseline-check.py:278-286`）：`cur_cfg_digest = getattr(bundle,"config_digest",None) or B.compute_config_digest(cfg)`；ruleset 同理 —— **P2-F 落地后经验证的 ScanManifest digest 优先**，当前本地计算兜底。导出见 `__init__.py`（5 个 API）。

---

## 7. 测试（132 项全保留，零删除零弱化）

### 7.1 新增 33 项

- `ProvenanceStrictnessTests`（25 项）：BL-06 当前版本缺失/None/类型错误/空白（4）；BL-07 历史 Profile 缺失/空/类型错误/不覆盖/当前空（5）；BL-08+AD-09 三维度双缺失 Legacy、全缺失 Legacy、Legacy 不绕过其余守卫、历史缺/当前缺、格式错误/空白、三维度不一致、全完整 RESOLVED、Mapper 不完整其余 RESOLVED（带 digest）、旧 Baseline 不补算、Core 直调不可绕过（16）。覆盖任务卡 §7 全 17 项。
- `LocalDigestTests`（8 项）：新 Baseline 缺 digest 拒绝 / 格式错误拒绝 / 完整可 seal（AD-09 test 6）；config digest 确定性、ruleset digest 确定性、config 变化致变、ruleset 变化致变（AD-10 test 7-10）；payload 无绝对路径。

### 7.2 兼容性处理

- **A5 CLI fixture 升级而非改断言**：AD-10 使 CLI 恒产生当前 digest，故 `PartialCheckerCliTests._mixed_baseline` 升级为完整 provenance（计算 config/ruleset + 逐 checker artifact digest）；**所有断言一字未动**。
- **Core happy-path 无需改 fixture**：AD-09 保留双缺失 Legacy 路径，Core 层无 digest 的 RESOLVED 旧测试自然兼容。
- 唯一一处旧测试调整即上述 fixture（+13 行），其余 132 项测试方法体零改动。

## 8. 回归汇总

### 8.1 Canonical（项目 python3 = 3.10.5 + PyYAML）

| 套件 | 模块 | 计数 | 结果 |
|---|---|---|---|
| Baseline 全量 | `tests.test_baseline_lifecycle` | **165**（132 旧 + 33 新） | OK |
| Finding Normalizer | `tests.test_finding_normalizer` | **117** | OK (skipped=6) |
| Architecture | `tests.test_arch_check` | **48** | OK |
| Mapper | `tests.test_mapper_check` | **103** | OK |
| Health | `tests.test_health_check` | **72** | OK |
| Asset | `tests.test_asset_check` | **138** | OK |
| Config | `tests.test_project_config` | **80** | OK |
| **全量 discover** | `discover -s tests -t .` | **723** | **OK (skipped=6)** |

723 = 690（Batch A 基线）+ 33（本批次新增），计数吻合。

### 8.2 Ad-hoc（独立真实子进程，项目 python3）

- 独立脚本 `hermes-verify-p2e22.py`（非 unittest runner，复用 fixture 但独立断言 + 真实 `baseline-check.py compare` CLI 子进程）：**13/13 PASS，`HERMES_VERIFY_BASELINE_LIFECYCLE=PASS`，exit 0**。覆盖 BL-06 当前版本 None/类型错误、BL-07 历史 Profile 空、AD-09 双缺失 Legacy/当前缺/历史缺、AD-10 config 确定性+变化敏感/ruleset 确定性、AD-09 seal 拒绝/接受、CLI 完整 provenance RESOLVED exit0、CLI 旧 Baseline finding 级 NOT_COMPARABLE 入 unresolved_scope。脚本验证后已清理。
- 调试记录：CLI 旧 Baseline 场景首跑断言 `exit==2` FAIL —— 实为既有 CLI 分级语义（`baseline-check.py:292` 退出码仅取决于 `fr.ok and not missues`，完整可信扫描下 NOT_COMPARABLE finding 退出 0 并入 `unresolved_scope`，本批次未改退出码逻辑）；BL-08 保证是 **finding 级** NOT_COMPARABLE（已满足）。修正断言为真实契约后 PASS。**非产品缺陷**。

### 8.3 NOT_VERIFIED / 环境性（非本批次回归）

- **Gate test**（`gate-check.py test`）：**9/10 PASS**，`S6_complexity_growth` FAIL(got BLOCKED)。`gate-check.py` 与四 Checker 在 `a10d307..HEAD` 零改动，S6 为既有条件，非本批次引入；§9 禁改 gate-check.py。
- **Gate CI**（`gate-check.py ci`）：OVERALL **BLOCKED**。gitleaks PASS；build/arch/baseline/asset/mapper FAIL、health BLOCKED —— 独立治理仓库无 npm/java 应用工程可扫，纯环境性，与 Batch A 报告逐项一致；非本批次回归。ephemeral CI 报告落在 gitignored `.aegis/state/ci/`。

## 9. 修改范围与 Git 纪律核验

- `a10d307..HEAD` 改动恰为 5 个在范围内文件（见 §2）。
- **未修改**：四 Checker、Finding Identity afid1、项目配置 Schema、`gate-check.py`、`.gitignore`、Hook/CI、37 条治理规则、正式 Baseline 数据、ScanManifest 结构。
- 单项独立 Commit，前缀与任务卡一致（`fix(aegis): require complete historical provenance`）；未 amend base、未改 main、未推送、未合并、未建 Tag。
- 工作树最终仅余三个保留未跟踪项：`.aegis/.aegis/`、`docs/aegis-v1.1-p2e-gate1-baseline-assessment.md`、`docs/aegis-v1.1-batch-a-baseline-hardening-report.md`（本报告亦为未跟踪交付文档）。

## 10. 遗留问题汇总

1. P2-F 落地后，CLI 应优先消费 ScanManifest 中经验证的 config/ruleset digest（接线已预留 `getattr(bundle,...) or compute_*`，当前本地计算兜底）—— 设计边界，非缺陷。
2. AD-10 ruleset 覆盖范围（`_RULESET_ALWAYS` + 按 `applicable_profiles` 推导）与 config 治理字段集合已由「变化致变」测试实证敏感，但完整字段穷举留待 P2-F 与编排层对齐。
3. Gate test S6 / Gate CI BLOCKED 为既有/环境性，非本批次回归，§9 禁改，留待独立评估。
4. 测试文件既有 Pyright `reportOptionalMemberAccess` 同型噪声（`load_config(...).config` Optional），新增处已加 `assert cfg is not None` 前置断言；165 测试全绿，非新增缺陷。
5. 旧格式 Baseline 迁移留 P2-E.3；本批次仅识别并阻断，不自动迁移/补算。

---

## 11. Development Trace（MEDIUM，内嵌）

```yaml
trace_id: "20261128-p2e2.2-provenance-strictness-hermes"
task_id: "p2e2.2-historical-provenance-strictness"
agent: "hermes"
risk_tier: "medium"
applied_rules:
  - rule_id: "EQ-05"
    effect: "digest 规范化复用 finding.identity.canonical_json 单一归属；连续性守卫单一落在 Core _resolved_guard，CLI 仅接线"
  - rule_id: "EQ-08"
    effect: "每条证据不足路径分类为 NOT_COMPARABLE + 结构化 reason（Tier 2 安全降级），绝不静默 RESOLVED"
  - rule_id: "EQ-09"
    effect: "132 旧测试全保留 + 33 新测试 + 723 canonical + 13/13 ad-hoc 真实子进程实证"
  - rule_id: "EQ-06"
    effect: "无文件删除；旧 Baseline 只读不补算（reverse-dependency 无涉）"
  - rule_id: "EQ-11"
    effect: "digest 防篡改连续性；新 Baseline 强制完整 digest；无凭据/秘密改动"
checked_passed:
  - "EQ-01 需求清晰（AD-09/AD-10 用户拍板）"
  - "EQ-04 provenance 命名真实能力（compute_config_digest/compute_ruleset_digest/seal_new_baseline）"
  - "ARCH-002/003 无新增跨模块耦合（provenance 仅依赖 core.loader/models/finding.identity）"
n_a_with_reason:
  EQ-07: "lifecycle.py 守卫增量未超阈值；provenance.py 190 行单一职责"
  EQ-10: "无持久化 schema 变更（ScanManifest/配置 Schema 未改）"
design_decisions:
  - "AD-09: 三类 digest 双缺失 → Legacy Compatibility Path（非自动成功，仍跑全部其余守卫）；单方缺失/格式错误/不一致 → NOT_COMPARABLE"
  - "AD-10: CLI 本地确定性计算 config/ruleset digest（项目相对路径、无 cwd/绝对路径/时间戳/临时文件）；P2-F 后 manifest 优先"
  - "Core 连续性格式判定 = 非空字符串（兼容 A2 占位 digest）；严格 64-hex 仅用于新 Baseline seal"
  - "A5 CLI fixture 升级为完整 provenance，断言一字未动（不删除/弱化旧测试）"
changed_files:
  - "core/baseline/provenance.py (+190, NEW)"
  - "core/baseline/lifecycle.py (+67/-26)"
  - "core/baseline/__init__.py (+8/-1)"
  - "scripts/baseline-check.py (+11/-3)"
  - "tests/test_baseline_lifecycle.py (+311/-1)"
verification_evidence:
  - check: "Baseline 专项"
    command: "python3 .aegis/tests/test_baseline_lifecycle.py"
    result: "Ran 165 tests, OK（132 旧 + 33 新）"
  - check: "全量 canonical"
    command: "python3 -m unittest discover -s tests -t ."
    result: "Ran 723 tests, OK (skipped=6)"
  - check: "ad-hoc 真实子进程"
    result: "13/13 PASS, HERMES_VERIFY_BASELINE_LIFECYCLE=PASS, exit 0（脚本已清理）"
  - check: "Gate 复核"
    result: "test 9/10（S6 既有 BLOCKED）；ci OVERALL BLOCKED（环境性，与 Batch A 一致）"
  - check: "Git 纪律"
    result: "parent=a10d307 未 amend；main=668b296 未动；无新 Tag；upstream 0 21 未推送"
exceptions: []
issues:
  - "P2-F 后 manifest digest 优先（接线已预留）"
  - "Gate S6 / CI BLOCKED 既有/环境性，禁改留待独立评估"
  - "旧格式迁移留 P2-E.3"
final_status: "PASS"
```

---

**全部完成，停止。等待独立验收。不进入 Batch B 或 P2-E.3。**
