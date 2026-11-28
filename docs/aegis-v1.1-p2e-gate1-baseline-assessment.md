# AEGIS v1.1 — P2-E Gate 1：Project-aware Baseline 架构评估

> **阶段性质**：只读调查 / 验证 / 设计（Gate 1）。**不实施任何生产代码修改。**
> **Base Commit**：`3a18c0018d0562b5b72a814973b4991c334f5aec`
> **分支**：`feature/aegis-v1.1-project-aware-governance`
> **风险等级**：MEDIUM
> **评估日期**：2026-11-26
> **唯一交付物**：本报告。未修改任何生产代码 / Schema / Gate / `.gitignore`；未创建 Baseline；未提交 / 推送。
> **复现证据工件**：`$TMPDIR/p2e-repro-evidence.json`（11 条，A–J + K，全部 REPRODUCED）。

---

## 0. 执行摘要（一句话现状）

**Baseline Checker 是四个 Checker 中唯一尚未项目感知化的组件。** P1 已建好配置管道（`project_id`、`governance.baseline_path`、containment 校验、`checker_settings`），P2-A~D 已把 arch/mapper/health/asset 全部接到 `ProjectConfig`；但 `baseline-check.py` 仍停留在 `v0.3.0-draft`：以 `os.getcwd()` 拼固定路径、零 core 导入、只消费 arch+asset 两个旧工件、Finding ID 不含文件/语义锚、整文件 hash 判变更、无新鲜度/完整性/审批/历史/迁移。§3 的 10 项缺陷（A–J）全部在独立临时项目中真实复现，另附残缺 Baseline 崩溃探针 K。

**核心建议**：P2-E 拆三张独立卡（E.1 归一化与稳定身份 → E.2 快照与生命周期 → E.3 提案/审批/迁移），采用 **propose→review→approve→apply** 审批制（方案 B），Baseline **项目级可配置存储 + 默认入库**（方案 C 倾向 A），Gate 顺序与同轮扫描约束属 P2-F、本轮只设计接口依赖。

---

## 1. Git 状态检查（只读）

| 项 | 实测值 |
|---|---|
| HEAD | `3a18c0018d0562b5b72a814973b4991c334f5aec` |
| 当前分支 | `feature/aegis-v1.1-project-aware-governance` |
| `git status --short` | 空（工作区干净） |
| main | `668b296f2481a1de325319a523125721aaa2cf1e`（未动） |
| Tag `aegis-v1.0.0` | `220e326492ba634846e19f3be83fe0023587a3a7`（未动） |
| upstream | `origin/feature/aegis-v1.1-project-aware-governance` |
| ahead/behind upstream | **0 behind / 5 ahead**（P2-D.1~D.5 五个提交本地领先，未推送） |
| origin/feature tip | `2f09da0`（docs: Phase 0 评估报告与路线图） |

**P2-D.1~D.5 提交关系**（自旧到新，均线性、未 amend）：

```
c849b61  P2-D.1  fix(aegis): harden asset integrity and deletion analysis
c022699  P2-D.2  fix(aegis): harden asset discovery and deletion provenance
520fbba  P2-D.3  fix(aegis): improve deletion reference and ddl accuracy
1ec3ba1  P2-D.4  fix(aegis): disambiguate deleted asset references
3a18c00  P2-D.5  fix(aegis): validate historical asset consumers   ← HEAD / 本评估 base
```

**Hook / CI 执行权限（只记录，不恢复）**：`.git/hooks/` 仅含 `*.sample`（无激活 hook）；仓库无 `.github/workflows/`、无 `.githooks/`。归档环境若出现 hook/CI 文件执行位差异，按任务卡要求**仅记录、不擅自 `chmod` 恢复**。本轮未发现激活的 hook/CI 执行文件。

---

## 2. Baseline Checker 现状审计

完整读取 12 个文件（行数）：`baseline-check.py`(433)、`gate-check.py`(364)、`arch-check.py`(870)、`mapper-check.py`(1357)、`health-check.py`(1423)、`asset-check.py`(1343)、`core/loader.py`(402)、`core/validator.py`(307)、`core/models.py`(214)、`schema/aegis-project.schema.yaml`(241)、`.gitignore`(17)、`templates/project/baseline.yaml.template`(32)。

### 2.1 十四项核查结论

| # | 核查项 | 结论 | 代码证据 |
|---|---|---|---|
| 1 | 当前 Baseline 路径 | **固定 cwd 路径** | `baseline-check.py:16-18` `ROOT=os.getcwd()`；`BASELINE_FILE={ROOT}/.aegis/assessments/architecture/baseline.yaml` |
| 2 | 是否读取 Project Config | **否** | 全文 import 仅 `os/sys/json/hashlib/time/collections/datetime/subprocess/tempfile/shutil/importlib`；无 `core.loader`/`load_config`/`ProjectConfig` |
| 3 | 是否使用 `governance.baseline_path` | **否** | 全文无 `baseline_path`/`governance` 字符串；而 `loader.py:353-354` 已解析该字段、`models.py:140` 已建模 |
| 4 | 是否校验 `project_id` | **否** | 全文无 `project_id`；`schema:29-35` 已定义 slug 模式、`loader.py:374` 已填充 |
| 5 | 是否支持多项目隔离 | **否** | 路径仅由 cwd 决定（复现 H）；同 cwd 的不同 `project_id` 共用一个文件 |
| 6 | 是否消费四个 Checker 最新工件 | **否，仅 2 个** | `build_baseline_snapshot():52-81` 只读 `phase2.1-scan.json`(arch)+`p3a-scan.json`(asset)；mapper `p3c-scan.json`、health `phase4-health-gate.json` 从不读取（复现 G） |
| 7 | 是否验证扫描新鲜度 | **否** | snapshot 键仅 `version/mode/created/git_head/sections`，无 `scan_id`/时间戳/digest（复现 F） |
| 8 | 是否验证扫描完整性 | **否** | 无 coverage/`execution_status`/`coverage_complete` 检查；工件缺失即静默跳过该 section（`if os.path.exists`） |
| 9 | 是否具有稳定 Finding ID | **否** | `arch_edge_id():128-130`=`rule:source_module:target_module:target_type`，排除 file/line/anchor（复现 D 碰撞） |
| 10 | 是否支持 NEW/EXISTING/RESOLVED | **部分** | compare 产出 `NEW_VIOLATION/RESOLVED/EXISTING_EXPANDED/NEW_BROKEN_REFERENCE/DELETION_IMPACT` 五类 diff；无 MODIFIED/REOPENED 语义、无 per-finding 持久状态机 |
| 11 | 是否支持审批更新 | **否** | `init_baseline():156-160` 仅「已存在则拒绝」；无 propose/review/approve/apply |
| 12 | 是否保存历史版本 | **否** | 单文件覆盖式；无 revision/parent_digest/history |
| 13 | 是否支持旧 Baseline 迁移 | **否** | 无版本探测/迁移分支；`load_baseline()` 直接 `json.load` |
| 14 | 缺失/空/损坏/陈旧处理 | **全 broken** | 缺失→打印 ERROR 但 exit 0（A）；空 sections→init 成功（C）；残缺/损坏→未捕获 KeyError/JSONDecodeError 崩溃（K）；陈旧→静默消费（F） |

