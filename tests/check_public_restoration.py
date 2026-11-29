"""Offline integration check with tiny valid gzip paired reads."""
import gzip
import hashlib
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from restore_public_workload import run_case

with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    source = root / 'source'
    source.mkdir()
    entries = []
    for mate in (1, 2):
        name = f'sample_R{mate}.fastq.gz'
        data = gzip.compress(f'@read-a/{mate}\nACGT\n+\nIIII\n@read-b/{mate}\nNN\n+\nII\n'.encode(), mtime=0)
        (source / name).write_bytes(data)
        entries.append({'sample_id': 'sample', 'mate': mate, 'path': name,
                        'size_bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
    (source / 'manifest.json').write_text(json.dumps({'schema_version': 1, 'dataset_id': 'offline', 'files': entries}))
    before = {p.name: p.read_bytes() for p in source.iterdir()}
    for fault in ('none', 'interrupted', 'corrupt'):
        trial = run_case(source, root / fault, fault)
        if not trial['passed']:
            raise SystemExit(f'FAIL: {fault}: {trial}')
        if trial['consumer_attempted'] != (fault == 'none'):
            raise SystemExit('FAIL: consumer ran on a failed delivery')
        if fault == 'none' and trial['consumer']['read_pairs'] != 2:
            raise SystemExit('FAIL: restored consumer counts differ')
        if {p.name: p.read_bytes() for p in source.iterdir()} != before:
            raise SystemExit('FAIL: source changed')
        print(f'PASS: {fault}')
print('PASS: intact delivery consumed; interruption and corruption blocked; source preserved.')
