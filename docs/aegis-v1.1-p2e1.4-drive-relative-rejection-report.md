# AEGIS v1.1 — P2-E.1.4 Drive-relative Path Rejection Report

## 1. Summary

- Task: P2-E.1.4 — Windows Drive-relative Path Rejection
- Finding: F-60
- Base commit: `d31e11edf550d13211fe3ba68d43ccbffbeaa0a3`
- Fix commit: `ac95595ccdf4e456a22d6dc99988aa7332c65d61`
- Parent: `d31e11edf550d13211fe3ba68d43ccbffbeaa0a3`
- Branch: `feature/aegis-v1.1-project-aware-governance`
- Risk: LOW–MEDIUM
- Result: implemented, committed independently, and verified.

The change rejects Windows Drive-relative paths such as `C:foo`. Such paths are interpreted relative to the process' per-drive current directory and therefore cannot be treated as deterministic project-relative paths for Finding Identity.

## 2. Reproduction and Root Cause

Before the fix, `normalize_rel_path("C:foo", "C:/proj")` was routed through `_windows_root_relative()`. `PureWindowsPath` could interpret the Drive-relative input in relation to the supplied Drive root, producing `foo` instead of an UNKNOWN result.

The same ambiguity applies to forms such as:

- `C:foo`
- `C:foo/bar`
- `C:`
- `C:../x`
- `c:Foo\\bar`

These are not Drive-absolute paths. Their meaning can depend on the current directory associated with that drive, so accepting them risks host- or session-dependent identity.

## 3. Minimal Fix

`identity.py` now rejects Drive-relative syntax before the absolute-Drive and project-relative routing branches:

```python
if re.match(r"^[A-Za-z]:(?!/)", slashed):
    return None
```

This is intentionally a routing guard, not a change to the Windows path resolver or the `afid1` hashing algorithm.

Preserved behavior:

- `C:/proj/src/A.java` under `C:/proj` → `src/A.java`
- `src/A.java` under `C:/proj` → `src/A.java`
- Existing POSIX path normalization remains unchanged.
- Existing F-58/F-59 containment behavior remains unchanged.
- `identity_version`, canonical serialization, SHA-256, and historical `afid1` values remain unchanged.

## 4. Regression Tests

Added `WindowsRelativePathIdentityTests.test_f60_drive_relative_paths_rejected`.

It verifies:

1. Drive-relative `C:foo` is rejected.
2. Nested Drive-relative `C:foo/bar` is rejected.
3. Bare `C:` is rejected.
4. Parent-relative `C:../x` is rejected.
5. Lowercase-drive/backslash form is rejected.
6. The same ambiguous syntax is rejected without a project root.
7. The same ambiguous syntax is rejected with a POSIX project root.
8. Drive-absolute paths remain valid.
9. Ordinary project-relative paths under a Drive root remain valid.

## 5. Verification Evidence

### 5.1 Focused suite

Command:

```bash
python3 -m unittest discover -s .aegis/tests -t .aegis -p test_finding_normalizer.py
```

Result:

- 117 tests
- 117 passed, 0 failures, 0 errors
- 6 skipped
- Exit 0

The six skips are the existing Windows-native file/directory symlink and Junction checks. The execution host is POSIX; these skips are NOT_VERIFIED, not native Windows PASS.

### 5.2 Cross-module regression

The six canonical test modules were executed separately with the repository's unittest discovery entry point:

| Module | Tests | Result |
|---|---:|---|
| Finding Normalizer | 117 | OK, 6 skipped |
| Architecture | 48 | OK |
| Mapper | 103 | OK |
| Health | 72 | OK |
| Asset | 138 | OK |
| Project Config | 80 | OK, 1 skipped |
| **Total** | **558** | **OK, 7 skipped** |

The Project Config skip is the existing root-permissions test, which skips when run as root. The combined all-tests `unittest discover` invocation exceeded the execution window in this environment; therefore the evidence above is reported as six individually executed canonical module runs, not as one aggregate process.

### 5.3 Ad-hoc verification

A temporary `hermes-verify-p2e14-*.py` script was created in the OS temporary directory, executed, and removed.

Result: **19/19 ALL_PASS, exit 0**.

Coverage:

- Drive-relative forms rejected.
- Drive-absolute path preserved.
- Ordinary relative path preserved.
- Parent escape and different Drive rejected.
- Architecture, Mapper, Health, and Asset real fixture IDs match between Windows Drive-root and POSIX-root normalization.
- All four fixture normalizations have no errors.

### 5.4 Static and diff checks

- `py_compile` for `identity.py` and `test_finding_normalizer.py`: PASS.
- `git diff --check`: PASS.
- No production SHA-256 or `afid1` algorithm change.
- No Checker, Schema, Gate, Baseline, Hook, CI, or rule-registry changes in the task commit.

## 6. Windows Native Verification Boundary

The current execution host is POSIX. This task verifies the syntax rejection and cross-platform fixture identity behavior, but does not upgrade the outstanding Windows-native symlink/Junction checks to PASS.

Still NOT_VERIFIED pending a real Windows runner:

- Windows file symlink target containment.
- Windows directory symlink target containment.
- Windows Junction target containment.

## 7. Git Discipline

Fix commit:

`ac95595ccdf4e456a22d6dc99988aa7332c65d61` — `fix(aegis): reject Windows drive-relative finding paths`

- Parent is `d31e11e`.
- Only `.aegis/core/finding/identity.py` and `.aegis/tests/test_finding_normalizer.py` were staged in the fix commit.
- No amend, merge, push, or tag creation.
- `main` and `aegis-v1.0.0` remain at `668b296`.
- The snapshot's unrelated Hook/CI permission-only diffs, runtime state directory, and untracked P2-E Gate 1 assessment were not staged or modified by this task.

## 8. Conclusion

F-60 is fixed with a minimal guard. Drive-relative paths now return UNKNOWN (`None`) rather than receiving a misleading project-relative identity. Drive-absolute and ordinary project-relative paths retain their existing behavior, and all four Checker fixture identities remain compatible across Drive-root and POSIX-root normalization.

P2-E.1.4 is complete. Windows-native symlink/Junction verification remains explicitly NOT_VERIFIED until executed on a real Windows runner. P2-E.2 has not been started.
