# Public workload local restoration

Run `python src/restore_public_workload.py` from the repository root after
acquiring SRR2584863. No Azure requests or additional public downloads occur.

Three independent trials use the same shared `deliver_verified` publisher:

- Intact: copy both compressed payloads, verify the pinned manifest and every
  payload checksum, publish, then stream both restored FASTQ mates.
- Interrupted: stop after half the first payload, require a FAILED delivery,
  a partial output and no published dataset; do not invoke the reader.
- Corrupt: flip the first byte of the first copied payload without changing
  its length, copy the rest, then require checksum rejection and no publication;
  do not invoke the reader.

The source manifest digest is computed before each trial and the source is
validated before copying. This pins the local trial to the supplied source
manifest; it does not authenticate that manifest. Sources are opened read-only.

Trial outputs are temporary directories under ignored `data/public-restoration/`
and are removed after each trial. Saved result paths describe historical outputs,
not retained artifacts. The source dataset is retained. A JSON report records
outcomes, consumer counts, provenance and application payload bytes written.
Counters exclude manifest writes and the corruption-byte overwrite. They are
not physical disk I/O, HTTP requests or charges. No aggregate completion-time
or performance claim is made.

This is a local correctness integration, not an archive-rehydration comparison,
transfer-resumption experiment or machine-crash test. It demonstrates that one
actual public microbial paired-read dataset can pass the downstream consumer
after delivery, and two injected failures prevent publication. It does not
establish general clinical representativeness or biological validity.

CI runs `tests/check_public_restoration.py` on tiny generated gzip fixtures,
without downloading the public workload. The test also checks that source bytes
remain unchanged after all three cases.
