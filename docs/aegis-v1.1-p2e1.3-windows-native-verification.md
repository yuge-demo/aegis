# AEGIS v1.1 — P2-E.1.3 Windows Native Final Verification

- 任务卡：P2-E.1.3 Windows Native Final Verification（含 F-60）
- Path fix：`eb318013b0c27473e814e7414f3bcdf2fc02ff67`（F-58）
- F-59 fix：`1a7c2a206d9949196a808b768b9f6b6438c309e6`；Documentation：`ef5b5e54e047cfd001258ccd835997c2bf9cb899`
- 验证时 HEAD：`a23a2c1d50a2967b61619419c9f9a579ac15a2dd`
- 分支：`feature/aegis-v1.1-project-aware-governance`
- 性质：**纯验证**，未修改任何生产代码（`git diff HEAD -- .aegis/core .aegis/tests` 为空）。

---

## 1. 环境确认（§1）

| 项 | 实测值 |
|---|---|
| `os.name` | `posix` |
| `sys.platform` | `darwin` |
| `platform.platform()` | `macOS-15.0.1-arm64-arm-64bit` |
| Python | `3.10.5` |
| 内核 | `Darwin 24.0.0 … RELEASE_ARM64_T6030 arm64` |
| HEAD | `a23a2c1d50a2967b61619419c9f9a579ac15a2dd` |
| 分支 | `feature/aegis-v1.1-project-aware-governance` |
| 工作区 | TRACKED_CLEAN（仅历史 untracked 运行态/报告） |
| main / Tag `aegis-v1.0.0` | `668b296f2481a1de325319a523125721aaa2cf1e`（未动） |

**结论：当前环境不是 Windows（macOS / POSIX）。** 按任务卡 §1，**停止 Windows 原生验证**：`cmd /c mklink /J`、Windows 真实符号链接 / Junction 创建与真实目标校验在本机**不可执行**，全部标记 **NOT_VERIFIED**。**未**用 POSIX 模拟冒充 Windows Native PASS。

## 2. Windows Native PASS

**无。** 本机非 Windows，无任何原生 Junction / 符号链接场景可真实执行。下列原生项均为 NOT_VERIFIED（见 §4），不以 POSIX 词法结果替代。

## 3. POSIX Lexical PASS（可在本机真实执行，明确标注为词法证据）

### 3.1 四 Checker 真实工件兼容（§5，project_root = `C:/work/project`）

新鲜临时脚本 `…/T/hermes-verify-nv653meo.py` → **`POSIX_LEXICAL_VERIFICATION 21/21 ALL_PASS · exit 0`**（已清理）。逐项：

| Checker | EXACT/DERIVED 数 | errors | resource_path 洁净 | afid1（Drive根 == POSIX根 == 无根） |
|---|---|---|---|---|
| Architecture | 47 | () | ✓ | 一致 |
| Mapper | 5 | () | ✓ | 一致 |
| Health | 1 | () | ✓ | 一致 |
| Asset | 7 | () | ✓ | 一致 |

- 合法项目相对路径在 Drive 根下正常生成 EXACT / DERIVED 身份（非手工绝对路径，用真实 fixture 相对路径）。
- 所有非空 resource_path 均为项目相对 POSIX（无 leading `/`、无 `:`、无反斜杠、无 `..`）。
- **项目外路径 → UNKNOWN**：`/etc/passwd`、`C:/other/A.java`、`../escape.txt`、`D:/work/project/A.java` 在 `C:/work/project` 下均 None。
- **不同 cwd ID 稳定**：两个不同临时 cwd 下 arch afid1 集合完全一致（47 项）。
- **Drive 根与合法路径身份兼容**：相对工件 `m/src/main/java/com/example/biz/A.java` 在 `/proj` 与 `C:/proj` 下均得 `afid1:3d6da32aa445bdff6d5aa169d46f1597ae841fac18840bb57d2942856472a9fd`。
- **历史 afid1 基线不变**（真实 ID，当前生产代码实测匹配）：
  - arch（project_id=`fixture-project`, source_artifact=`arch.json`）→ `afid1:5c469bfb04b32af23602118b432db571d4cfe122182bd5fbf730113b8207e5bf` ✓
  - arch-file（file=`/proj/m/src/main/java/com/example/biz/A.java`, project_root=`/proj`）→ `afid1:3d6da32aa445bdff6d5aa169d46f1597ae841fac18840bb57d2942856472a9fd` ✓
  - POSIX 默认根四 Checker 基线共 60 ID（47/5/1/7）✓
