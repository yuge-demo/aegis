# AEGIS v1.1 — P2-E.1.2 交付报告
# Cross-platform Finding Path Identity Integrity（F-58）

- **任务**：修复 F-58，确保 Finding Identity 路径规范化在 POSIX 与 Windows 下都有可靠的项目根边界检查。
- **Risk**：LOW-MEDIUM
- **Base Commit**：`94f840a`（P2-E.1.1）
- **Branch**：`feature/aegis-v1.1-project-aware-governance`
- **修改文件**：`.aegis/core/finding/identity.py`、`.aegis/tests/test_finding_normalizer.py`、本报告。
- **未触碰**：四个 Checker、Schema、Loader/Validator/Models、Gate、Baseline 正式文件、`.gitignore`、Hook/CI、37 条规则。

---

## 0. Git 核查（§1）

| 项 | 结果 |
|---|---|
| HEAD（实施前） | `94f840ad027dceb320a32b0651ab8f649fcf7cc6` = base ✓ |
| branch | `feature/aegis-v1.1-project-aware-governance` ✓ |
| git status | 仅 untracked：`.aegis/.aegis/`（gate 运行态）、`docs/aegis-v1.1-p2e-gate1-baseline-assessment.md`（历史报告）；无他会话 tracked 改动 ✓ |
| main | `668b296f2481a1de325319a523125721aaa2cf1e`（未动）✓ |
| aegis-v1.0.0 Tag | `668b296f2481a1de325319a523125721aaa2cf1e`（未动）✓ |
| 94f840a 为当前基础 | `git merge-base --is-ancestor 94f840a HEAD` → ANCESTOR_OK ✓ |

无 amend / reset / checkout 清理 / main 修改 / Tag 修改。

---

## 1. F-58 修复前证据（§2，base `94f840a` 实测）

临时多目录夹具（`project` / `project-other` / `external`，含外部目录符号链接 `extlink`、内部 `intlink`、嵌套 `nested→extlink→external`、循环 `loopa↔loopb`），对 base 代码逐项调用 `normalize_rel_path`：

| 场景 | base 返回 | 期望 | 判定 |
|---|---|---|---|
| **A** 相对 project_root（`"project"`）+ 外部符号链接 `extlink/f.txt` | `'extlink/f.txt'` | None | **缺陷**：相对 root 跳过 containment |
| **A2** root=`"."` + 外部符号链接 | `'extlink/f.txt'` | None | **缺陷**：同上 |
| **B** Windows Drive `C:/project/extlink/f.txt` + Junction | `'extlink/f.txt'`（纯词法） | 真实目标校验 | **缺口**：POSIX 无原生 Junction 校验，须标 NOT_VERIFIED |
| **C** UNC `\\server\share\f.txt` | `None` | None | 已正确 |
| **D** 项目外绝对路径 | `None` | None | 已正确 |
| **E** `/project-other/f.txt` vs root `/project`（绝对） | `None` | None | 已正确（realpath+分隔符） |
| **E3** `../project-other/f.txt` 越界 | `None` | None | 已正确 |
| 嵌套符号链接越界 `nested/f.txt` | `None` | None | 已正确 |
| **符号链接循环** `loopa/f.txt` | `'loopa/f.txt'` | None | **缺陷**：`os.path.realpath` 对循环不报错，词法通过 |
| 内部符号链接 `intlink/f.txt` | `'intlink/f.txt'` | 词法保留 | 已正确（须保 ID 兼容） |

**根因**：
1. 旧相对路径分支仅当 `root.startswith("/")` 才做 realpath containment；相对 root（`"project"`/`"."`）完全跳过校验 → 外部符号链接被当作项目内（A/A2）。
2. 旧实现用 `os.path.realpath`，对符号链接循环返回词法路径而不报错 → 循环漏判。
3. Windows Drive 分支 `_relative_under_drive` 纯 `posixpath.relpath` 词法计算，无真实目标校验，且在 POSIX 上无法验证 Junction。

---

## 2. 统一 Project Root 锚定（§3）

新增 `_anchor_absolute_root(root, root_anchor)`：
- **绝不使用 `os.getcwd()`**，不从机器环境推断项目身份。
- 绝对 root → `_resolve_real_no_loop(root)` 直接解析。
- 相对 root → **仅**通过显式已验证锚点 `root_anchor`（如配置文件所在目录，绝对）解析：`realpath(join(anchor, root))`。
- 相对 root 且无已验证锚点 → 返回 `None`（UNKNOWN），不猜测、不把任意相对路径当可信根。

`normalize_rel_path` 新增 keyword-only 参数 `root_anchor`（默认 None）。现有调用方传绝对 root 或 None，行为与 ID 完全兼容；相对 root 无锚点时一律 UNKNOWN（修复 A）。

---

## 3. POSIX 路径边界（§4）

新增 `_resolve_real_no_loop(path)`：对**绝对**路径逐分量解析符号链接（含嵌套与父目录链接），用 `seen_links` 集合 + 256 跳上限检测循环；循环 → `None`。非存在分量按词法解析，保证普通相对工件路径在确定 root 下 ID 稳定。全程 cwd 无关。