### 2.2 配置管道已就绪、Baseline 未接线（核心缺口）

P1 已交付完整项目感知基础设施，**Baseline 是唯一未消费者**：

- `models.py:134-154` `Governance.baseline_path: Optional[Path]`（绝对、项目根解析）。
- `loader.py:352-360` 解析 `governance.baseline_path`（默认 `.aegis/assessments/architecture/baseline.yaml`）+ `ensure_within` containment 校验（`GOVERNANCE_PATH_ESCAPE`）。
- `schema:189-193` `baseline_path` 字段；`:199-241` `checker_settings` 含 arch/baseline/asset/mapper/health/gate 六组，`gate.zero_files_policy`/`skipped_policy` 默认 **BLOCKED**（Phase 0 决议 #2 fail-closed）。
- `schema:29-35` `project_id` slug 模式 `^[a-z0-9][a-z0-9_-]{0,63}$`，注释明言「可作 reports/baselines/cross-project registries 的稳定唯一标识」。

**结论**：无需新建配置 Schema；P2-E 的工作是把 Baseline **接到已有管道**，而非另起炉灶。

### 2.3 各 Checker 工件文件名与消费关系（实测）

| Checker | 写入工件 | Baseline 是否消费 | 备注 |
|---|---|---|---|
| arch | `phase2.1-scan.json`（`arch-check.py:65`） | **是** | summary.{total_findings,new_violations,...}+findings[] |
| asset | `phase3-asset-gate.json`（`:48`）+ legacy `p3a-scan.json`（`:49`） | **是（仅 legacy）** | legacy 精确保留 baseline 消费的 5 键（reverse_index/wildcard_consumers/missing_fixtures/seed_uniqueness_issues/ddl_idempotency_issues） |
| mapper | `p3c-scan.json`（`mapper-check.py:66`） | **否** | 注释 `:15-16` 明言「baseline compare 只消费 phase2.1/p3a，不消费 p3c；P2-B 仍写兼容工件」 |
| health | `phase4-health-gate.json`（`health-check.py:42`） | **否** | 另有 `PREV_SNAPSHOT_RELPATH=phase4-scan.json`（`:43`）做自带 baseline 对比，但 `:690` 注明「本脚本写 phase4-health-gate.json 而非 phase4-scan.json」→ 该自带快照机制实际 dormant |

**归档仓库现存工件**（只读 `ls`）：`p3a-scan.json`、`p3c-scan.json`、`phase3-asset-gate.json`、`phase4-health-gate.json`。**无 `phase2.1-scan.json`、无 `baseline.yaml`**——意味着归档态下 compare 的 architecture section 为空、asset section 取自上一次 p3a。

---

## 3. 真实复现（独立临时项目，不触碰正式仓库）

方法：subprocess 以 `cwd=临时项目` 运行真实 `baseline-check.py`（取真实退出码）+ importlib 单元探针（覆写 `bc.ROOT/BASELINE_DIR/BASELINE_FILE`）。每条保留夹具/命令/实际输出/退出码/预期/差异原因。完整 JSON：`$TMPDIR/p2e-repro-evidence.json`。

| ID | 缺陷 | 退出码 | 判定 |
|---|---|---|---|
| A | Baseline 缺失 compare 报错但 exit 0 | 0 | REPRODUCED |
| B | init 父目录缺失 FileNotFoundError | 1 | REPRODUCED |
| C | 空 sections 仍 init 成功 | 0 | REPRODUCED |
| D | 同规则/模块/不同文件 Finding ID 碰撞 | 0 | REPRODUCED |
| E | 无关文件修改误判 EXISTING_EXPANDED | 0 | REPRODUCED |
| F | compare 消费陈旧工件 | 0 | REPRODUCED |
| G | mapper/health 不进 Baseline | 0 | REPRODUCED |
| H | 不同 project_id 共用固定路径 | 0 | REPRODUCED |
| I | baseline.yaml 实写 JSON、与 template 不符 | 0 | REPRODUCED |
| J | 默认 Baseline 被 git 忽略 | 0 | REPRODUCED |
| K | 残缺 Baseline 未捕获崩溃（额外，§2.14） | 1 | REPRODUCED |

### A — Baseline 缺失：compare 输出错误但 exit 0
- **夹具**：临时项目含 `phase2.1-scan.json`+`p3a-scan.json`，**无** `baseline.yaml`。
- **命令**：`python3 baseline-check.py compare`（cwd=临时项目）。
- **实际输出**：`ERROR: No baseline found at …/baseline.yaml` / `Run 'init' first…`；**exit 0**。
- **预期**：缺失基线应 fail-closed（非零退出），否则 Gate 把「无基线」当 PASS。
- **差异原因**：`load_baseline():174-180` 缺失返回 `None`；`compare_baseline():185-187` 仅 `return`；`__main__:426-427` 忽略返回值 → 进程 exit 0。`gate-check.classify_gate("baseline", …)` 见 status=PASS（rc0）且输出无 `NEW_BROKEN_REFERENCE/EXISTING_EXPANDED` → 判 PASS。

