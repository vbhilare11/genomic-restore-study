# Public workload Azure Hot round trip

Run `python src/azure_public_restore.py` from the repository root after acquiring
and checking SRR2584863. Uses the separate personal Azure CLI configuration at
`~/.azure-genomic-restore-study` and Terraform's `research_storage` output.
The adapter checks the expected personal subscription and tenant before any
upload. Each Azure storage command explicitly selects that subscription and
uses login authentication; account keys are not requested.

Two payloads and their manifest are uploaded individually to a fresh
`public-hot/<UUID>/` prefix with overwrite disabled and Hot tier specified.
The same exact blob names are downloaded into the shared publisher's staging
directory. The publisher verifies the pinned manifest digest, exact inventory,
file sizes, pairing and SHA-256 checksums before publishing. The paired-read
consumer then streams the published files. Overall success requires both verified
delivery and successful downstream consumption. The delivery subrecord's READY
means byte-verified publication; it does not itself describe consumer success.

The source is read-only. Downloads and failed staging remain under ignored
`data/public-azure/`. Uploaded blobs remain in the account for later inspection;
there is no automatic deletion, archive transition or rehydration request.
Each rerun uses a new prefix and repeats the transfer. Do not rerun just to
obtain a report: reports are written under `results/public-azure-*/` on success
or failure. Partial remote uploads can remain after failure. Request records
identify started and successful operations but do not count underlying retries
or billable HTTP requests. A process kill may leave a started record unresolved.

A run uploads approximately 357 MiB and downloads the same payload plus the
manifest. Storage, operations and outbound transfer may incur charges under
the subscription's terms. This runner does not measure billing or impose a
spending cap. It is a connectivity and correctness pilot, not a monitoring,
archive latency, cost or restoration performance comparison.

CI uses tiny gzip fixtures and an injected command adapter, checking intact
delivery, wrong tenant, upload failure, download failure, payload corruption,
and changed manifest. CI does not authenticate to Azure or transfer public reads.

Azure CLI command reference:
https://learn.microsoft.com/en-us/cli/azure/storage/blob
