# AEGIS v1.1 — P2-E.1.3 Windows Relative Path Identity Support（F-59）

- 任务卡：P2-E.1.3（修复 F-59）
- Base Commit：`ef5b5e54e047cfd001258ccd835997c2bf9cb899`
- Previous Fix：`eb318013b0c27473e814e7414f3bcdf2fc02ff67`（P2-E.1.2 / F-58）
- 分支：`feature/aegis-v1.1-project-aware-governance`
- 修复提交：`1a7c2a206d9949196a808b768b9f6b6438c309e6`（由后续独立 docs 提交回填，未 amend）
- 平台：macOS / POSIX（`os.name == "posix"`）。Windows 原生能力不可用 → 真实符号链接 / Junction 校验标记 **NOT_VERIFIED**。

---

## 0. Git 核查（实施前）

| 项 | 值 | 结论 |
|---|---|---|
| HEAD | `ef5b5e54e047cfd001258ccd835997c2bf9cb899` | == Base |
| branch | `feature/aegis-v1.1-project-aware-governance` | 正确 |
| `git status` | 仅 untracked：`.aegis/.aegis/`（gate 运行态）、`docs/aegis-v1.1-p2e-gate1-baseline-assessment.md`（历史报告） | 无其他会话改动 |
| main | `668b296f2481a1de325319a523125721aaa2cf1e` | 未动 |
| Tag `aegis-v1.0.0` | `668b296f2481a1de325319a523125721aaa2cf1e` | 未动 |
| `merge-base --is-ancestor ef5b5e5 HEAD` | ANCESTOR_OK | base 在链上 |
| `merge-base --is-ancestor eb31801 HEAD` | ANCESTOR_OK | prev fix 在链上 |

无其他会话修改，未覆盖任何文件。

## 1. 复现（修复前，base ef5b5e5）

`normalize_rel_path(path, project_root)` 实测：

| 输入 | 修复前 | 期望（原生 Windows） |
|---|---|---|
| `("src/A.java", "C:/proj")` | `None` ❌ | `src/A.java` |
| `("src/mapper/A.xml", "C:/work/project")` | `None` ❌ | `src/mapper/A.xml` |
| `("C:/proj/src/A.java", "C:/proj")` | `src/A.java` ✓ | （F-58 drive-绝对路径已正常） |
| `("../escape.txt", "C:/proj")` | `None` ✓ | `None`（越界拒绝） |

四 Checker 真实工件均使用**相对**文件路径（如 arch `platform/core/src/main/java/com/example/core/CoreOther.java`、mapper `platform/core/src/main/resources/mapper/CoreMapper.xml`、health `platform/core/src/main/java/com/example/core/GodClass.java`、asset `sql/legacy_seed.sql` 等）。在 Windows Drive 根下这些相对路径全部被判 UNKNOWN，无法生成 EXACT / DERIVED 身份。

## 2. 根因

1. **Windows root 检查无条件提前返回**：`normalize_rel_path` 中
   `if root and re.match(r"^[A-Za-z]:/", root): return None`
   对「相对路径 + Drive 根」一律返回 None，未区分相对路径与 POSIX 绝对路径。
2. **`_anchor_absolute_root` / `_resolve_real_no_loop` 是 POSIX 专用解析器**：POSIX 下 `os.path.isabs("C:/proj") == False`，Drive 根被当作「相对根」，无 `root_anchor` 时返回 None；且 `_resolve_real_no_loop` 以 `"/"` 分割、从 `"/"` 起解析，无法正确处理 Drive 根。

## 3. 修复设计（identity.py，+71 行）

新增两个函数并改写路由，**不**简单删除 Drive 拒绝条件：

