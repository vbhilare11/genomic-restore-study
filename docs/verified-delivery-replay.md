# Availability-to-delivery integration replay

This runner connects the existing virtual availability model to the shared
local staged-delivery component. It does not perform Azure transfers.

## Cases

- Eighteen existing availability combinations use intact local transfers.
- Twelve additional combinations inject one transfer fault under normal
  availability: interruption, missing payload, same-size corruption, or
  changed manifest bytes, each applied to all three monitoring strategies.

Expected outcomes are 15 READY results, 12 rejected faulty deliveries, and
three availability timeouts with no transfer attempt.

The transfer callback, publication rules, and verifier are the same across
strategies. Failure injection changes the callback's local output only.
There are no automatic transfer retries or resumption in this version.

## Meaning of READY

READY requires a real local artifact whose manifest matches the pinned
SHA-256 digest and whose complete payload passes the shared validator.
The integration test independently compares every published file with the
original fixture. This is not biological validation or a live cloud benchmark.

Virtual availability is resolved first; an actual local copy follows.
Virtual detection times and local UTC transfer/verification timestamps are
recorded separately. No combined end-to-end duration is computed.
The availability replay still leaves its SQLite job state WAITING; the
READY result belongs to the separate local artifact publisher. A durable
coordinator spanning both components has not yet been implemented.

The availability model identifies its manifest through canonical JSON,
whereas local delivery pins the exact original manifest-file bytes. Both
use the same parsed manifest supplied by this runner.

## Artifacts and failures

The runner retains published artifacts and failed staging data under
`data/delivery-comparison/<run-id>/`, excluded by existing ignore rules.
It writes a report under `results/delivery-comparison-<run-id>/` after each
trial. The report is atomically replaced locally, but that does not create
a filesystem/database transaction or prove power-loss durability.

Test harness artifacts are temporary and removed after each test run.
Unexpected runner errors retain the report and stop the run. Inspect trial
statuses: execution completion alone does not imply all deliveries succeeded.