- 注：POSIX 绝对 file（`/proj/m/…`）在 Drive 根下 → None 属**正确**跨命名空间拒绝（非回归）；Drive 兼容须用相对 / drive-绝对路径表达。

### 3.2 F-59 相对路径包含（词法）

`normalize_rel_path("src/A.java","C:/proj")` → `src/A.java`；嵌套、`..` 越界拒绝、异 Drive 拒绝、UNC 拒绝、drive-绝对（F-58）保留、POSIX 保留——均词法 PASS（见 §6 normalizer 116）。

## 4. NOT_VERIFIED（需真实 Windows Runner，本机不可执行）

| 场景 | 任务卡 | 状态 | 原因 |
|---|---|---|---|
| 项目内目录 Junction（`cmd /c mklink /J`） | §2 | NOT_VERIFIED | 非 Windows，mklink 不可用 |
| 指向项目外目录 Junction → UNKNOWN | §2 | NOT_VERIFIED | 同上 |
| 内部文件符号链接 | §3 | NOT_VERIFIED | 非 Windows 原生链接语义 |
| 外部文件符号链接 | §3 | NOT_VERIFIED | 同上 |
| 内部目录符号链接 | §3 | NOT_VERIFIED | 同上 |
| 外部目录符号链接 | §3 | NOT_VERIFIED | 同上 |
| F-59 #4/#5/#6/#7 原生真实目标校验 | normalizer | NOT_VERIFIED（skipTest） | POSIX 主机 |
| F-58 #16/#17 原生文件符号链接 / Junction | normalizer | NOT_VERIFIED（skipTest） | POSIX 主机 |

- 未把普通目录符号链接测试冒充 Junction 测试；Junction 专指 `mklink /J`，本机无法创建。
- 清理纪律（仅删 Junction 本身、不删目标）只能在真实 Windows 验收时执行；本机无 Junction 创建，无清理对象。
- normalizer 中 6 个 skip = 2 F-58 原生 + 4 F-59 原生，**如实标 NOT_VERIFIED，不计为 PASS**。

## 5. F-60：Drive-relative 路径（§4）——确认失败，待授权修复

### 5.1 复现（当前生产代码，POSIX 词法实测）

| 输入 | 当前返回 | 预期 |
|---|---|---|
| `normalize_rel_path("C:foo", "C:/proj")` | **`'foo'`** ❌ | `None`（UNKNOWN） |
| `normalize_rel_path("C:foo\\bar", "C:/proj")` | **`'foo/bar'`** ❌ | `None` |
| `normalize_rel_path("C:", "C:/proj")` | `None` ✓ | `None` |
| `normalize_rel_path("D:bar", "C:/proj")` | `None` ✓ | `None`（异盘） |
| `normalize_rel_path("C:../x", "C:/proj")` | `None` ✓ | `None`（越界） |

`C:foo` 是 **Windows drive-relative 路径**（盘符冒号后无斜杠），其解析依赖 Windows 该盘的当前工作目录（per-drive cwd），**不是**普通相对路径，containment 无法确认 → 必须 UNKNOWN。当前实现错误地接受并伪造身份。

### 5.2 根因（源码级）

`identity.py` `normalize_rel_path`：`C:foo` 不匹配 drive-absolute 正则 `^[A-Za-z]:/`（冒号后非 `/`），落入 drive-root 分支 → `_windows_root_relative("C:foo","C:/proj")`。该函数 `full = pr / path_slashed`，而 `PureWindowsPath("C:/proj") / "C:foo"` = `PureWindowsPath("C:\\proj\\foo")`——PureWindowsPath join 把同盘 drive-relative 的 `C:foo` 当作普通段 `foo` 拼到根下，`full.relative_to(pr)` = `foo`，于是伪造出项目相对身份 `foo`。实测：`pr/'C:foo' = 'C:\\proj\\foo'  rel=foo`。

### 5.3 最小修复方案（已在隔离 scratch 验证，**未改生产代码，等待授权**）

在 `normalize_rel_path` 计算出 `slashed` 后、drive-absolute 分支前，新增 drive-relative 拒绝守卫：

