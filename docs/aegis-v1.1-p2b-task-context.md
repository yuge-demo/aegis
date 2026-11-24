# AEGIS v1.1 — P2-B Task Context

```yaml
task_id: "aegis-v1.1-p2b-mapper-checker"
project: "aegis"
agent: "hermes"
task_type: "feature"
risk_tier: "medium"
risk_classification:
  impact: moderate          # 治理执行层 Checker 重写，影响 gate 判定输入
  likelihood: possible
  blast_radius: local       # 仅 mapper-check.py + 专项测试 + fixtures + 报告
  reversibility: easy       # 独立提交，可 revert；不动 main/Tag/历史提交
  hard_triggers: []         # 无 DDL/auth/数据完整性/生产不可逆动作
technology_profile: "java-spring"   # 被检项目栈；AEGIS 本体为 python 治理工具
affected_modules:
  - ".aegis/scripts/mapper-check.py"
  - ".aegis/tests/test_mapper_check.py"
applicable_rules:
  must:
    - "EQ-02 Responsibility and Cohesion"      # Checker 单一职责：SQL 表访问所有权
    - "EQ-05 Business Rules One Owner"         # 复用 arch-check 的 owned_tables/例外匹配，禁止第二套
    - "EQ-08 Error Handling"                   # 失败分类 BLOCKED/UNKNOWN，不静默放行
    - "EQ-10 Compatibility"                    # 冻结 gate/baseline 消费契约不变
    - "EQ-11 Security"                         # 不写死凭据；只读 zichan 参考
  should:
    - "EQ-07 Complexity Signal"                # 单文件控制复杂度，函数 <100 LOC
    - "EQ-12 Maintainability"
  arch:
    - "ARCH-003 Cross-Module Data Ownership"   # 本 Checker 执行的治理规则
  n_a_with_reason:
    "EQ-06": "无文件删除（mapper-check.py 为原地重写，非删除）"
    "EQ-03": "不新增跨模块依赖图边（复用既有 core/arch-check）"
    "EQ-04": "无投机抽象；SQL 提取器命名真实能力"
    "ARCH-001/002": "不改模块依赖/公共接口"
required_gates:
  - "Gate 1: Design Authorization"
  - "Gate 2: Implementation Review"
  - "Gate 3: Quality Authorization"
verification_requirements:
  - "tests/test_mapper_check.py 20 场景全绿（临时 Fixture，不依赖 zichan）"
  - "既有套件（test_arch_check/test_p1_config/test_p1_1_integrity）保持绿"
  - "真实子进程 stdout 交给冻结 gate-check.classify_gate/run_checker 验证分类"
  - "baseline-check.load_scan 能解析 p3c-scan.json 工件（兼容）"
  - "stdout >5000 字符时 gate 标记仍在截断窗口内"
exceptions: []
notes: >
  冻结协议两处与任务卡预期不符，须如实报告而非擅改 Gate：
  (1) gate-check mapper 分支对 CROSS_MODULE/ARCH_003_VIOLATION 仅升级 REVIEW，无 BLOCK 路径；
      BLOCK 是 arch/baseline 确认路径的职责（冻结注释明示）。
  (2) 冻结 baseline-check.py 不消费 p3c-scan.json（仅 phase2.1/p3a）；
      P2-B 保持工件写出兼容，mapper baseline 消费为 P2-C 候选。
  UNKNOWN/BLOCKED 通过非零退出码在冻结 gate 下落到 FAIL（不得 PASS），因 mapper 分支无 UNKNOWN stdout 升级路径。
```

## 冻结消费契约（已逐行核实）

- `gate-check.py:51-53` CHECKS["mapper"] = `mapper-check.py scan`，cwd=项目根，timeout 120。
- `gate-check.py:113-118` run_checker：exit==0→PASS，否则 FAIL；output=stdout[:5000]。
- `gate-check.py:146-149` classify_gate mapper：PASS 且含 `ARCH_003_VIOLATION` 或 `CROSS_MODULE` → REVIEW；否则 PASS。
- `baseline-check.py`：compare() 仅读 phase2.1-scan.json + p3a-scan.json；load_scan() 为通用 json.loads。
- 例外/所有权权威：`arch-check.build_table_owner`（owned_tables，小写，冲突→UNKNOWN 排除）、
  `load_exceptions`/`match_exception`（key=source:target:target_class，rule/file/operation/expires）。
- 配置接口：`core.loader.load_config`；`Module.mapper_roots/owned_tables/package_prefix(单数)`；
  `technology.mybatis.enabled`；`governance.exceptions_path/baseline_path`。