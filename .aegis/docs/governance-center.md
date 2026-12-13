# AEGIS 2.0.0 本地治理手册

适用于已有 Git 提交和有效项目配置的仓库。首次接入见[安装指南](../../docs/install.md)。
升级前保留原版本与项目配置，阅读[兼容与回退](../../docs/upgrade-rollback.md)。下列命令从解压后的 AEGIS 根目录执行。

## 单项目验收

```sh
CLI="$PWD/.aegis/scripts/aegis.py"
PROJECT=/path/to/repo
CONFIG="$PROJECT/.aegis/aegis-project.yaml"

python3 "$CLI" --version
python3 "$CLI" status --config "$CONFIG" --json
python3 "$CLI" run --config "$CONFIG" --jobs 4 --task-id review-42 --agent codex --json
python3 "$CLI" history --config "$CONFIG"
python3 "$CLI" dashboard --config "$CONFIG" --out "$PROJECT/.aegis/evidence/overview.html"
```

`status` 只展示计划。`run` 和 `gate` 执行检查，默认全量串行。
`--jobs` 接受 1 到 16，结果按注册顺序返回。并行前检查输出冲突，单项超时保留其他检查结果。
每次运行使用独立目录，显式导出文件仍需独立命名。CLI 退出码 0 包含 PASS、REVIEW 和 SKIPPED，
只有 PASS 计入通过率。1 表示配置错误，2 表示 FAIL 或参数语法错误，3 表示 BLOCKED 或 UNKNOWN，4 表示缺少有效批准。

`evidence.coverage` 给出已调度核心检查的预期、命中、缺失与额外项。详见[产物契约](artifact-contract.md)。
当文件覆盖率为 100% 而基线检查阻断时，先看 `AEGIS_TEST_SCOPE_GAPS` 或
`evidence.coverage.asset.test_scope_gaps`。对 `UNKNOWN` 核实模块是否有测试和真实的
`test_roots`。对 `INCOMPLETE` 在资产报告 `module_coverage` 中定位缺失目录或不支持的测试语言。
请保留确实缺少测试的模块并跟踪补齐。不要创建空目录、改写模块类型或重置基线来消除提示。
修订后在同一源码上重新全量扫描。看板详情仅显示涉及的模块数。
`--only` 适合排查单项，缺少必选检查时不能证明全量完整。扫描期间修改真实文件仍可能阻断。
每次成功取得运行目录并完成决策的调用都会写追踪，即使决策为 FAIL 或 BLOCKED。
追踪写入失败也会阻断。若出现 `TRACE_WRITE_FAILED`，先核对运行根目录和可用空间。
涉及人工批准时先查账本消费状态，追踪写入在批准核验之后。

## 本地增量分析

```sh
CACHE="$HOME/.cache/aegis-health"
python3 "$CLI" run --config "$CONFIG" --mode incremental --jobs 4 --cache-dir "$CACHE" --json
```

缓存目录须位于所有项目之外，由当前用户独占。请选择可信的父目录，POSIX 下已有目录权限应为 0700。
首次使用自动创建目录和本地校验密钥。不要把缓存、密钥或完整运行记录放入源码仓库。
缓存含分析信号、相对路径和符号名称。无需预热，重复运行时查看 `evidence.cache`。

| 字段 | 含义 |
|---|---|
| hits | 内容和分析环境相同，复用其健康信号的文件数 |
| misses | 本次需要解析的文件数，包括新增和改名后的路径 |
| removed | 同一分析环境中不再出现的旧路径数 |
| invalid | 缓存读取、校验或写入异常，本次以重新分析的结果为准 |

仅本地显式 `--mode incremental --cache-dir` 启用跨次复用。未指定目录时仍执行文件分析。
每次重新枚举文件、读取内容、计算 SHA-256、组装报告并复核覆盖范围。
配置、解释器、分析器代码或文件内容变化会使对应记录失效。缓存快照按项目分开并原子替换。
缓存异常时引擎告警并重新分析。共用缓存目录的用户必须互相信任，持有目录和密钥写权限的人能重建记录。

依赖、资产、技术债、变更风险和审批仍按真实输入执行。PR 与正式提案流程不用缓存。
增量模式沿用原有不完整扫描语义，已有正式基线的项目可能得到 BLOCKED。
需要正式历史比较、CI 放行或提案时执行全量检查。遇到问题时去掉增量与缓存参数即可回退。

