import hashlib
import io
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from acquire_public_workload import acquire_file


def require(value, message):
    if not value:
        raise SystemExit('FAIL: ' + message)


content = b'tiny acquisition fixture'
entry = {'filename': 'fixture.fastq.gz', 'url': 'https://ftp.sra.ebi.ac.uk/fixture.fastq.gz',
         'size_bytes': len(content), 'ena_md5': hashlib.md5(content).hexdigest()}
with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    calls = []

    def opener(url, timeout):
        calls.append(url)
        return io.BytesIO(content)

    output, partials = root / 'intact', root / 'partials'
    result = acquire_file(entry, output, partials, opener)
    require((output / entry['filename']).read_bytes() == content, 'incorrect published bytes')
    require(result['sha256'] == hashlib.sha256(content).hexdigest(), 'incorrect SHA-256')
    require(not result['cache_reused'], 'new file reported cached')
    result = acquire_file(entry, output, partials, opener)
    require(result['cache_reused'] and len(calls) == 1, 'verified cache downloaded again')
    print('PASS: intact download verified; matching cache reused.')

    target = output / entry['filename']
    target.write_bytes(b'bad existing file')
    try:
        acquire_file(entry, output, partials, opener)
    except ValueError:
        pass
    else:
        raise SystemExit('FAIL: invalid cache accepted')
    require(target.read_bytes() == b'bad existing file', 'invalid cache overwritten')
    print('PASS: mismatched existing file preserved and rejected.')

    for name, payload in [('short', content[:-1]), ('same_size_corrupt', b'X' + content[1:]), ('oversize', content + b'X')]:
        output = root / name
        try:
            acquire_file(entry, output, partials, lambda url, timeout: io.BytesIO(payload))
        except ValueError:
            pass
        else:
            raise SystemExit('FAIL: bad download accepted: ' + name)
        require(not (output / entry['filename']).exists(), 'bad download published: ' + name)
        print('PASS: ' + name + ' rejected before publication.')

print('PASS: acquisition checks completed without network access.')
