# One public archive feasibility trial

## Fixed scope

The runner uses `configs/experiments/public-archive-pilot-v1.json`, whose cost
review must be complete, and the exact existing public Hot upload named there.
It changes only the two manifest-listed payloads to Archive, confirms Archive,
then requests Hot with Standard priority. The manifest stays Hot. There are no
new uploads, infrastructure deployments, priority upgrades or automatic new
trials. The reviewed $10 planning limit is not an enforced Azure spending cap.

The account must be the pinned personal subscription/tenant in East US 2,
StorageV2, Standard LRS, without hierarchical namespace. Local source inventory
and checksums must match the pinned manifest. Initial remote inventory must
match exactly, including payload sizes, with all objects Hot and no pending
rehydration. The account and source dataset are assumed to have no concurrent
writers. Final downloaded checksums detect content changes; metadata inspection
alone does not authenticate remote bytes.

## Operation

Run `python src/run_public_archive_pilot.py start` once to archive and submit
rehydration. Run `caffeinate -i python src/run_public_archive_pilot.py watch`
on macOS to observe and complete delivery. Keep the terminal open and the
laptop connected to power and network. Caffeinate prevents idle sleep; closing
the lid, forced sleep, process termination or network loss can still interrupt
observation. Do not assume a continuous record across such gaps.

One atomic JSON report lives at
`results/public-archive-pilot-v1/report.json`. It is the mutable trial state as
well as the result. Do not delete, manually edit, move, or recreate it during
the trial. The configuration hash is fixed; modifying the config after trial
creation stops the runner. A local advisory lock prevents two runner processes
from operating simultaneously in this checkout. The config's original planned
status is historical; the report's phase is authoritative.

## Resume behavior

If start is interrupted, repeat start: fresh observations distinguish already
archived, pending and online objects before continuing the recorded phase.
Request intent is saved before a tier command; an accepted request whose
response was lost can be recognized from pending state. Response success alone
never establishes availability. A failure during initial preflight can stop
before a trial report is created and before any mutation.

If watch stops while WAITING, repeat watch. Its next-poll time and deadline
persist. It performs no new archive or rehydration requests. Reauthenticate in
the project's Azure CLI configuration if necessary, then resume. It does not
rewind time, recreate missed observations, or clear prior errors.

A crash during DELIVERING leaves an unresolved phase for operator inspection;
there is no automatic second download. A failed or ambiguous transfer is not
reported as verified. Terminal VERIFIED, TIMED_OUT and DELIVERY_FAILED outcomes
do not automatically launch new trials. Concurrent broker recovery, durable
filesystem publication across power loss, and transfer resumption are outside
this runner's claims.

## Observation and delivery

The deadline is 24 hours after first rehydration request intent. Poll starts
are normally separated by at least 300 seconds. Slow commands and interruptions
may widen spacing. The runner uses wall-clock UTC timestamps for restartable
deadlines; significant host clock changes invalidate timing interpretation.
A failed inventory call remains recorded and never implies readiness.

Online availability uses the existing exact-inventory gate. The report records
a conservative observation interval from the last blocked snapshot's start to
the first successful snapshot's end. These observations are not exact service
completion timestamps. Inspection consists of sequential service operations,
not an atomic snapshot. A timeout stops monitoring and download initiation; it
does not cancel already accepted Azure operations or stop their charges.

Once online, download the exact manifest-listed files into the shared verifier's
staging directory. Validate the pinned manifest, exact inventory and payload
checksums, then publish. Stream the restored FASTQ mates and require the pinned
1,553,259 read pairs before overall VERIFIED. The delivery subrecord may be
READY while the subsequent consumer fails; only the overall phase describes
both checks. Local outputs remain under ignored `data/public-archive-pilot-v1/`.

## Evidence and limits

The report includes the frozen config, Git commit and working-tree status,
Python/CLI versions, original and archived inventories, request records,
observations, publication result and consumer counts. CLI calls can contain
multiple HTTP operations and retries. No HTTP billing or dollar savings are
inferred. There is one live feasibility trial, not three independent strategy
trials. Polling time is not service processing time. All outcomes and timing
gaps must be retained in analysis.

Offline CI exercises tiny gzip fixtures with an injected command adapter:
intact delivery, ambiguous accepted-request response, observation failure,
missing payload, corruption, timeout, wrong tenant, changed config and an
unresolved delivery phase. These controlled checks do not simulate an actual
Azure outage, machine crash or power failure. CI does not authenticate to Azure.
