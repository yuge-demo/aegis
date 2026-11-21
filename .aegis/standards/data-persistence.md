# Data Lifecycle and Migration Standards

- Every persistent domain entity has an explicit owning module/service.
- Classify data and define access, retention, logging, export and deletion controls.
- Prefer backward-compatible additive schema changes.
- Use expand-migrate-contract for staged changes when appropriate.
- Before material migration estimate rows, duration, locks and downtime; define pre/postconditions, backup, rollback or forward recovery.
- Test against representative data and obtain required approval.
- Define invariants near the authoritative owner; use transactions where atomicity is required.
- Make retries idempotent and reconcile asynchronous cross-system updates.
- Define retention, archival, export and deletion, including replicas and backups.
- Use synthetic or masked data in development.


# Database, Transaction and Consistency Governance

## 1. Ownership and invariants

- Every persistent domain entity has one authoritative write owner.
- Define business uniqueness separately from technical indexing.
- Document invariants that must hold across concurrent requests and imports.
- A database constraint is a business decision when it prevents otherwise valid records; record material changes as ADRs.
- Indexes optimize access paths; they do not automatically define business uniqueness.

## 2. Transactions

For each write use case, identify:
- Transaction boundary and owner.
- Required atomicity.
- Isolation and concurrency assumptions.
- Locking strategy where needed.
- External side effects.
- Retry and idempotency behavior.
- Failure and compensation behavior.

Do not keep database transactions open across slow external network calls unless a deliberate consistency design requires it.

## 3. Idempotency and duplicate handling

Specify separately:
- Request-level idempotency.
- File/import-level duplicate policy.
- Business-key uniqueness.
- Retry behavior.
- Duplicate detection and reconciliation.

Do not assume deleting a unique constraint is safe because application code performs a lookup. Consider races between concurrent writers. If application-level uniqueness is required, use an appropriate atomic strategy (e.g. transaction/locking, idempotency key, or another database-enforced invariant) and test concurrency.

## 4. Concurrency

For high-impact writes, test:
- Two requests creating the same logical record concurrently.
- Update-vs-update conflicts.
- Retry after timeout where the original request may have committed.
- Partial batch failure.
- Duplicate message delivery.
- Optimistic/pessimistic locking behavior.

State the expected outcome and verify it against the actual database engine and isolation level.

## 5. Schema migrations

Prefer expand-migrate-contract when consumers and deployments overlap:
1. Expand schema compatibly.
2. Deploy code compatible with old and new schema.
3. Backfill or migrate data.
4. Verify invariants and counts.
5. Switch reads/writes.
6. Remove obsolete schema only after consumers have moved.

Every material migration should include:
- Preconditions and postconditions.
- Data volume and lock/downtime assessment.
- Backup or recovery strategy.
- Forward-fix or rollback constraints.
- Verification queries.
- Deployment ordering.
- Compatibility with the previous application version.

## 6. Query and persistence quality

Review:
- N+1 query patterns.
- Unbounded result sets.
- Missing or redundant indexes.
- Query plan changes for critical paths.
- Transaction duration.
- Connection-pool pressure.
- Batch size and lock contention.
- Data authorization filters.

## 7. Required evidence

For a material schema or transaction change, retain:
- Migration diff.
- Relevant mapper/repository/service diff.
- Tests for success, failure and concurrency where relevant.
- Query plan or performance evidence where material.
- ADR when business invariants or ownership decisions change.

Never claim a migration ran in an environment without environment-specific evidence.
