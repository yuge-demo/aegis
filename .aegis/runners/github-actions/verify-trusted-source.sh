#!/usr/bin/env bash
# AEGIS WP-05 — fail-closed trusted-source guard.
#
# The trusted-gate job MUST execute only trusted-core code. This guard refuses
# to proceed when:
#   * AEGIS_TRUSTED_CORE_REF is unset (no pinned trusted source), or
#   * the checked-out HEAD equals the PR head SHA, or
#   * the checked-out HEAD equals the PR merge-commit SHA.
# Human environment approval is NOT a substitute for this check.
#
# Inputs (env): AEGIS_TRUSTED_CORE_REF, PR_HEAD_SHA, PR_MERGE_SHA (may be empty).
# Exit: 0 = trusted source verified; 1 = refused (fail-closed).
set -euo pipefail

ref="${AEGIS_TRUSTED_CORE_REF:-}"
if [ -z "$ref" ]; then
  echo "AEGIS_TRUST_SOURCE_REFUSED: AEGIS_TRUSTED_CORE_REF is unset" >&2
  exit 1
fi

head_sha="$(git rev-parse HEAD)"
pr_head="${PR_HEAD_SHA:-}"
pr_merge="${PR_MERGE_SHA:-}"

if [ -n "$pr_head" ] && [ "$head_sha" = "$pr_head" ]; then
  echo "AEGIS_TRUST_SOURCE_REFUSED: trusted core resolved to PR head $head_sha" >&2
  exit 1
fi
if [ -n "$pr_merge" ] && [ "$head_sha" = "$pr_merge" ]; then
  echo "AEGIS_TRUST_SOURCE_REFUSED: trusted core resolved to PR merge $head_sha" >&2
  exit 1
fi

echo "AEGIS_TRUST_SOURCE_OK: $head_sha (ref=$ref)"