### B — init 父目录缺失：FileNotFoundError
- **夹具**：临时项目，`.aegis/assessments/architecture/` **不存在**。
- **命令**：`python3 baseline-check.py init`。
- **实际输出**：stderr `Traceback … line 425 … init_baseline() … FileNotFoundError`；**exit 1**。
- **预期**：init 应 `os.makedirs(parent, exist_ok=True)` 或受控报错。
- **差异原因**：`init_baseline():164` `open(BASELINE_FILE,"w")` 前无建目录。

### C — 空 Baseline：sections 为空仍成功
- **夹具**：arch 目录存在，**无**任何 scan json。
- **命令**：`init`。
- **实际输出**：`Baseline initialized …`；写入文件 `sections=={}`；**exit 0**。
- **预期**：零 Checker 工件应拒绝/告警（空快照不是有效基线）。
- **差异原因**：`build_baseline_snapshot():52-81` 工件 absent 即跳过 section，返回 `sections={}`；init 照写并 `return True`。

### D — Finding ID 碰撞
- **夹具**：两条 ARCH-002 finding，`source_module=purchase`、`target_module=contract`、`target_type=InventoryMapper` 相同，**file 不同**（`purchase/A.java` vs `purchase/B.java`）。
- **命令**：`bc.arch_edge_id(f1)` / `bc.arch_edge_id(f2)`。
- **实际输出**：两者均 `ARCH-002:purchase:contract:InventoryMapper`，`equal=True`，distinct_ids=**1**（2 条 finding）。
- **预期**：不同文件的 finding 必须有不同稳定 ID。
- **差异原因**：`arch_edge_id():128-130` 排除 file/line/语义锚；`compare_baseline():193-194` 以 id 建 dict → 同 id 互相覆盖，丢失一条。

### E — 文件 Hash 误判 EXISTING_EXPANDED
- **夹具**：baseline edge hash=旧值；向同一文件追加**无关注释**（依赖关系不变）。
- **命令**：`bc.compare_baseline()`。
- **实际输出**：`old=df8db5ef0ed016bf new=f96f1af3499043a5 changed=True`；`EXISTING_EXPANDED=1`，detail=`File changed: purchase/A.java (was …, now …)`。
- **预期**：不改变违规的无关编辑不应判 EXISTING_EXPANDED。
- **差异原因**：`hash_file():142-149` 取**整文件** sha256[:16]；`compare_baseline():220` 只要 hash 不同即判 EXISTING_EXPANDED。

### F — 工件陈旧
- **夹具**：`phase2.1-scan.json` mtime 设为 2001 年（陈旧），baseline `created=2026`。
- **命令**：`bc.compare_baseline()` / `build_baseline_snapshot()`。
- **实际输出**：snapshot 键=`[created,git_head,mode,sections,version]`，`has_freshness=False`；仍据陈旧工件产出 1 条 diff。
- **预期**：compare 须先校验工件属当前扫描轮（scan_id/时间戳/fingerprint）。
- **差异原因**：snapshot 无 scan_id/timestamp/digest/freshness；`build_baseline_snapshot` 读「存在即取」。

### G — 多 Checker：mapper/health 不进 Baseline
- **夹具**：arch 目录内同时放置 mapper(`phase3c-mapper-scan.json`)+health(`phase4-health-scan.json`) 工件。
- **命令**：`build_baseline_snapshot()['sections'].keys()`。
- **实际输出**：`sections=['architecture','assets']`（mapper/health 均不在）。
- **预期**：四 Checker 都应进 Baseline。
- **差异原因**：`build_baseline_snapshot` 只加载 phase2.1+p3a。

### H — 项目隔离
- **夹具**：`project_id=alpha`/`beta` 共用一个 cwd（monorepo/归档）。
- **命令**：检视 `BASELINE_FILE` 公式 + grep `project_id`/`baseline_path`。
- **实际输出**：`BASELINE_FILE={cwd}/.aegis/assessments/architecture/baseline.yaml`；`uses_project_id=False`；`uses_baseline_path=False`。
- **预期**：路径须由 `project_id`/`governance.baseline_path` 派生。
- **差异原因**：cwd+固定后缀；两字段从不引用 → 不同项目碰撞同一文件。

### I — 文件格式
- **夹具**：含一条 arch finding，运行 init。
- **命令**：`init` 后读 `baseline.yaml`。
- **实际输出**：文件内容是 **JSON**（`json.loads` 成功），`version=0.3.0-draft`，`sections={architecture,assets}`。
- **预期**：应为 YAML，且结构对齐 `baseline.yaml.template`（`mode/version=1.0.0/project/initialized/initial_commit/sections{architecture,mapper_xml,code_health}`）。
- **差异原因**：`init_baseline():164-165` `json.dump` 写入 `.yaml` 文件名；版本/段名/顶层键与 template 三重不符。

### J — Git 入库
- **夹具**：正式仓库默认 baseline 路径（只读）。
- **命令**：`git check-ignore -v .aegis/assessments/architecture/baseline.yaml`。
- **实际输出**：**exit 0**；命中 `.gitignore:8:.aegis/assessments/`（更宽的目录规则覆盖 `:4 *.yaml`）。
- **预期**：若要团队共享，baseline 不应被忽略（exit 1=未忽略）。
- **差异原因**：`.gitignore:4` `.aegis/assessments/architecture/*.yaml` + `:8` `.aegis/assessments/` 双重忽略；`:5` 仅豁免 template。

### K — 残缺/损坏 Baseline 崩溃（额外，佐证 §2.14）
- **夹具**：`baseline.yaml` 是合法 JSON 但缺 `created`/`git_head` 键。
- **命令**：`bc.compare_baseline()`。
- **实际输出**：未捕获 `KeyError: 'created'`（`compare_baseline():258`）。
- **预期**：损坏/残缺基线应被探测并 fail-closed 报告，而非崩溃。
- **差异原因**：compare 直接索引 `baseline['created']/['git_head']` 无 schema 校验；`load_baseline():179-180` `json.load` 对损坏内容亦无 try 守护。