```python
# F-60: Windows drive-relative path (drive colon NOT followed by slash, e.g.
# "C:foo") resolves against the per-drive current directory, which cannot be
# verified -> UNKNOWN. Does not affect drive-absolute (C:/...) or relative paths.
if re.match(r"^[A-Za-z]:(?!/)", slashed):
    return None
```

隔离验证（`proposed` 包装当前生产函数，仅加该守卫）：
- F-60 拒绝：`C:foo`→None、`C:foo\bar`→None（`C:`/`D:bar`/`C:../x` 本就 None）。
- **合法路径全保留**（current == proposed）：`src/A.java`@`C:/proj`、`a/b/c/D.java`@`C:/work/project`、`C:/proj/src/A.java`@`C:/proj`、`src/A.java`@`/work/project`、`../escape.txt`@`C:/proj`→None、`D:/proj/A.java`@`C:/proj`→None。
- **afid1 算法与合法路径身份不变**：四 Checker fixture 均为普通相对路径（无 drive-relative），基线 60 ID 不受影响；真实历史基线 `5c469bfb04b32af2…`/`3d6da32aa445bdff…` 不变。
- 正则 `^[A-Za-z]:(?!/)` 对 drive-absolute（`C:/…`，冒号后是 `/`）负向前瞻失败 → 不误伤；对无盘符相对路径不匹配 → 不误伤。

**按 §7：F-60 确认失败 → 仅报告复现与最小修复方案，等待授权后再改生产代码。本轮未应用。**

## 6. 完整测试（§6，退出码）

| 套件 | 结果 | 退出码 |
|---|---|---|
| Normalizer 全量 | Ran 116 · OK (skipped=6) | 0 |
| Architecture | Ran 48 · OK | 0 |
| Mapper | Ran 103 · OK | 0 |
| Health | Ran 72 · OK | 0 |
| Asset | Ran 138 · OK | 0 |
| Config | Ran 80 · OK | 0 |
| 合并 canonical 六模块 | Ran 557 · OK (skipped=6) | 0 |

- 所有历史测试保留（116 = 82 原始 + 22 F-58 + 12 F-59）。
- 6 个 skip 为 Windows 原生项在 POSIX 的 NOT_VERIFIED（§4），**非**以 SKIP 冒充 PASS；任务卡「Windows 原生测试必须实际执行」只能在真实 Windows Runner 满足，本机如实标 NOT_VERIFIED。

## 7. Git 状态（§7）

| 项 | 值 |
|---|---|
| HEAD | `a23a2c1d50a2967b61619419c9f9a579ac15a2dd` |
| 分支 | `feature/aegis-v1.1-project-aware-governance` |
| main | `668b296f2481a1de325319a523125721aaa2cf1e`（未动） |
| Tag `aegis-v1.0.0` | `668b296f2481a1de325319a523125721aaa2cf1e`（未动） |
| 生产代码 diff | 空（纯验证） |
| 工作区 | TRACKED_CLEAN |
| amend / push / merge / Tag | 均未执行 |

本报告作为独立 docs 提交（仅新增文档，无生产代码改动）。F-60 修复待授权，未应用。

## 8. 结论与待办

- **Windows Native PASS：无**（环境非 Windows，原生验证停止）。
- **POSIX Lexical PASS：** 四 Checker 兼容 21/21、F-59 相对包含、完整套件 557 OK（退出码全 0）。
- **NOT_VERIFIED：** 全部 Junction / 符号链接原生场景（需 Windows Runner）。
- **F-60：确认失败**（`C:foo`→`'foo'`），根因与最小修复方案已给出，**等待授权**。
- 完成后停止，等待独立验收；**未进入 P2-E.2**。

### 独立验收需在真实 Windows Runner 复跑
1. `cmd /c mklink /J` 项目内 / 外目录 Junction（内→识别、外→UNKNOWN、不读外目标内容、清理仅删 Junction）。
2. 四类符号链接（内/外 × 文件/目录）；权限/开发者模式不允许者单独 NOT_VERIFIED。
3. F-60 修复授权后应用最小守卫并复跑全套件 + 原生项（不得 SKIP 代替 PASS）。
4. 四 Checker 真实工件 `C:/work/project` 原生 EXACT/DERIVED + 历史 afid1 基线。