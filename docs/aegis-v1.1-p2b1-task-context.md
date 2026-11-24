# AEGIS v1.1 — P2-B.1 Task Context

```yaml
task_id: aegis-v1.1-p2b1-mapper-completeness
agent: hermes
risk_tier: medium
base_commit: 0b578ec        # P2-B，保留不 amend
branch: feature/aegis-v1.1-project-aware-governance
lifecycle_stage: implementation
scope: mapper-check.py + test_mapper_check.py + fixtures + 本任务 Context/Report
```

## 适用规则（registry 选择）
- EQ-05 单一业务规则源：复用冻结 arch-check helper（build_table_owner/load_exceptions/match_exception/discover_maven/build_classifier），不另建解析器。
- EQ-08 错误分类：结构/配置失败 → BLOCKED(Tier1 阻断)；不可确定 SQL → UNKNOWN(fail-closed)；可选目录缺失 → WARN(Tier2 记录不阻断)。
- EQ-06 删除治理：本任务不删除文件；仅重写 _walk UPDATE/DELETE 分支与 _flatten，保留全部 43 测试。
- EQ-09 证据：suite green 与 ad-hoc 分别举证。
- EQ-11 安全：fail-closed，漏检不得静默 PASS。
- 冻结消费契约：gate-check.py / baseline-check.py / Schema / Loader / Models / arch-check 均不改。

## Gate 1 — 四缺陷复现证据（base 0b578ec，临时 Fixture）

| 缺陷 | 复现 | 实测（修复前） | 期望 |
|---|---|---|---|
| F-32 | project_a + 合规 mapper + extra 模块声明 root 但目录不存在 | rc=0 COMPLETED（仅记 MAPPER_ROOT_MISSING structure，未阻断） | 必需 root 缺失 → BLOCKED |
| F-33 | project_b core 合规 + resources/stray/StrayMapper.xml(UPDATE app_contract 跨模块WRITE)不在 mapper_roots | rc=0 scanned=1 new_violation=0（stray 完全未扫描） | MAPPER_UNASSIGNED 阻断 |
| F-34 | project_a 循环 include a→b→a | rc=0 COMPLIANT unknown=0（_flatten depth>20 return "" 吞 SQL） | INCLUDE_CYCLE → UNKNOWN |
| F-35 | extract_tables 多表 UPDATE/DELETE | `SET b.status`→{CORE:WRITE,BIZ:READ}；`SET a.x,b.y`→{CORE:WRITE,BIZ:READ}；`DELETE b`→{B:WRITE,CORE:READ,BIZ:READ} | SET 目标=WRITE 其余 READ；DELETE 别名映射真实表 |

根因：
- F-32：scan_project:604-615 缺失 root 仅 sf()，不改 execution_status。
- F-33：scan_project:603-615 仅遍历声明 mapper_roots，无资源范围候选发现。
- F-34：_flatten:429-430 `depth>20 return ""`，无调用栈/循环检测。
- F-35：_walk:306-313 UPDATE 首表恒 WRITE + JOIN 表 READ（忽略 SET 目标）；:314-332 DELETE 把别名当表名。

## 设计决策
1. **F-32 必需/可选**：mapper_roots 为 Tuple[Path]（models.py:110），schema 无 optional 标志且冻结。最小约定：路径尾部 `?` 标记可选（checker 侧解释，schema 类型不变）；其余声明 root 一律必需，缺失 → BLOCKED。可选缺失 → MAPPER_ROOT_OPTIONAL_MISSING(WARN)。schema 级 optional 标志列为未来提案，不擅自扩大。
2. **F-33 发现范围**：用既有 module_path + Maven 约定 `src/main/resources`（排除 target/build/src/test）发现候选；ET 解析 root==`mapper` 才认定 Mapper（普通 XML 不误报）；与 mapper_roots 比对，0 归属 → MAPPER_UNASSIGNED 阻断，多归属 → MODULE_AMBIGUOUS。无需 schema 扩展。
3. **F-34**：_flatten 增 include 调用栈（namespace+refid 键）+ 深度上限；循环 → INCLUDE_CYCLE、超限 → INCLUDE_DEPTH_EXCEEDED，均置 UNKNOWN（返回 _DYN 而非空串）；合法嵌套/共享 fragment 保留。
4. **F-35**：复用 _tokenize/_read_table/_match_parens，新增 _read_table_alias + UPDATE/DELETE 专用解析：建 alias→real table 映射，UPDATE 由 SET 限定前缀定 WRITE 目标（未限定且多表 → UNKNOWN），DELETE 由目标别名列表定 WRITE；其余 scope 表 READ；不确定目标 → UNKNOWN（不降级 READ）。支持 schema-qualified/反引号/多 SET。
5. **Fixture 修正**：F-32 使声明 root 必需后，project_b 需补建 biz/core 空 mapper 目录（原 fixture 隐式依赖缺失被容忍）；43 测试断言全部不变。

