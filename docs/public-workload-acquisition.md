# Public microbial workload acquisition

The pinned ENA metadata in `configs/workloads/SRR2584863.json` identifies a
public paired-read Escherichia coli workload. Its two compressed FASTQ files
contain 374,383,229 bytes in total (357.0 MiB). This is a public microbial pilot,
not a representative sample of all genomic or clinical workloads.

## Acquisition

Run from the repository root:

```bash
python src/acquire_public_workload.py --metadata configs/workloads/SRR2584863.json
python src/check_paired_fastq.py data/public/SRR2584863
```

Acquisition uses the pinned ENA HTTPS URLs, sizes and MD5 values. Each file is
streamed into a separate partial directory, verified, then published without
replacing an existing file. A matching cached file is rehashed and reused.
A mismatched existing file stops the run and is preserved for inspection.
Incomplete files are retained under `data/public-partials/SRR2584863/`; they
are not resumed and are not published as complete. Interrupted transfers can
be rerun; only fully verified files are reused. The initial acquisition limit
is 512 MiB compressed. No Azure resources or blob tiers are changed.

The completed dataset under `data/public/SRR2584863/` receives a deterministic
SHA-256 manifest binding the acquired files to the pinned metadata hash.
MD5 checks agreement with ENA metadata; it is not an authenticity guarantee.
The generated manifest and raw sequencing files remain in ignored `data/`.
Small acquisition and reader reports are written to new `results/` folders.

## Streaming downstream consumer

The paired reader first checks the dataset manifest using the existing
validator. It then decompresses both files and consumes every record in lockstep,
checking gzip integrity, four-line record structure, nonempty IUPAC DNA
sequences, printable quality bytes, matching sequence/quality lengths,
matching first-token read identifiers, and equal record counts. Standard
first-token `/1` and `/2` suffixes are checked when present. It records measured
read-pair and per-mate base counts. It does not load the whole dataset into RAM.

This bounded reader expects four-line DNA FASTQ, not every historical FASTQ
variant. The check demonstrates a concrete downstream readability dependency
on complete paired files. It does not perform alignment, quality scoring,
variant calling, biological validation, or clinical interpretation. A successful
original download is not evidence that a restoration strategy delivered it;
restored outputs must later pass the same consumer.

## Workload roles

| Workload | Role | Limitation |
| --- | --- | --- |
| Small synthetic fixture | Correctness and injected-fault checks | Tiny artificial data |
| Equal-size synthetic profiles | Controlled file-distribution comparison | Not biological simulation |
| SRR2584863 public pair | Actual compressed read transfer and downstream readability | One microbial sample |

## Automated checks

`tests/check_public_acquisition.py` uses injected in-memory responses to check
successful acquisition, cache reuse, preservation of a mismatched file, and
short, oversized and same-size corrupt downloads.
`tests/check_fastq_reader.py` uses tiny local gzip fixtures to check successful
pair accounting and eight malformed-input cases. GitHub Actions runs these
offline checks; it does not download the full public workload.

Source record: https://www.ncbi.nlm.nih.gov/sra/?term=SRR2584863

ENA file metadata documentation:
https://ena-docs.readthedocs.io/en/latest/retrieval/file-download.html
