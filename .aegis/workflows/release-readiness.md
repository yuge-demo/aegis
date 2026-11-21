# Release Readiness Workflow

For production or high-impact release:
1. Confirm scope, version, commit and build artifact identity.
2. Verify applicable tests and quality gates; report SKIP/BLOCKED/UNKNOWN honestly.
3. Review security findings, dependency provenance and licenses.
4. Review API/schema compatibility and migrations.
5. Confirm configuration and secrets are externalized.
6. Confirm backup/recovery, rollout and rollback/forward-fix strategy.
7. Confirm observability, health checks and operator instructions.
8. Record release notes, deployment evidence and residual risks.
Production deployment requires the project's authorization policy.
