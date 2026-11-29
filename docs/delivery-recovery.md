# Recoverable local delivery journal

## Scope

The DeliveryCoordinator is a single-worker local prototype using its own
SQLite delivery journal. It does not migrate EventStore.jobs, implement an
Azure consumer, or atomically commit a filesystem operation and database
transaction together. It has not yet been integrated with the strategy runner.
The caller must establish availability before starting a new delivery.

## State and identity

Registration binds a job ID to the exact manifest-file SHA-256 digest and a
unique attempt directory. The database is also bound to one output root.
The delivery states are PENDING, DELIVERING, READY, and FAILED.

Before calling the transfer component, the coordinator commits DELIVERING.
The shared publisher stages, verifies, and renames the dataset. The coordinator
then revalidates the published artifact and commits its path and verification
result as READY in the delivery journal.

The existing shared publisher now exposes verify_artifact for both initial
publication and recovery. The checks remain shared with previous delivery code.

## Recovery

For DELIVERING, recovery looks only inside the registered attempt directory.
Exactly one published artifact is required. Recovery validates its manifest,
file inventory, pairing rules, sizes, and payload checksums before READY.
It never adopts another job's directory or a partial staging directory.

READY records are also revalidated by recover() or deliver() before reuse.
Missing, changed, corrupt, or ambiguous artifacts invalidate readiness.
record() returns the stored audit row only; it does not revalidate files.

If no valid published artifact exists, recovery records FAILED and retains
filesystem evidence. This version does not automatically retry or resume a
transfer. FAILED jobs remain failed; a deliberate new job can start a new attempt.
PENDING recovery does not begin a transfer.

## Tests and limits

Ten scenarios cover normal completion, interruption after intent recording,
after publication, before READY commit, after READY commit, corruption after
publication, missing READY artifact, ambiguous artifacts, transfer failure,
and interruption during transfer. Identity and output-root binding are checked.

Exceptions and database reopening simulate interruption boundaries. These are
not operating-system process-kill, machine-crash, disk-loss, or power-loss tests.
Directory rename and synchronous SQLite settings do not establish such claims.
The artifact directory is trusted, private application storage; this is not a
sandbox for untrusted callbacks or a concurrent-writer coordinator.

Use the same coordinator and recovery policy across monitoring strategies
before making comparative recovery claims. No new cloud trial is required for
these local correctness checks.
