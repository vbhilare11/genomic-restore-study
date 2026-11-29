import gzip
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from check_paired_fastq import inspect_pair


def require(value, message):
    if not value:
        raise SystemExit('FAIL: ' + message)


first = b'@read-a/1\nACGT\n+\nIIII\n@read-b/1\nNN\n+\nII\n'
second = b'@read-a/2\nTGCA\n+\nIIII\n@read-b/2\nNN\n+\nII\n'
cases = {
    'intact': second,
    'truncated': b'@read-a/2\nTGCA\n+\n',
    'mismatched_ids': second.replace(b'read-a/2', b'other/2'),
    'unequal_counts': second.split(b'@read-b')[0],
    'quality_length': second.replace(b'IIII', b'III', 1),
    'invalid_header': second.replace(b'@read-a', b'!read-a', 1),
    'wrong_mate_suffix': second.replace(b'read-a/2', b'read-a/1'),
    'bad_dna': second.replace(b'TGCA', b'TGXA'),
    'bad_gzip_crc': second,
}
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    for name, payload in cases.items():
        r1, r2 = root / 'R1.fastq.gz', root / 'R2.fastq.gz'
        r1.write_bytes(gzip.compress(first, mtime=0))
        encoded = bytearray(gzip.compress(payload, mtime=0))
        if name == 'bad_gzip_crc':
            encoded[-8] ^= 1
        r2.write_bytes(encoded)
        try:
            result = inspect_pair(r1, r2)
        except (ValueError, OSError, EOFError):
            require(name != 'intact', 'intact fixture rejected')
        else:
            require(name == 'intact', 'bad fixture accepted: ' + name)
            require(result == {'read_pairs': 2, 'reads_per_mate': [2, 2], 'bases_per_mate': [6, 6]}, 'incorrect read accounting')
        print('PASS: ' + name)

print('PASS: reader accounting and eight malformed-input cases checked.')
