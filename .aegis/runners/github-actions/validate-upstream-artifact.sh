#!/usr/bin/env bash
# AEGIS WP-05 FINAL P0-B — fail-closed upstream-artifact data validation (T6.1/T7.4).
#
# The upstream `aegis-pr-scan` artifact is UNTRUSTED data. After download into an
# isolated dir (outside the workspace), this guard accepts ONLY whitelisted data
# filenames and refuses anything that could execute or escape:
#   * any symlink (file or dir) anywhere in the tree;
#   * any entry other than the whitelisted data files;
#   * any subdirectory (the artifact must be a flat data payload);
#   * missing required data files (fail-closed, never a silent skip).
# The artifact is NEVER executed, sourced, or unpacked into the trusted core.
#
# Usage: validate-upstream-artifact.sh <isolated-dir>
# Exit: 0 = pure data verified; 1 = refused (fail-closed).
set -euo pipefail

refuse() { echo "AEGIS_UPSTREAM_ARTIFACT_REFUSED: $1" >&2; exit 1; }

dir="${1:-}"
[ -n "$dir" ] || refuse "no artifact dir argument"
[ -d "$dir" ] || refuse "artifact dir missing: $dir"

# Reject symlinks anywhere (zip-slip / symlink redirect into trusted tree).
if find "$dir" -type l | grep -q .; then
  refuse "symlink present in upstream artifact"
fi

# Reject subdirectories: the payload must be flat data files only.
if find "$dir" -mindepth 1 -type d | grep -q .; then
  refuse "unexpected subdirectory in upstream artifact"
fi

# Whitelist: ONLY these data filenames may exist. Anything else (scripts,
# configs, nested payloads) is refused.
allowed="changed-files.txt change.diff"
while IFS= read -r f; do
  base="$(basename "$f")"
  case " $allowed " in
    *" $base "*) : ;;
    *) refuse "non-whitelisted artifact entry: $base" ;;
  esac
done < <(find "$dir" -mindepth 1 -type f)

# Required data must be present (missing artifact => fail-closed, T7.4).
for req in $allowed; do
  [ -f "$dir/$req" ] || refuse "required data file missing: $req"
done

echo "AEGIS_UPSTREAM_ARTIFACT_OK: $dir (pure data: $allowed)"