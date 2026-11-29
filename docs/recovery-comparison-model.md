# Monitoring-to-recovery integration model

This implementation connects the existing virtual monitoring replay to the
same local DeliveryCoordinator for polling, events, and events with
reconciliation. It is a sequential integration check, not a live distributed
coordinator or a cloud benchmark.

## Matrix

Eighteen baseline cases cover the six existing availability scenarios across
three strategies, followed by normal local delivery and database reopening.
Twenty-seven additional cases apply nine recovery conditions to all three
strategies under normal availability.

Expected outcomes: 24 READY, 18 expected failures, and three availability
timeouts. Availability timeouts must create no delivery attempt or output root.

## Correctness

Readiness requires a real local artifact revalidated against the pinned exact
manifest-file digest, inventory, sizes, pairing rules, and payload checksums.
The tests independently compare every recovered READY artifact with the source.

Delivery intent and publication boundaries are exercised using controlled
exceptions. The SQLite connection is closed and reopened, then recovery and
a repeated deliver call must not invoke the transfer callback again.

The zero-retransfer check is not an exactly-once or general liveness claim:
failed/incomplete attempts remain FAILED and do not retry automatically.
An interruption after intent but before transfer is therefore expected to fail
recovery. Normal delivery also undergoes reopening and revalidation.

The in-memory broker is not reopened or recovered in this experiment.
EventStore's availability job and the separate delivery journal are not one
transactionally integrated state machine. No Azure calls, process kills,
machine crashes, power loss, or concurrent workers are exercised.

## Time and artifacts

Virtual availability runs first. Real local transfers, checksum checks, and
journal operations follow. Record these clock domains separately and do not
sum them into an end-to-end cloud latency measurement.

The runner retains artifact directories, failed staging data, and SQLite
journals under ignored data/recovery-comparison/<run-id>/ directories.
Reports are saved under results/recovery-comparison-<run-id>/.
A before-reopen database row is audit evidence, not a current integrity claim;
its artifact may subsequently be deliberately removed or corrupted.

Outcome counts validate the fixed model; they are not independent field trials
or estimates of Azure fault rates. After code review, freeze the local baseline
before choosing representative workloads and main-study configurations.