---

## 4. 四个 Checker 的 Finding Schema 对照

### 4.1 字段对照表（实测发射结构）

| 维度 | Architecture（`arch-check.py:515-533` / `615-631`） | Mapper（`mapper-check.py:1211-1214` + `_finding` kw） | Health（`health-check.py:1085-1097`） | Asset（`asset-check.py:525-549` / `1033-1045`） |
|---|---|---|---|---|
| checker 标识 | 无显式 checker_id（工件名隐式） | `checker:"mapper-check"`（report 级） | `checker:"health"`（report 级） | `checker:"asset"`（report 级） |
| rule | `rule`（ARCH-002/003/GENERAL） | `rule_id`+`rule`（ARCH-003） | **无 rule_id** | **无统一 rule**（按 finding type 区分） |
| classification | `classification`（NEW_VIOLATION/CROSS_MODULE/COMPLIANT/EXISTING_EXCEPTION/EXPIRED_EXCEPTION/EXISTING_UNREGISTERED） | `classification`（含 UNKNOWN/STRUCTURE） | `tier`/`severity`（INFO/REVIEW/…） | `status`（MISSING/DELETED/RESOLVED/AMBIGUOUS/OUT_OF_BOUNDS） |
| source_module | `source_module` | `source_module`（可 None） | `module_id` | `module_id`（test 所属） |
| target_module | `target_module` | `target_module`（可 None） | — | — |
| file | `file`（项目根相对） | `file`（相对） | `file`（相对） | `test`/`reference`/`deleted_path`（多形态） |
| line | `line` | `line` | — | `reference_line` |
| target entity | `target_type`+`target_class_fqn`；ARCH-003 另有 `table`/`namespace`/`namespace_module` | `table`/`sql_id` | — | `candidates`/`candidate_paths`/`tables`/`table_owners` |
| operation | `operation`（READ/WRITE） | `operation`（READ/WRITE） | — | `source`（staged/unstaged/committed） |
| signal/metric | `dependency_type`(form)/`reason` | `evidence`/`exception_status` | `score`/`loc`/`method_count`/`signals{…}`/`baseline_status` | `consumer_count`/`provenance`/`tables_status`/`resolution_status` |
| evidence | `detail`（人读串） | `evidence`（人读串） | `findings`(obs 列表) | `reference`+`test`+`candidates` |
| 稳定身份候选 | rule+source+target+target_type+target_class_fqn（ARCH-003：+table+namespace+operation） | rule+source+target+table+operation+sql_id(+namespace) | **module_id+file**（per-file） | 按 type：missing=referenced_path+test+module；deletion=deleted_path+source；reference=asset_path+consumer |
| 输出工件 | `phase2.1-scan.json` | `p3c-scan.json` | `phase4-health-gate.json` | `phase3-asset-gate.json`+`p3a-scan.json` |
| execution_status | summary 级（无统一 execution_status 字段） | `execution_status`+`reasons` | `execution_status`+`reasons` | `execution_status`+`reasons` |

### 4.2 身份稳定性判定

- **能稳定识别 Finding 的字段**：`checker_id`、`rule_id`、`module_id`、**项目根相对 path**、语义锚（target_class_fqn / table+namespace+sql_id / asset_path）、`operation`、target entity。这些跨扫描轮稳定。
- **只是展示/度量、不应入身份**：`line`（行号随编辑漂移）、整文件 `hash`、`score`/`loc`/`method_count`/`signals`（度量值）、`created`/时间戳、`detail`/`evidence` 人读串、运行目录/临时绝对路径、`classification`/`status`/`tier`（这些是**状态**，随轮变化，是身份的属性而非身份本身）。
- **缺乏稳定身份的 Finding**：
  - 当前 `arch_edge_id` 缺 file/anchor → 同模块同规则多边碰撞（D）。
  - Health 无 rule_id，但 `module_id+file` 天然 per-file 稳定；其 `baseline_status` 是自带 mini-baseline 产物，须与统一 Baseline 解耦。
  - Asset finding **异构多形态**（missing/deletion/reference/wildcard/seed/ddl），无统一 finding_id；deletion provenance（staged/unstaged/committed + 历史快照）使身份须含 `deleted_path+source`，consumer 归属须用规范化项目相对路径（P2-D.4/D.5 已确立，禁 basename/suffix）。
- **需要归一化的结构**：四 Checker 的 finding 须先归一化为统一 envelope（`checker_id/rule_id/module_id/file/semantic_anchor/target_entity/operation/signal/severity/classification/evidence_digest`），再计算身份。Asset 的多形态须各自映射到 envelope 子类型。
- **UNKNOWN/BLOCKED/SKIPPED 处理**：
  - `execution_status=UNKNOWN/BLOCKED` 的 Checker 工件**不得**参与 RESOLVED 判定（其 finding 缺席≠已解决）。
  - `SKIPPED` 范围须标记 `coverage_complete=false`，未扫描范围不得判 RESOLVED。
  - 身份字段不足以稳定识别时，finding 身份判 **UNKNOWN**（不得伪造稳定 ID），并在 Baseline 中单列 `unidentified` 桶，Gate 视为 REVIEW/BLOCKED 而非 PASS。

---

## 5. 稳定 Finding Identity 设计

> 任务卡要求：**不要仅给一个简单 SHA256 字符串就结束**。以下为分层身份算法。

### 5.1 身份分层（Logical Key → Canonical Key → Digest）

**Layer 1 — Logical Identity Key（结构化、可审计、非 hash）**

```
identity_key = {
  checker_id,            # arch | mapper | health | asset（必填）
  rule_id,               # ARCH-002 / ARCH-003 / HEALTH-TIER / ASSET-MISSING …（health 用 tier 规则化）
  module_id,             # 项目内模块；无模块归属用 "_project"
  path,                  # 项目根相对、规范化（posix、去 ./、禁绝对/禁 ..）
  semantic_anchor,       # 见 5.2，按 checker 类型取
  target_entity,         # target_class_fqn | table@namespace | asset_path | sql_id
  operation,             # READ | WRITE | NONE
  signal,                # 仅当语义需要区分时纳入（如 asset finding subtype）
}
```

