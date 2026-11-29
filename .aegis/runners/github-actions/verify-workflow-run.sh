#!/usr/bin/env bash
# AEGIS WP-05 FINAL P0-B — fail-closed workflow_run provenance guard (T6.4).
#
# A `workflow_run` event carries NO pull_request object, so the pull_request-era
# guard degrades to a ref-non-empty check. This guard validates the upstream run
# provenance strictly and refuses (fail-closed) when any anchor is missing or
# mismatched. Human environment approval is NOT a substitute.
#
# Inputs (env):
#   WR_RUN_ID        github.event.workflow_run.id
#   WR_REPO_ID       github.event.workflow_run.repository_id
#   WR_HEAD_SHA      github.event.workflow_run.head_sha
#   WR_HEAD_REPO     github.event.workflow_run.head_repository.full_name
#   WR_CONCLUSION    github.event.workflow_run.conclusion
#   EXPECTED_REPO_ID github.repository_id
#   EXPECTED_REPO    github.repository
# Exit: 0 = provenance verified; 1 = refused (fail-closed).
set -euo pipefail

refuse() { echo "AEGIS_WORKFLOW_RUN_REFUSED: $1" >&2; exit 1; }

run_id="${WR_RUN_ID:-}"
repo_id="${WR_REPO_ID:-}"
head_sha="${WR_HEAD_SHA:-}"
head_repo="${WR_HEAD_REPO:-}"
conclusion="${WR_CONCLUSION:-}"
expected_repo_id="${EXPECTED_REPO_ID:-}"
expected_repo="${EXPECTED_REPO:-}"

[ -n "$run_id" ] || refuse "workflow_run.id is empty"
[ -n "$head_sha" ] || refuse "workflow_run.head_sha is empty"
[ -n "$expected_repo_id" ] || refuse "github.repository_id is empty"
[ -n "$expected_repo" ] || refuse "github.repository is empty"

# Same repository: the upstream run must belong to THIS repository (no cross-repo
# artifact injection).
[ -n "$repo_id" ] || refuse "workflow_run.repository_id is empty"
if [ "$repo_id" != "$expected_repo_id" ]; then
  refuse "repository_id mismatch ($repo_id != $expected_repo_id)"
fi

# Only a successful upstream run may feed the trusted gate (T7.4).
if [ "$conclusion" != "success" ]; then
  refuse "upstream conclusion is '$conclusion' (expected success)"
fi

# head_repository must be THIS repository: a fork PR's head_repository differs,
# and fork provenance is not trusted by this gate (fail-closed).
[ -n "$head_repo" ] || refuse "workflow_run.head_repository is empty"
if [ "$head_repo" != "$expected_repo" ]; then
  refuse "head_repository '$head_repo' != '$expected_repo' (fork refused)"
fi

echo "AEGIS_WORKFLOW_RUN_OK: run=$run_id repo=$repo_id head=$head_sha"