新增 `_contained(real_root, real_p)`：用 `os.path.commonpath` 做**分量级** containment，**非裸字符串 startswith**：
- `/project-other` 不被识别为 `/project` 子目录（`commonpath(["/project","/project-other/x"])="/"` ≠ `/project`）。
- `real_p == real_root` → False（根本身不算内部路径）。
- 不同 Drive / 绝对相对混合 → `ValueError` → False。

逐条满足：
1. 绝对路径检查项目根内 ✓ 2. 真实路径解析符号链接 ✓ 3. 外部文件符号链接 UNKNOWN ✓ 4. 外部目录符号链接 UNKNOWN ✓ 5. 嵌套链接逐层验证 ✓ 6. `../` 越界 UNKNOWN ✓ 7. 不以 startswith 为唯一判据 ✓ 8. `/project-other` 混淆防护 ✓ 9. 内部符号链接正常（词法保留）✓ 10. 符号链接循环 UNKNOWN ✓。

返回逻辑身份路径保持**项目根相对 POSIX 格式**；合法内部符号链接保留既有词法路径语义，不擅自改变历史 Finding ID。

---

## 4. Windows 路径边界（§5）

新增 `_windows_drive_relative(path_slashed, root)`，用 `PureWindowsPath` 原生路径语义：
- Drive 字母比较 `.lower()` 遵循 Windows 文件系统语义（大小写不敏感）。
- 路径分量**保留大小写**（不 lower）。
- 不同 Drive → None；POSIX root 无法包含 Drive 路径 → None；Drive 根路径处理（`C:/` 与 `C:/proj` 自身 → None）。
- UNC（`//server/share`）在入口明确识别 → None。
- 词法归属用 `PureWindowsPath.relative_to`（非裸前缀比较）。
- **真实文件系统归属**：`os.name == "nt"` 时用 `os.path.realpath` 校验真实符号链接 / Junction 目标；POSIX 上该真实目标校验 **NOT_VERIFIED**，仅施加纯词法 Drive 语义，绝不冒充 Windows 原生验证。

区分「词法路径归属」与「真实文件系统路径归属」：前者 PureWindowsPath 处处可测；后者仅原生 Windows 可执行。

---

## 5. 符号链接与 Junction

- POSIX 文件/目录/嵌套符号链接：`_resolve_real_no_loop` 全解析后 `_contained` 判定；外部 → UNKNOWN，内部 → 词法保留。
- 符号链接循环：`seen_links` 命中 → UNKNOWN（修复 base 漏判）。
- Windows 文件符号链接 / 目录 Junction：原生 Windows 走 realpath 真实目标校验；POSIX 标 NOT_VERIFIED（见 §7）。

---

## 6. afid1 兼容证明（§6，硬性约束）

修复前在 base `94f840a` 捕获合法项目内路径基线 ID，修复后逐一比对：

| 用例 | logical_key.resource_path | 基线 finding_id | 修复后 |
|---|---|---|---|
| arch fixture F0 | `platform/core/src/main/java/com/example/core/CoreOther.java` | `afid1:5c469bfb…07e5bf` | **MATCH** |
| asset missing_fixture | `data/x.csv` | `afid1:21d56b59…72baaf` | **MATCH** |
| arch 绝对路径 `/proj/m/…/A.java` 归一 | `m/src/main/java/com/example/biz/A.java` | `afid1:3d6da32a…72a9fd` | **MATCH** |

`ALL_COMPATIBLE=True`。`logical_key` / `identity_version`（`aegis-finding-id/1`）/ `afid1` 生成算法 / `finding_id` 均不变；不重新生成历史 Finding。测试 `test_f58_id_matches_94f840a_baseline` 固化此三项基线。

项目外 / 无法验证路径：`identity_quality=UNKNOWN`、`finding_id=None`（不可自动匹配）、原始路径保留为 Evidence/raw、机器绝对路径不入 `logical_key`（`test_f58_external_no_exact_derived_id` 验证）。

---

## 7. 测试矩阵（§7）

原有 **82 项全部保留**，新增 **22 项**（`CrossPlatformPathBoundaryTests`），合计 **104**。