**Layer 2 — Canonicalization（规范化，保证跨平台/跨轮稳定）**
- path：`os.path.normpath` → posix 分隔 → 相对项目根；**拒绝**绝对路径、`~`、盘符、`..` 逃逸（复用 `validator.ensure_within` 思路）。
- semantic_anchor：大小写/空白归一；FQN 去参数签名只留类型+成员名；table 名按配置口径（不擅自 lowercase，除非规则定义）。
- 字段排序固定（字典序），空值用显式哨兵 `∅` 而非省略（避免「缺字段」与「空字段」碰撞）。

**Layer 3 — Identity Digest（仅用于索引/去重，非身份本体）**
- `finding_id = "AEGIS-" + base32(sha256(canonical_json(identity_key)))[:26]`。
- **digest 是派生索引**；Logical Key 全程保留可审计。碰撞检测（5.3）基于 Logical Key 而非仅 digest。

### 5.2 各 Checker 的 semantic_anchor

| Checker | semantic_anchor | 同一文件多位置区分 |
|---|---|---|
| arch（依赖） | `target_class_fqn`（+ dependency_type） | 同文件 import 多个不同目标类 → anchor 不同 → 身份不同；**同一目标类在同文件多次 import** 视为同一 finding（语义重复），用 `occurrence_count` 度量而非新身份 |
| arch（ARCH-003 表） | `table@namespace` + operation | 同文件读写同表不同 operation → 身份不同 |
| mapper | `namespace#sql_id` + operation | 同 XML 多 statement → sql_id 区分 |
| health | `file`（per-file 聚合）+ tier 规则 | 单文件单 finding；多信号是属性不是多身份 |
| asset | finding subtype + `asset_path`/`referenced_path` + consumer/test | missing 用 referenced_path+test；deletion 用 deleted_path+source |

### 5.3 碰撞检测
- 构建快照时对 `identity_key` 建索引；**同 canonical key 出现 ≥2 条不同 finding** → 标记 `identity_collision`，两条都保留进 `unidentified/collision` 桶，**不静默合并**（修复 D 的 dict 覆盖）。
- digest 碰撞（不同 Logical Key 同 digest，概率极低）→ 以 Logical Key 为准重算或加盐；报告 `digest_collision` 供审查。

### 5.4 不足以稳定识别 → UNKNOWN
- 缺 `checker_id`/`rule_id`/`module_id`/规范化 path 任一必填，或 semantic_anchor 无法解析（如 mapper XML 归属多模块 `MODULE_AMBIGUOUS`、asset 引用 OUT_OF_BOUNDS）→ `identity_status=UNKNOWN`，单列桶，Gate 不得 PASS。

### 5.5 代码移动 / 方法重命名策略
- **代码移动（文件改名/移模块）**：身份含 path → 旧身份 RESOLVED + 新身份 NEW 会**误报**。策略：提供 `anchor-only` 弱匹配（`checker_id+rule_id+target_entity+semantic_anchor`，不含 path/module）做**移动候选**；若旧 finding 消失且同 anchor 在新 path 出现，标 `MOVED`（MODIFIED 子类）而非 RESOLVED+NEW，需审批确认（不自动合并，避免掩盖真实新增）。
- **方法重命名**：semantic_anchor 含成员名 → 重命名后锚变化。策略：重命名视为**身份变化**（旧 RESOLVED/新 NEW），但在 evidence 中保留 `prior_anchor` 链接；若需稳定跟踪，由审批显式建立 `identity_alias`（旧→新映射），不靠行号/hash 猜测。
- **行号永不入身份**（修复 E 的整文件 hash 误判）：变更检测改用 **evidence_digest**（仅锚定相关代码片段/依赖声明的规范化 hash），无关编辑不改变 evidence_digest → 不误判 EXISTING_EXPANDED。

---

## 6. 新版 Baseline Schema 设计

> 项目根相对路径；**禁机器特定绝对路径作为身份**。格式建议 YAML（与 template 对齐、人可读、可 diff），内部 finding 索引可附 JSON。

```yaml
metadata:
  format: aegis-baseline
  schema_version: 2                 # 新版；旧 0.3.0-draft 走 §11 迁移
  project_id: <slug>                # 来自 ProjectConfig，必填，隔离键
  project_name: <name>
  baseline_id: <uuid>               # 本基线唯一标识
  created_at: <ISO8601>
  source_commit: <git sha>          # 建立时的 HEAD
  config_digest: <sha256>           # aegis-project.yaml 规范化 digest
  ruleset_digest: <sha256>          # 37 规则集 digest（规则变→基线需重审）
  aegis_version: <ver>

scan_provenance:
  scan_id: <uuid>                   # 同轮扫描唯一标识（四 Checker 共享）
  scan_timestamp: <ISO8601>
  source_commit: <git sha>
  working_tree_fingerprint: <sha256>  # 工作树内容指纹（含未提交改动）
  checker_versions: {arch: …, mapper: …, health: …, asset: …}
  checker_execution_status: {arch: COMPLETED, mapper: COMPLETED, health: …, asset: …}
  scan_scope: {modules: […], paths: […]}
  profiles: [java-spring, vue-typescript, …]
  module_coverage: {<module_id>: {scanned: N, total: M, complete: true}}
  artifact_digests: {arch: <sha>, mapper: <sha>, health: <sha>, asset: <sha>}
  coverage_complete: true           # 任一 Checker SKIPPED/BLOCKED/UNKNOWN → false

findings:
  - finding_id: AEGIS-…             # §5 派生索引
    identity_key: {checker_id, rule_id, module_id, path, semantic_anchor, target_entity, operation, signal}
    identity_status: STABLE | UNKNOWN | COLLISION | MOVED
    checker_id: arch
    rule_id: ARCH-002
    module_id: purchase
    file: purchase/A.java           # 项目根相对
    semantic_anchor: com.x.InventoryMapper
    severity: REVIEW
    classification: EXISTING_UNREGISTERED
    first_seen: <scan_id/ISO>
    last_seen: <scan_id/ISO>
    evidence_digest: <sha256>       # 仅锚定相关片段，非整文件
    status: EXISTING                # §7 生命周期状态
    occurrence_count: 1

history:
  - baseline_revision: <int>
    parent_digest: <sha256>         # 链式防篡改
    approved_at: <ISO8601>
    approved_by: <identity>
    approval_reason: <text>
    change_summary: {new: N, resolved: M, modified: K, reopened: R}
```