- `_windows_root_relative(path_slashed, root)`：处理「相对工件路径 + Windows Drive 根」。
  - 词法 containment 用 `PureWindowsPath`：盘符大小写不敏感比较、组件保留大小写、`relative_to`（非字符串前缀）判定包含、`..` 越界拒绝、UNC 根拒绝。
  - **原生 Windows（`os.name == "nt"`）**：用 Windows 原生 `os.path.realpath` 解析根与拼接路径的真实符号链接 / Junction 目标，再以 Windows 组件语义校验 containment。**不**使用 POSIX `_resolve_real_no_loop` 解析 Drive 根。
  - **POSIX**：仅词法 Drive 语义生效，真实目标校验 **NOT_VERIFIED**，绝不冒充原生校验。
  - 返回身份路径保持**项目根相对 POSIX 格式**。
- `_windows_contained(real_root, real_p)`：原生 realpath 解析后的组件级 Windows containment（组件 casefold、盘符大小写不敏感），非裸 `startswith`，`C:/project-other` 不被当作 `C:/project` 子目录，不同盘永不匹配。仅在原生 Windows 执行。
- 路由改写：Drive 根下，POSIX 绝对路径 → None（不同命名空间）；相对路径 → `_windows_root_relative`。drive-绝对路径分支（`_windows_drive_relative`，F-58）与 POSIX 分支**完全不动**。

## 4. 四 Checker 真实相对路径 Fixture 验证

`normalize_artifact(checker, 真实fixture, project_id="fixture-alpha", project_root="C:/work/project")`：

| Checker | EXACT/DERIVED 数 | errors | resource_path 洁净 | afid1（Drive根 == POSIX根 == 无根） |
|---|---|---|---|---|
| arch | 47 | () | ✓ | 一致 |
| mapper | 5 | () | ✓ | 一致 |
| health | 1 | () | ✓ | 一致 |
| asset | 7 | () | ✓ | 一致 |

- 使用真实 fixture 的相对路径（非手工绝对路径）；arch 真实路径 `platform/core/src/main/java/com/example/core/CoreOther.java` 逐字出现在 resource_path。
- 所有非空 resource_path 均为项目相对 POSIX（无 leading `/`、无 `C:`、无反斜杠、无 `..`）。
- **机器盘符不进入 logical_key**：Drive 根 / POSIX 根 / 无根三种模式产生完全相同的 afid1 集合。
- POSIX 上为词法（PureWindowsPath）证据；原生真实文件系统校验需 Windows Runner（NOT_VERIFIED）。

## 5. 兼容约束证明

| 约束 | 证据 |
|---|---|
| afid1 不变 | POSIX 默认根基线 60 ID（arch 47/mapper 5/health 1/asset 7）修复前后 `MATCH` |
| identity_version 不变 | 未触碰 `IDENTITY_VERSION` |
| SHA-256 算法不变 | `_sha256` / `finding_id_from_logical_key` 未改 |
| POSIX 合法路径历史 ID 不变 | F-58 硬编码基线 `afid1:5c469bfb…`、`afid1:3d6da32a…` 仍逐字通过 |
| F-58 场景全保留 | 既有 104 项全绿（含 2 原生 skip）；drive-绝对路径与 POSIX 分支零改动 |
| 不为 Windows 兼容降低 POSIX containment | POSIX 分支 `_resolve_real_no_loop` / `_contained` / commonpath 完全保留 |
| Drive 根产生相同历史 ID | 相对工件 `m/src/main/java/com/example/biz/A.java` 在 `C:/proj` 与 `/proj` 下均得 `afid1:3d6da32a…` |

## 6. 测试矩阵（test_finding_normalizer.py，+149 行 / +12 项）

新增 `WindowsRelativePathIdentityTests`（F-59），对应任务卡 §5 十二项：