| # | 类别 | 测试 | 结果 |
|---|---|---|---|
| 1 | POSIX | 绝对项目根正常路径 | PASS |
| 2 | POSIX | 项目内文件符号链接（词法保留） | PASS |
| 3 | POSIX | 项目内目录符号链接（词法保留） | PASS |
| 4 | POSIX | 外部文件符号链接 → UNKNOWN | PASS |
| 5 | POSIX | 外部目录符号链接 → UNKNOWN | PASS |
| 6 | POSIX | 嵌套链接越界 → UNKNOWN | PASS |
| 7 | POSIX | 符号链接循环 → UNKNOWN | PASS |
| 8 | POSIX | `../` 越界 → UNKNOWN | PASS |
| 9 | POSIX | `/project-other` 前缀混淆 → UNKNOWN | PASS |
| 10 | POSIX | 相对 root 无锚点 → UNKNOWN；有锚点强制 containment | PASS |
| 11 | POSIX | cwd 变化后 ID 稳定 | PASS |
| 12 | Windows | 同盘符内部路径 | PASS |
| 13 | Windows | 不同盘符 → UNKNOWN | PASS |
| 14 | Windows | Drive 根路径 → UNKNOWN | PASS |
| 15 | Windows | UNC → UNKNOWN | PASS |
| 16 | Windows | 文件符号链接真实目标（原生） | **NOT_VERIFIED**（POSIX skip） |
| 17 | Windows | 目录 Junction 真实目标（原生） | **NOT_VERIFIED**（POSIX skip） |
| 18 | Windows | 大小写语义（盘符不敏感/分量保留） | PASS |
| 16/17 | Windows | 纯词法 Drive 语义（POSIX 可执行证据，非原生声称） | PASS |
| 19 | 跨平台 | Unicode NFC | PASS |
| 20 | 跨平台 | 合法项目内路径 ID 与 94f840a 基线一致 | PASS |
| 21 | 跨平台 | 外部路径不能生成 EXACT/DERIVED ID | PASS |

`python3 -m unittest tests.test_finding_normalizer` → **Ran 104 tests · OK (skipped=2)**。2 项 skip 即 Windows 原生 NOT_VERIFIED，非失败、非弱化。

---

## 8. 回归（§8）

| 套件 | 结果 |
|---|---|
| Finding Normalizer | **104 OK（skipped=2 NOT_VERIFIED）** |
| Architecture | **48 OK** |
| Mapper | **103 OK** |
| Health | **72 OK** |
| Asset | **138 OK** |
| Config | **80 OK** |
| Gate test | **9/10 PASS**（唯一 `S6_complexity_growth` BLOCKED，与 base 逐项相同，历史态） |
| Gate CI | gitleaks PASS / build FAIL / arch·baseline·asset·mapper·health BLOCKED / OVERALL BLOCKED —— 与 base `94f840a` **逐项相同**（P2-E.1.1 已用 detached worktree 证明为环境态：框架仓自身无 `.aegis/aegis-project.yaml`，asset 自扫 CONFIG_NOT_FOUND；非本轮引入） |
| Git Diff Check | `git diff --check 94f840a` → **DIFF_CHECK_CLEAN**；无冲突标记 |
| 独立 ad-hoc | `p2e12_adhoc.py` 真实子进程 → **24/24 ALL_PASS · exit 0** |

**suite green 与 ad-hoc 区分**：canonical suite（104 + 48/103/72/138/80）为 unittest 套件绿；ad-hoc 为独立脚本临时夹具实证，二者分别举证，不互相冒充。

---

## 9. Windows NOT_VERIFIED 项（如实记录）

POSIX 宿主（`os.name == "posix"`）无法执行 Windows 原生能力，以下两项**真实目标校验**标记 NOT_VERIFIED（测试以 `skipTest("NOT_VERIFIED: …")` 如实记录，不计为 PASS）：
- `test_f58_win_file_symlink_native`：Windows 文件符号链接真实目标 containment。
- `test_f58_win_dir_junction_native`：Windows 目录 Junction 真实目标 containment。

生产代码在 `os.name == "nt"` 分支用 `os.path.realpath` 执行上述真实校验；POSIX 仅运行 `PureWindowsPath` 纯词法语义（`test_f58_win_pure_lexical_not_native_claim` 提供可执行证据），**绝不把 POSIX 上的 Windows 字符串模拟冒充原生验证**。

---

## 10. Git Commit（§10）

独立提交：`fix(aegis): enforce cross-platform finding path boundaries`
- 仅显式暂存本任务文件（identity.py、test_finding_normalizer.py、本报告）。
- 不 amend `94f840a`；不修改 main；不合并；不推送；不创建 Tag。
- Commit hash：`eb318013b0c27473e814e7414f3bcdf2fc02ff67`（`git log -1`；本行由后续 docs 提交回填，未 amend 修复提交）。

---

## 11. 未解决问题

1. **Windows 原生 symlink/Junction 真实目标校验**在本 POSIX 宿主 NOT_VERIFIED；需在真实 Windows CI runner 上执行 `test_f58_win_*_native` 方可升级为 PASS。
2. **Gate CI OVERALL BLOCKED / build FAIL** 为框架仓环境态（无项目配置、asset 自扫 CONFIG_NOT_FOUND），与 base 逐项相同，非本任务范围；留待项目接入阶段处理。
3. **Gate test S6_complexity_growth BLOCKED** 为历史复杂度信号，与 base 相同；`identity.py` 本轮净增约 129 行（路径边界 helpers），属 F-58 必要实现，未触发新的跨模块依赖。
4. `root_anchor` 目前为可选能力，生产调用方仍传绝对 root；若未来需以相对 root + 配置目录锚定接入，需在 normalizer/adapters 层显式传入已验证锚点（本任务未改调用方，保 ID 兼容）。

---

**完成后停止，等待独立验收。未进入 P2-E.2。**