## 验证计划
- 保留 43 测试 + 新增 F-32(5)/F-33(5)/F-34(5)/F-35(6) ≥21 测试。
- 回归：mapper 全量 / arch 48 / config 80 / gate test / gate ci。
- Gate 联动：真实子进程 → 冻结 classify_gate（PASS/REVIEW/FAIL 矩阵 + 截断 + baseline）。
- 独立 ad-hoc 验证（hermes-verify-*），区分 suite green。
- 独立提交 `fix(aegis): close mapper detection gaps`，不 amend/merge/push/tag。

## 验证证据（执行后，真实子进程）

| 项 | 命令 | 结果 |
|---|---|---|
| Mapper 全量 | `python3 .aegis/tests/test_mapper_check.py` | **74/74 OK**（43 旧全保留 + 31 新：F-32×5 / F-33×5 / F-34×5 / F-35×10 / Gate联动×6） |
| Architecture 回归 | `python3 .aegis/tests/test_arch_check.py` | **48/48 OK** |
| Config 回归 | `python3 .aegis/tests/test_project_config.py` | **80/80 OK** |
| Gate test | `python3 .aegis/scripts/gate-check.py test` | 9/10（S6 health 分类 FAIL，**基线既有**，见下） |
| Gate CI | `python3 .aegis/scripts/gate-check.py ci` | OVERALL FAIL（**基线既有**，见下） |
| 独立 ad-hoc | hermes-verify（真实子进程→冻结 gate/baseline） | **11/11 ALL_PASS** |

**基线对照（git stash 还原 base 0b578ec 两文件后实测，再 pop 恢复）：**
- base mapper scan：exit=2 BLOCKED `config file not found: .aegis/aegis-project.yaml`（与修复后逐字一致）。
- base gate test：S6_complexity_growth FAIL(got BLOCKED)，9/10（与修复后一致）。
- base gate ci：mapper FAIL，OVERALL FAIL（与修复后一致）。
- 结论：本仓库为治理工具仓，**无 aegis-project.yaml**，mapper 在配置加载阶段即 BLOCKED，F-32/F-33/F-34/F-35 新逻辑均未执行 → Gate test/CI 的 FAIL 为基线既有，**非 P2-B.1 引入**。

**ad-hoc 11 项明细（ALL_PASS）：** compliant→PASS(rc0)；new_READ→REVIEW(rc0)；new_WRITE→FAIL(rc4)；MAPPER_ROOT_MISSING→非PASS(rc2)；MAPPER_UNASSIGNED→非PASS(rc2)；INCLUDE_CYCLE→UNKNOWN 非PASS(rc3)；多表 UPDATE SET b→APP_BIZ WRITE/ARCH_003_VIOLATION(rc4)；多表 DELETE b→APP_BIZ WRITE/ARCH_003_VIOLATION(rc4)；>5000 字符(len19111) ARCH_003_VIOLATION 保留于 out[:5000] 且非PASS；baseline normalize→`ARCH-003:core:biz`；SKIPPED→PASS(rc0)。

**Diff 检查：** 仅 `.aegis/scripts/mapper-check.py`(+428/-54) 与 `.aegis/tests/test_mapper_check.py`(+316) 两 tracked 文件；gate-check/baseline-check/arch-check/models/config/schema 全未动；`.aegis/state/ci/*` 已 gitignore 不入库；他会话 `docs/aegis-v1.1-phase0-assessment.md`、`docs/aegis-v1.1-roadmap.md` 保持未跟踪未清理。

## 遗留 / 诚实自评
- F-32 可选目录用路径尾 `?` 的 checker 侧约定（schema 冻结无法表达 optional）；schema 级 optional 标志为未来提案。
- F-33 发现范围限 Maven `src/main/resources`；非 Maven 布局或 resources 外的未归属 Mapper 不在候选范围（已用既有 module_path，未扩 schema）。
- mapper-check.py 增至 1270 LOC，scan_project 偏大（EQ-07 信号）；新增 helper 已按职责拆分，后续可考虑提取 scan 子函数（不在本任务范围）。
- Gate 无独立 mapper BLOCK 分支（冻结），硬违规经 exit≠0 → classify_gate FAIL 实现非PASS阻断，符合现有退出码协议。