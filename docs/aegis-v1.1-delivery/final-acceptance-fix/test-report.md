# 最终完整测试报告 — FINAL ACCEPTANCE FIX (R1–R5)

## 统一全量回归（canonical）

命令（裸命令，workdir=`<repo>/.aegis`，无管道）：

```
python3 -m unittest discover -s tests -t .
```

| 指标 | 值 |
|---|---|
| 总测试数 | **1366** |
| 通过 | **1360** |
| 失败 | **0** |
| 错误 | **0** |
| 跳过 | **6**（环境相关可选工具测试） |
| 耗时 | **104.014 s** |
| 退出码 | **0** |
| 结果 | `OK (skipped=6)` |

历史基线 `1267 OK (skipped=6)` → 本轮 **1366**（+99）。**新增测试全部纳入回归，
未删减任何原有测试**（1267→1366 单调增加）。6 个跳过与基线一致（环境性）。

## 新增测试（按整改单元）

| 整改 | 测试模块 | 用例数 | 覆盖 |
|---|---|---|---|
| R1 | `tests/test_r1_risk_approval.py` | 36 | LOW 自主 / HIGH 自动识别阻止 / CRITICAL 人工授权 / AI 自批拒绝 / 伪造拒绝 / 过期·范围不符拒绝 / 策略丢失 BLOCKED / 提交 LOW 实际 HIGH→最终 HIGH |
| R2 | `tests/test_r2_evidence.py` | 22 | 旧 PASS Artifact / 执行失败旧 Artifact / exit0 无 Artifact / 写失败 / 项目 ID 错 / run_id 错 / 被篡改 / execution_status UNKNOWN / BLOCKED / 零扫描 / 正常新 Artifact（11 场景）+ 契约单元测试 |
| R3 | `tests/test_r3_adoption.py` | 10（含 42 子测） | 7 域 × 未采纳/正常/脚本缺失/注册表缺失/注册表损坏/崩溃 + 配置驱动采纳 + 未知 checker + required/adopted 分离 |
| R4 | `tests/test_r4_registry_parse.py` | 17（含 44 子测） | 统一入口错误码 + 11 注册表 × 重复 Key/递归 Alias/错误 YAML/文件不存在 |
| R5 | `tests/test_r5_gates.py` | 18 | Hook PASS/FAIL/BLOCKED/UNKNOWN/审批阻止/无静默绕过/喂暂存证据/缺配置·缺核心阻止 + 安装器保护用户 Hook + CI 模板契约 + status-check 名一致 |

新增合计 **103** 个测试函数（R3/R4 含子测，实际断言场景更多）。

## 整改单元独立测试（提交前各自跑通）

- R1：`test_r1_risk_approval` + `test_engine` + `test_engine_integration` = 71 OK；
  `test_exception_check` = 50 OK（旧 risk/approval 契约兼容）。
- R2：`test_r2_evidence` = 22 OK；11 checker 套件 + engine = 1021 OK。
- R3：`test_r3_adoption` = 10 OK；`test_engine_integration` + `test_project_config` 兼容。
- R4：`test_r4_registry_parse` + `test_debt_check` = 73 OK；business/contract/quality/
  security/arch_role/exception/project_config/baseline/install = 697 OK。
- R5：`test_r5_gates` = 18 OK。

## 真实执行验证（ad-hoc，非套件绿灯）

脚本：`/private/var/folders/rz/ltvj5hy1551bhjpxh_why0p80000gp/T/hermes-verify-r1r5-real.py`
（OS 临时目录，`hermes-verify-` 前缀，保留作证据工件）。

结果：**`HERMES_VERIFY_R1R5_REAL=PASS (17/17)`**，退出码 0。真实 CLI/ Hook 子进程：
- CLI 未采纳域 SKIPPED→exit 0；result.run_id / trace_id / outcome.run_id /
  outcome.project_id 齐全；evidence 落盘且含 run_id。
- CLI 损坏注册表 BLOCKED→exit 3；Artifact 含 run_id / checker_id / `aart1:` 指纹 /
  execution_status=BLOCKED。
- CLI HIGH/CRITICAL 变更（security 表面 + permitAll）→ 审批未满足 exit 4，
  `AEGIS_RISK: CRITICAL`。
- 真实 pre-commit Hook 运行统一引擎，输出 `AEGIS_GATE: BLOCKED`，退出码 3
  （源缺失项目 fail-closed，正确行为），退出码如实传播。

> 说明：ad-hoc 验证为真实行为断言，**不等同于** canonical 套件绿灯；两者本轮均通过。

## 冻结契约不破坏（B1–B4 / WP-A–WP-I）

- `default_registry` 核心四冻结断言（`test_engine.py`）原样通过。
- Finding 身份 afid1 算法未改；R2 指纹复用 `normalizer._artifact_digest`（追加式）。
- Gate 分类唯一权威 `gate-check.classify_gate` 未改（仅 BLOCK→FAIL 归一）。
- 既有 Hook/CI 契约保持；既有 1267 用例无删减、全绿。
- git diff 基线→HEAD：40 文件，全部位于 `.aegis/core|scripts|schema|templates|tests`；
  `.aegis/.aegis/` 命中 0；`main`/Tag 未动。