**设计要点**：
- `project_id` 入 metadata → 多项目隔离（修 H）；路径由 `governance.baseline_path` 派生（修 §2.3）。
- `scan_provenance` 全套 → 新鲜度/完整性/同轮约束（修 F/G，§8）。
- `identity_key` 显式保留 + `identity_status` → 碰撞/UNKNOWN 可审计（修 D）。
- `evidence_digest` 替代整文件 hash（修 E）。
- `history` 链式 revision + 审批字段 → 审批/历史/回滚（修 §2.11/2.12，§9）。
- 格式 YAML 对齐 template（修 I）；`schema_version:2` 与旧版区分（§11）。

---

## 7. 生命周期状态转换矩阵

状态：`NEW` / `EXISTING` / `MODIFIED` / `RESOLVED` / `REOPENED`。

### 7.1 转换条件

| 当前态 | 触发 | 目标态 | 必要条件 |
|---|---|---|---|
| （无） | 本轮出现、基线无 | **NEW** | 身份 STABLE；`coverage_complete=true` |
| NEW/EXISTING | 审批纳入基线 | **EXISTING** | approve 记录（§9）；NEW 不得自动纳入 |
| EXISTING | 同身份仍在、evidence_digest 变 | **MODIFIED** | 仅锚定片段变化；无关编辑不触发（修 E） |
| EXISTING | 文件移动/重命名（anchor 弱匹配命中） | **MODIFIED(MOVED)** | 审批确认；不自动 RESOLVED+NEW |
| EXISTING | 本轮缺席 | **RESOLVED** | **完整扫描**（`coverage_complete=true` 且该 Checker `execution_status=COMPLETED` 且模块覆盖该 finding 范围） |
| RESOLVED | 同身份再次出现 | **REOPENED** | 身份 STABLE；保留 first_seen 历史 |
| 任意 | 身份 UNKNOWN/COLLISION | **保持原态 + 标记** | 不得因身份不稳而判 RESOLVED |

### 7.2 状态转换矩阵（行=基线态，列=本轮观测）

| 基线＼本轮 | 出现且 digest 同 | 出现且 digest 变 | 缺席(完整扫描) | 缺席(不完整/BLOCKED/UNKNOWN/SKIPPED) |
|---|---|---|---|---|
| **NEW** | EXISTING(审批后) | MODIFIED | RESOLVED | **保持 NEW**（不得消失） |
| **EXISTING** | EXISTING | MODIFIED | RESOLVED | **保持 EXISTING** |
| **MODIFIED** | EXISTING | MODIFIED | RESOLVED | **保持 MODIFIED** |
| **RESOLVED** | REOPENED | REOPENED | RESOLVED | RESOLVED |
| **REOPENED** | EXISTING(审批后) | MODIFIED | RESOLVED | **保持 REOPENED** |

### 7.3 硬性守卫（任务卡 §7）
- **完整扫描才允许 RESOLVED**：`coverage_complete=false` 或对应 Checker `execution_status∈{BLOCKED,UNKNOWN,SKIPPED}` → 缺席 finding **保持原态**，绝不 RESOLVED。
- **BLOCKED/UNKNOWN 不得让历史问题消失**：矩阵第 4 列全部「保持」。
- **SKIPPED 不得把未扫描范围当已解决**：`module_coverage.complete=false` 的模块范围内 finding 不判 RESOLVED。
- **新启用 Checker 不得自动把历史范围判 RESOLVED**：首次纳入的 Checker，其「基线无 finding」不代表已解决——须先建立该 Checker 的基线快照（NEW 全集），审批后才转 EXISTING；启用当轮不产生 RESOLVED。
- **Baseline ≠ Exception**：Baseline 记录「已知现状」，Exception 是「带到期日的豁免」。二者独立存储（`governance.exceptions_path`），Exception 到期由 exceptions 机制判 EXPIRED，**不**通过 Baseline 状态表达；Baseline 的 EXISTING 不自动等于豁免。
- **Exception 到期与 Baseline 状态独立**：到期事件只改 exception 记录与 finding 的 `exception_status` 属性，不改 finding 生命周期状态。

---

## 8. Freshness 与完整性 + Gate CI 顺序

### 8.1 当前 Gate CI 顺序（`gate-check.py:231-239`，实测）

```
gitleaks → build → arch → baseline → asset → mapper → health
```

**问题**：
1. **baseline 在 asset/mapper/health 之前**：baseline compare 读 `p3a-scan.json`，但 asset 在 baseline **之后**才运行写 p3a → baseline 用的是**上一轮** asset 工件（跨轮陈旧，F 的实例化）。arch 在 baseline 前运行，故 phase2.1 当轮新鲜，asset 视图却滞后一轮。
2. **mapper/health 从不进 baseline**（G）：即便顺序调整，当前 build_baseline_snapshot 也不读 p3c/phase4。
3. **无同轮约束**：各 Checker 独立写工件，无共享 scan_id，baseline 无法判断四工件是否同轮。

### 8.2 同轮扫描保证设计（接口依赖，Gate 改动属 P2-F）

四 Checker 工件须携带统一 provenance 头，baseline 消费前校验：

```
artifact_provenance = {
  project_id,             # 必须等于 baseline.metadata.project_id
  source_commit,          # 必须一致
  working_tree_fingerprint,# 必须一致（含未提交改动）
  scan_id,                # 四工件必须同值（同轮）
  checker_timestamp,
  checker_version,
  coverage_complete,
  execution_status,
}
```