启用质量趋势检查时，统一入口只读取项目的 `quality-baseline.json`。在质量报告中查看
`baseline.action` 确认建议动作。需要更新时，先备份快照并核对结果，再在不带运行环境变量的
独立会话中串行运行 `python3 .aegis/scripts/quality-check.py scan --config "$CONFIG"`。
正式基线仍需按[签名审批流程](baseline-lifecycle.md)处理。

## 历史保留和恢复

```sh
python3 "$CLI" history archive --config "$CONFIG" --keep 20 --json
python3 "$CLI" history archive --config "$CONFIG" --keep 20 --apply
python3 "$CLI" history --config "$CONFIG" --all
python3 "$CLI" history restore --config "$CONFIG" --run-id "$RUN_ID" --apply
```

`archive` 和 `restore` 默认只预览。归档按完成时间保留最近 N 条活动记录，`--keep 0` 会隐藏所有活动记录。
恢复时将 `RUN_ID` 设置为已归档的标识。归档只在原运行目录写 `retention.json`，
每条记录单独原子更新，批量操作中断时可重新预览。文件和审批引用保留，磁盘占用不会下降。
不处理缺少追踪的旧版本、进行中任务、独立基线提案或发布凭据。其他项目和链接目录不参与统计。
无法解析的记录会告警，`invalid` 显示排除数。独立运行根下的历史需沿用原 `AEGIS_RUNTIME_ROOT`。

## 多项目统一入口

创建受信任的工作区文件。示例假设 `workspace.yaml` 与两个仓库位于同一父目录。
路径相对此文件解析，也支持绝对路径。一个项目保留自己的配置、技术画像、正式基线与审批边界。

```yaml
schema_version: 1
projects:
  - ledger-api/.aegis/aegis-project.yaml
  - jobs/.aegis/aegis-project.yaml
```

```sh
WS=/path/to/workspace.yaml
python3 "$CLI" workspace status --workspace "$WS" --json
python3 "$CLI" workspace run --workspace "$WS" --project-jobs 2 --jobs 4 --json
python3 "$CLI" dashboard --workspace "$WS" --out /path/to/overview.html
```

预检拒绝未知字段、空清单、重复 ID、重叠根目录或无效配置，预检失败不会启动部分任务。
`--project-jobs` 默认 1，最大 8，与 `--jobs` 乘积最多 16。扫描期间各项目分别出结果，
以最严重的项目状态确定总门禁。项目需要批准时，回到单项目入口提供绑定该项目的有效批准。
工作区只用于本地多仓库，拒绝把同一个 PR 来源或身份用于多个项目。

## Python 项目

已有 Java、MyBatis、Vue、JavaScript 和 TypeScript 配置可继续使用。在真实项目中填写相应的模块和测试目录。
下面的最小配置假设 `src` 和 `tests` 中有可扫描的 Python 源文件，项目根目录在配置文件的上一层。

```yaml
schema_version: 1
project: {project_id: jobs, project_name: Jobs, root: ".."}
technology:
  python: {enabled: true}
modules:
  - module_id: worker
    module_path: "."
    kind: python
    source_roots: [src]
    test_roots: [tests]
governance:
  mode: observe
  applicable_profiles: [python]
```

健康检查使用当前 Python 解释器的 AST 解析 `.py`，统计同步和异步函数、最长函数、参数与分支复杂度。
超过[技术画像](../governance/profiles/python/profile.yaml)的阈值时提供复核信号。语法解析失败会阻断。
解释器须支持被检查代码的语法。扫描过程不导入项目、不启动项目测试，也不会从 YAML 加载插件。
可在同一仓库声明不同类型的模块。Java 依赖约束与 MyBatis 所有权仍按各自适用范围执行。

## 看板口径

浏览器直接打开生成的 HTML。快照可离线使用，新增运行后需重新生成。
可按项目、每项目最近次数筛选，通过图例选择项目，按门禁筛选明细，点击详情查看检查器状态。
图表最多显示筛选后最近 60 次记录，统计卡使用完整选中范围。传入 `--all` 包含归档记录。

- 文件覆盖率按核心检查器和文件组成的配对统计。同一 Java 文件进入架构和健康检查时计两项。
  分母为零时显示空值。该比例不能替代单元测试覆盖率或基线完整性判断。
- 发现数包含检查器的信息项，同一登记项可能每次出现。最新发现数汇总各项目最近一次运行。
- 技术债取各项目所选范围内最近一次运行的有效债务摘要。未接入或缺证据时显示缺失。
  未解决数等于登记总数减去已解决数。逾期复核、复发和过期例外可以重叠。
- 页面只导出展现所需字段，保留项目 ID 和运行 ID。分享前确认这些内部标识的可见范围。
  历史和看板不具备批准、恢复或修改正式基线的权限。
