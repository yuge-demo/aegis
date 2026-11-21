# Release and Operations Standards

For production/high-impact release verify scope, version, acceptance, tests, reviews, dependencies/licenses/security,
configuration, secrets, migrations, compatibility, backup/recovery, monitoring, release notes and operator instructions.
Deploy identifiable artifacts through repeatable procedures. Separate environments and credentials.
Use staged rollout when justified. Verify health after deployment and record actor/time/version/environment/result.
Production deployment requires authorization unless approved project policy grants it.
Define rollback when safe; define forward recovery for irreversible migrations.
Maintain service ownership, health checks, logs, metrics, traces, alert thresholds and escalation.
Postmortems record impact, timeline, detection, root cause, recovery and preventive actions.
Retirement considers consumers, data export/retention, jobs, credentials, infrastructure and active dependencies.