| # | 测试 | POSIX 状态 |
|---|---|---|
| 1 | `test_f59_win_relative_file` | PASS（词法） |
| 2 | `test_f59_win_nested_relative` | PASS（词法） |
| 3 | `test_f59_win_relative_parent_escape` | PASS（词法） |
| 4 | `test_f59_win_internal_file_symlink_native` | **NOT_VERIFIED**（skip，需 Windows Runner） |
| 5 | `test_f59_win_external_file_symlink_native` | **NOT_VERIFIED**（skip） |
| 6 | `test_f59_win_internal_dir_link_native` | **NOT_VERIFIED**（skip） |
| 7 | `test_f59_win_external_junction_native` | **NOT_VERIFIED**（skip） |
| 8 | `test_f59_win_different_drive` | PASS（词法） |
| 9 | `test_f59_win_unc` | PASS（词法） |
| 10 | `test_f59_four_checker_real_relative_fixtures` | PASS（词法 + afid1 一致性） |
| 11 | `test_f59_win_cwd_stability` | PASS |
| 12 | `test_f59_afid1_baseline_consistency` | PASS |

Normalizer 全量：**Ran 116 tests · OK (skipped=6)** = 104 旧（82 原始 + 22 F-58）+ 12 F-59；skip = 2 F-58 原生 + 4 F-59 原生。

## 7. 回归

| 套件 | 结果 | 基线 |
|---|---|---|
| Architecture | 48 OK | 48 ✓ |
| Mapper | 103 OK | 103 ✓ |
| Health | 72 OK | 72 ✓ |
| Asset | 138 OK | 138 ✓ |
| Config | 80 OK | 80 ✓ |
| 合并 canonical 六模块 | **Ran 557 · OK (skipped=6)** | 545 + 12 ✓ |
| Gate test | 9/10 PASS（S6 既有 BLOCKED） | 同基线 |
| Gate CI | gitleaks PASS / build FAIL / OVERALL BLOCKED | 与 base 逐项一致（环境态，非本轮引入） |
| Ad-hoc 真实子进程 | **30/30 ALL_PASS · exit 0** | 独立脚本，非 suite green |

Ad-hoc 脚本：`~/.hermes/cache/scratch/p2e13_adhoc.py`（真实 tempfile / 子进程，覆盖词法 containment、四 Checker afid1 一致性、历史基线、cwd 稳定性；原生 symlink/Junction 标 NOT_VERIFIED）。

## 8. NOT_VERIFIED 清单（需真实 Windows Runner）

- F-59 #4 内部文件符号链接真实目标校验
- F-59 #5 外部文件符号链接真实拒绝
- F-59 #6 内部目录链接真实目标校验
- F-59 #7 外部 Junction 真实拒绝
- F-58 #16/#17 原生文件符号链接 / Junction（沿用）

POSIX 上以上均以 `skipTest("NOT_VERIFIED: …")` 如实标记；`_windows_contained` 与原生 `os.path.realpath` 分支仅在 `os.name == "nt"` 执行。**未**把 POSIX 的 PureWindowsPath 词法模拟冒充 Windows 原生验证。

## 9. 未解决问题 / 边界

- Windows 原生真实符号链接 / Junction 行为正确性需在 Windows Runner 复跑（本机 POSIX 无法执行）。
- Gate CI build FAIL / 多 Checker BLOCKED 为环境结构性原因（无配置目标项目），与 base 状态映射逐项一致，非本轮回归。
- 词法 Windows 测试在 POSIX 仅证明 PureWindowsPath 语义；原生真实文件系统 containment 待 Windows 验收。

## 10. 修改范围与 Git 纪律

- 仅改：`.aegis/core/finding/identity.py`、`.aegis/tests/test_finding_normalizer.py`、本报告。
- 未改：四 Checker / Schema / Loader·Validator·Models / Gate / Baseline 正式文件 / .gitignore / Hook·CI / 37 条规则。
- `git diff --check` CLEAN；无冲突标记；变更仅限 2 个允许代码文件（217 insertions, 3 deletions）。
- 独立提交 `fix(aegis): support Windows relative finding paths`；未 amend `eb31801`/`ef5b5e5`；未改 main；未推送 / 合并 / 创建 Tag。
- 完成后停止，等待独立验收；未进入 P2-E.2。