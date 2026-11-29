#!/usr/bin/env bash
# AEGIS WP-05 — LOCAL Trusted Runner example.
#
# !!! DEVELOPMENT-VERIFICATION ONLY !!!
# This is NOT a production trusted approval endpoint. On a developer machine
# the same OS user owns the secret, the bundle and the agent process, so step
# isolation is advisory only. Production trust must come from a protected CI
# environment (runners/github-actions/) or an external approval service.
# See docs/trusted-runner-manual.md.
#
# Usage:
#   AEGIS_TRUST_KEY_ID=<key-id> \
#   AEGIS_TRUST_APPROVER_PUB=<64-hex PUBLIC key> \
#   [AEGIS_TRUST_RUNNER_SECRET=<from your protected store>] \
#   ./run-local-example.sh [PROJECT_ROOT] [-- extra aegis run args]
#
# The runner secret is read from the environment at RUNTIME and never passed
# as a command-line argument. If unset, run-local generates an EPHEMERAL dev
# secret in memory (never written to disk, never printed) — dev-only.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
AEGIS="$(cd "$HERE/../.." && pwd)"
PROJECT="${1:-$(cd "$AEGIS/.." && pwd)}"

CONFIG="$PROJECT/.aegis/aegis-project.yaml"
if [ ! -f "$CONFIG" ]; then
  echo "aegis config not found: $CONFIG" >&2
  exit 1
fi

# Approver PUBLIC key material (from your Approval Issuer / IdP).
# NEVER a private seed — the runner only ever handles PUBLIC keys.
kid="${AEGIS_TRUST_KEY_ID:?set AEGIS_TRUST_KEY_ID to the approver key id}"
pub="${AEGIS_TRUST_APPROVER_PUB:?set AEGIS_TRUST_APPROVER_PUB to the 64-hex PUBLIC key}"

exec python3 "$AEGIS/scripts/aegis-trusted-runner.py" run-local \
  --config "$CONFIG" \
  --project-root "$PROJECT" \
  --approver "$kid=$pub" \
  --source-identity "local-dev-trusted-runner" \
  "$@"
