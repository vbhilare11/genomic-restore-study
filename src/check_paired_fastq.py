"""Streaming four-line DNA FASTQ readability check after manifest validation."""
import argparse
import gzip
import json
import subprocess
import sys
import uuid
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path

from validate_dataset import validate

ROOT = Path(__file__).resolve().parents[1]
DNA = b'ACGTRYSWKMBDHVNacgtryswkmbdhvn'


def record(handle, mate):
    header = handle.readline()
    if not header:
        return None
    rest = [handle.readline() for _ in range(3)]
    if any(line == b'' for line in rest):
        raise ValueError('Truncated four-line FASTQ record')
    header = header.rstrip(b'\r\n')
    sequence, plus, quality = (line.rstrip(b'\r\n') for line in rest)
    if not header.startswith(b'@') or len(header) == 1 or not plus.startswith(b'+'):
        raise ValueError('Invalid FASTQ header or separator')
    if not sequence or sequence.translate(None, DNA):
        raise ValueError('Expected a nonempty IUPAC DNA sequence')
    if len(sequence) != len(quality) or min(quality) < 33 or max(quality) > 126:
        raise ValueError('Invalid quality length or nonprintable quality byte')
    tokens = header[1:].split()
    if not tokens:
        raise ValueError('Missing read identifier')
    identifier = tokens[0]
    if identifier.endswith((b'/1', b'/2')):
        if not identifier.endswith(b'/' + str(mate).encode()):
            raise ValueError('Unexpected mate suffix')
        identifier = identifier[:-2]
    return identifier, len(sequence)


def inspect_pair(first, second, progress=False):
    pairs = 0
    bases = [0, 0]
    with ExitStack() as stack:
        handles = []
        for path in (Path(first), Path(second)):
            opener = gzip.open if path.suffix == '.gz' else open
            handles.append(stack.enter_context(opener(path, 'rb')))
        while True:
            records = [record(handles[0], 1), record(handles[1], 2)]
            if records == [None, None]:
                break
            if None in records:
                raise ValueError('Mate files contain different numbers of records')
            if records[0][0] != records[1][0]:
                raise ValueError('Paired read identifiers differ')
            pairs += 1
            bases[0] += records[0][1]
            bases[1] += records[1][1]
            if progress and pairs % 250000 == 0:
                print(f'Checked {pairs:,} read pairs...', flush=True)
    if pairs == 0:
        raise ValueError('Empty paired dataset')
    return {'read_pairs': pairs, 'reads_per_mate': [pairs, pairs], 'bases_per_mate': bases}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    args = parser.parse_args()
    folder = ROOT / 'results' / ('paired-read-check-' + uuid.uuid4().hex[:12])
    folder.mkdir(parents=True, exist_ok=False)
    report = {'started_at': datetime.now(timezone.utc).isoformat(), 'status': 'failed',
              'scope': 'Four-line DNA FASTQ readability and pairing; not biological validity.'}
    status = 1
    try:
        report['git_commit'] = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
        if validate(args.folder) != 0:
            raise ValueError('Dataset integrity validation failed')
        manifest = json.loads((args.folder / 'manifest.json').read_text())
        entries = sorted(manifest['files'], key=lambda e: e['mate'])
        if len(entries) != 2 or [e['mate'] for e in entries] != [1, 2]:
            raise ValueError('This pilot expects one paired sample')
        if entries[0]['sample_id'] != entries[1]['sample_id']:
            raise ValueError('Mate sample IDs differ')
        report.update(inspect_pair(args.folder / entries[0]['path'], args.folder / entries[1]['path'], progress=True))
        report['dataset_id'] = manifest['dataset_id']
        report['status'] = 'passed'
        status = 0
        print(f"PASS: {report['read_pairs']:,} read pairs streamed successfully.")
    except Exception as error:
        report['error'] = str(error)
        print(f'FAIL: {error}', file=sys.stderr)
    finally:
        report['finished_at'] = datetime.now(timezone.utc).isoformat()
        path = folder / 'report.json'
        path.write_text(json.dumps(report, indent=2) + '\n')
        print(f'Report: {path}')
    return status


if __name__ == '__main__':
    sys.exit(main())