**baseline 消费规则（设计）**：
- 任一工件 `project_id/source_commit/working_tree_fingerprint/scan_id` 与本轮不符 → **拒用**，标 `stale_or_mismatched`，该 Checker 范围 `coverage_complete=false`。
- 工件缺失 → 该范围不完整，**不得**把旧 finding 判 RESOLVED（§7.3）。
- `execution_status∈{BLOCKED,UNKNOWN,SKIPPED}` → 同上。
- 建议 Gate 顺序调整为「四 Checker 先跑（共享 scan_id）→ baseline 后跑消费同轮工件」；**本轮只设计接口依赖，不改 gate-check.py**（P2-F）。

### 8.3 完整性
- `module_coverage` 逐模块 scanned/total/complete；`scan_scope` 明确路径范围。
- `coverage_complete = AND(各 Checker complete AND execution_status=COMPLETED)`。
- 零文件扫描按 `checker_settings.gate.zero_files_policy`（默认 BLOCKED，fail-closed）。

---

## 9. Baseline 生命周期与审批设计（A vs B）

| 评估维度 | 方案 A：init 直接创建正式 Baseline | 方案 B：propose→review→approve→apply |
|---|---|---|
| 初次创建 | 一键 init，简单 | propose 生成候选→审批→apply；多一步但留痕 |
| 历史 Baseline 更新 | 需手动删文件重建（现 init 拒绝覆盖） | propose 增量候选，审批后 apply 新 revision |
| 新增违规是否自动纳入 | **风险：init 把当前所有违规直接固化为「已知」，掩盖新增** | NEW 默认不自动纳入；须显式 approve 才转 EXISTING |
| 已解决 Finding | 无 RESOLVED 审批，直接消失 | RESOLVED 须完整扫描+审批确认，留 change_summary |
| 并行分支更新冲突 | 单文件覆盖，合并冲突难解 | revision+parent_digest 链，冲突可检测、可三方合并 |
| 文件损坏恢复 | 无历史，损坏即丢（K） | history 链可回滚到上一 approved revision |
| 误批准回滚 | 无 | parent_digest 链 + 审批记录 → 可 revert |
| 审批人/原因 | 无 | approved_by/approved_at/approval_reason 必填 |
| compare 自动改 Baseline | compare 只读（现状），但 init 无审批 | **compare 严格只读，绝不改 Baseline**；写操作仅 apply |

**推荐：方案 B（propose→review→approve→apply）。**
理由：Baseline 是治理「已知现状」的权威记录，直接 init（A）会把新增违规静默固化、无审批/历史/回滚，与 AEGIS fail-closed 原则冲突。B 满足任务卡全部重点（初次/更新/新增不自动纳入/RESOLVED 处理/并行冲突/损坏恢复/误批回滚/审批留痕/compare 只读）。
**兼容路径**：保留 `init` 作为「首次 propose 的特例」（生成候选并要求一次 approve），降低采用门槛；`compare` 永远只读。

---

## 10. Git 入库策略评估（A/B/C，不改 .gitignore）

| 维度 | A：Baseline 进 Git | B：继续被忽略 | C：项目级可配置存储 |
|---|---|---|---|
| 团队共享 | ✓ 全员同一基线 | ✗ 各自本地 | ✓ 可配置共享 |
| CI 一致性 | ✓ CI 用同一基线 | ✗ CI 无基线→fail-closed 或漂移 | ✓ |
| 分支合并 | 需 revision 链解冲突（§9B） | 无 | 需 |
| 版本回滚 | ✓ git 历史 + revision 链 | ✗ | ✓ |
| 防本地基线漂移 | ✓ | ✗ 本地随意 init | ✓ 入库即锚定 |
| 多项目隔离 | 路径含 project_id | — | ✓ governance.baseline_path |

**推荐：C（项目级可配置存储），默认倾向 A（入库）。**
- 由 `governance.baseline_path` 决定存储位置（已就绪），项目可选择入库共享或本地忽略。
- **默认建议入库**（团队共享/CI 一致/防漂移），但本轮**不修改 `.gitignore`**（Phase 0 F-25 待明确）；入库需后续经评审调整忽略规则（当前 `:4`/`:8` 双重忽略，J）。
- 多项目隔离由 `project_id` + 可配置路径保证（修 H）。
- **未决**：F-25「Baseline 是否默认入库」需架构评审拍板；本报告给推荐不擅自改 `.gitignore`。

---

## 11. Legacy Migration 设计

### 11.1 旧格式盘点（实测）
- `version: 0.3.0-draft`，顶层 `mode/created/git_head/sections`。
- architecture edges：来自 `phase2.1-scan.json`，`arch_edge_id`（无 file/anchor，不稳定）。
- asset edges：来自 `p3a-scan.json`（reverse_index/missing_fixtures，id=`ASSET:<path>`/`MISSING:<path>`）。
- `p3c-scan.json`（mapper，旧 baseline 未消费）。
- `phase4-health-gate.json`（health，旧 baseline 未消费）；`phase4-scan.json`（health 自带 dormant 快照）。
- `baseline.yaml.template`（YAML，version 1.0.0，sections{architecture,mapper_xml,code_health}，与实际输出不符）。

### 11.2 显式迁移流程（不得自动视旧格式为新完整 Baseline）

```
1. detect   : 读 metadata.format/schema_version；无 format 且 version=0.3.0-draft → legacy。
2. quarantine: 旧文件原样备份（baseline.legacy-<digest>.yaml），不覆盖。
3. re-scan  : 触发四 Checker 同轮完整扫描（新 scan_id），不复用旧工件。
4. re-identify: 用 §5 算法对旧 finding 重算身份；
              旧 arch_edge_id 不稳定 → 标 identity_status=UNKNOWN/LEGACY_UNSTABLE，
              产出「迁移审查清单」（旧 id ↔ 新 id 映射、无法稳定识别项）。
5. review   : 迁移审查结果须人工/架构确认（尤其 UNKNOWN 项），不自动 approve。
6. propose  : 生成 schema_version:2 候选基线（含 scan_provenance + history[0] 记录 migration）。
7. approve→apply: 经 §9 审批后落新基线；旧版仅留备份。
```

**硬约束**：
- 旧 Finding ID 不稳定时**必须提供迁移审查结果**（不静默丢弃/不伪造稳定 ID）。
- 旧格式**不得**被当作新版完整 Baseline（缺 scan_provenance/coverage/history）。
- mapper/health 旧工件从未进基线 → 迁移时首次纳入须按 §7.3「新启用 Checker」处理（不自动 RESOLVED）。

---

## 12. P2-E 实施拆分建议

**建议拆三张独立卡**（依赖顺序 E.1→E.2→E.3；每张独立修改范围/风险/测试/Gate/Commit/验收）。

### P2-E.1 — Finding Normalization & Stable Identity
- **修改范围**：四 Checker finding 归一化 envelope + §5 身份算法 + 碰撞/UNKNOWN 检测；`arch_edge_id` 替换。**不改 Baseline 存储/审批**。
- **风险**：MEDIUM（改 finding 身份影响下游 compare；须保四 Checker 现有测试全绿）。
- **测试**：身份碰撞（D 回归）、无关编辑不误判（E 回归）、移动/重命名策略、UNKNOWN 桶、四 Checker 归一化快照对照。
- **Gate**：canonical 套件绿 + ad-hoc 身份探针；UNKNOWN/COLLISION 不静默 PASS。
- **Commit**：`feat(aegis): normalize findings and stabilize identity`。
- **验收**：D/E 复现脚本转 FAIL→PASS；四 Checker finding 均带 STABLE/UNKNOWN 身份；无静默合并。

### P2-E.2 — Baseline Snapshot & Lifecycle
- **修改范围**：`baseline-check.py` 接 ProjectConfig（project_id/governance.baseline_path）；新版 Schema（§6）；scan_provenance/freshness/coverage（§8）；生命周期矩阵（§7）；YAML 格式（修 I）；缺失/空/损坏 fail-closed（修 A/C/K）；init 建目录（修 B）；消费四 Checker（修 G）。**不改 Gate 顺序**（P2-F）。
- **风险**：MEDIUM-HIGH（重写 baseline 核心；须独立临时仓库测试矩阵）。
- **测试**：A–K 全回归；NEW/EXISTING/MODIFIED/RESOLVED/REOPENED 矩阵；不完整扫描不 RESOLVED；多项目隔离（H）。
- **Gate**：canonical + ad-hoc；coverage_complete=false 时历史 finding 不消失。
- **Commit**：`feat(aegis): project-aware baseline snapshot and lifecycle`。
- **验收**：A–K 复现全部转 PASS；四 Checker 进基线；同轮 provenance 校验生效。

### P2-E.3 — Proposal / Approval / Migration
- **修改范围**：propose→review→approve→apply（§9B）；history revision 链；legacy 迁移（§11）；compare 严格只读守护。**不改 .gitignore**（F-25 待决）。
- **风险**：MEDIUM（审批/迁移流程；并行冲突/回滚）。
- **测试**：审批留痕、误批回滚、损坏恢复、并行 revision 冲突、迁移审查清单、旧格式不自动升级。
- **Gate**：canonical + ad-hoc；compare 零写入断言。
- **Commit**：`feat(aegis): baseline proposal approval and legacy migration`。
- **验收**：无审批不写基线；迁移产出审查结果；history 可回滚。

> **Gate 顺序调整、同轮 scan_id 注入、`.gitignore` 入库** 属 **P2-F / Phase 0 F-25**，本轮只设计接口依赖，不在 E.1~E.3 实施。

---

## 13. 未决架构决策（待用户 / 架构评审）

| # | 决策 | 选项 | 本报告倾向 | 阻塞阶段 |
|---|---|---|---|---|
| AD-1 | Baseline 是否默认入库（Phase 0 F-25） | A 入库 / B 忽略 / C 可配置 | C，默认倾向 A | E.3 / P2-F |
| AD-2 | 审批制 vs 直接 init | A / B | B（init 作首次 propose 特例） | E.3 |
| AD-3 | 代码移动/重命名身份策略 | 自动 MOVED 合并 / 审批确认 / 视为 RESOLVED+NEW | 审批确认 MOVED，不自动合并 | E.1 |
| AD-4 | evidence_digest 锚定粒度 | 整文件 / 依赖声明片段 / AST 锚 | 锚定相关片段（修 E），粒度待定 | E.1 |
| AD-5 | Gate CI 顺序与同轮 scan_id | 现序 / 四 Checker 先→baseline 后 | 后者；属 P2-F | P2-F |
| AD-6 | health 自带 phase4-scan.json 快照机制去留 | 保留 / 并入统一 Baseline | 并入统一 Baseline，去 dormant 机制 | E.2 |
| AD-7 | 旧 arch_edge_id 不稳定项迁移处置 | 丢弃 / 标 UNKNOWN 审查 | 标 UNKNOWN + 迁移审查清单 | E.3 |
| AD-8 | Baseline 格式 | YAML / JSON / YAML+JSON 索引 | YAML（对齐 template、可 diff） | E.2 |

---

## 附录：证据与只读保证

- **复现证据**：`$TMPDIR/p2e-repro-evidence.json`（11 条 A–J+K，含夹具/命令/实际输出/退出码/预期/差异原因/判定，全 REPRODUCED）。
- **只读保证**：本轮仅新增本报告；未修改任何生产代码/Schema/Gate/`.gitignore`；未创建 Baseline；未运行 init/自动更新；未提交/推送；未清理其他会话文件。复现均在独立临时项目（`tempfile.mkdtemp(prefix=p2e_*)`，用后 `shutil.rmtree`），正式仓库 `git status` 保持干净。
- **Hook/CI 权限**：仅记录（§1），未 chmod 恢复。

**完成后停止，等待用户与架构评审。禁止提前进入 P2-E.1。**
