"""Acquire a pinned two-file ENA workload; verify source MD5 and record SHA-256."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]


def now():
    return datetime.now(timezone.utc).isoformat()


def file_hashes(path):
    md5 = hashlib.md5(usedforsecurity=False)
    sha = hashlib.sha256()
    size = 0
    with Path(path).open('rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            size += len(chunk)
            md5.update(chunk)
            sha.update(chunk)
    return size, md5.hexdigest(), sha.hexdigest()


def acquire_file(entry, output, partials, opener=urlopen):
    output, partials = Path(output), Path(partials)
    name = entry['filename']
    if Path(name).name != name or name in ('', '.', '..'):
        raise ValueError('Unsafe destination filename')
    parsed = urlparse(entry['url'])
    if parsed.scheme != 'https' or parsed.hostname != 'ftp.sra.ebi.ac.uk':
        raise ValueError('Expected the public ENA HTTPS file endpoint')
    expected_size = int(entry['size_bytes'])
    expected_md5 = entry['ena_md5']
    if expected_size <= 0 or not re.fullmatch(r'[a-f0-9]{32}', expected_md5):
        raise ValueError('Invalid expected file size or MD5')
    output.mkdir(parents=True, exist_ok=True)
    target = output / name
    if target.is_symlink():
        raise ValueError('Refusing a symlink destination')
    if target.exists():
        size, md5, sha = file_hashes(target)
        if size != expected_size or md5 != expected_md5:
            raise ValueError('Existing file differs from pinned metadata: ' + name)
        return {'sha256': sha, 'cache_reused': True}

    partials.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(dir=partials, suffix='.part', delete=False)
    temporary = Path(handle.name)
    size = 0
    md5 = hashlib.md5(usedforsecurity=False)
    sha = hashlib.sha256()
    next_progress = 32 * 1024 * 1024
    print('Downloading: ' + name, flush=True)
    with handle as writer, opener(entry['url'], timeout=60) as response:
        while chunk := response.read(1024 * 1024):
            size += len(chunk)
            if size > expected_size:
                raise ValueError('Download exceeds pinned size: ' + name)
            writer.write(chunk)
            md5.update(chunk)
            sha.update(chunk)
            if size >= next_progress:
                print(f'  {name}: {size:,}/{expected_size:,} bytes', flush=True)
                next_progress += 32 * 1024 * 1024
    if size != expected_size or md5.hexdigest() != expected_md5:
        raise ValueError('Downloaded size or ENA MD5 mismatch: ' + name)
    # Same-filesystem hard link publishes without replacing an existing file.
    os.link(temporary, target)
    temporary.unlink()
    return {'sha256': sha.hexdigest(), 'cache_reused': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--metadata', type=Path, required=True)
    args = parser.parse_args()
    raw = args.metadata.read_bytes()
    metadata = json.loads(raw)
    accession = metadata['ena_metadata']['run_accession']
    if not re.fullmatch(r'(SRR|ERR|DRR)[0-9]+', accession):
        raise SystemExit('Invalid run accession')
    entries = metadata['files']
    if len(entries) != 2 or sorted(e['mate'] for e in entries) != [1, 2]:
        raise SystemExit('Expected exactly one paired-file workload')
    for entry in entries:
        if entry['filename'] != f"{accession}_{entry['mate']}.fastq.gz":
            raise SystemExit('Unexpected paired filename')
    if sum(int(e['size_bytes']) for e in entries) > 512 * 1024 * 1024:
        raise SystemExit('Initial pilot limit is 512 MiB compressed')

    output = ROOT / 'data/public' / accession
    partials = ROOT / 'data/public-partials' / accession
    folder = ROOT / 'results' / ('public-acquisition-' + uuid.uuid4().hex[:12])
    folder.mkdir(parents=True, exist_ok=False)
    report = {'started_at': now(), 'status': 'failed', 'accession': accession,
              'metadata_sha256': hashlib.sha256(raw).hexdigest(), 'files': []}
    status = 1
    try:
        report['git_commit'] = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
        manifest_entries = []
        for entry in sorted(entries, key=lambda e: e['mate']):
            checked = acquire_file(entry, output, partials)
            report['files'].append({**entry, **checked})
            manifest_entries.append({
                'sample_id': accession, 'mate': entry['mate'],
                'path': entry['filename'], 'size_bytes': int(entry['size_bytes']),
                'sha256': checked['sha256'], 'source_md5': entry['ena_md5'],
            })
        manifest = {'schema_version': 1, 'dataset_id': metadata['workload_id'],
                    'metadata_sha256': report['metadata_sha256'], 'files': manifest_entries}
        encoded = (json.dumps(manifest, indent=2) + '\n').encode()
        path = output / 'manifest.json'
        if path.exists():
            if path.read_bytes() != encoded:
                raise ValueError('Existing manifest differs; refusing to overwrite it')
        else:
            with tempfile.NamedTemporaryFile(dir=partials, suffix='.manifest', delete=False) as handle:
                handle.write(encoded)
                temporary = Path(handle.name)
            os.link(temporary, path)
            temporary.unlink()
        report['manifest_sha256'] = hashlib.sha256(encoded).hexdigest()
        report['status'] = 'passed'
        status = 0
        print('PASS: both files match pinned ENA sizes and MD5 checksums.')
        print(f'Manifest: {path}')
    except Exception as error:
        report['error'] = str(error)
        print(f'FAIL: {error}', file=sys.stderr)
    finally:
        report['finished_at'] = now()
        path = folder / 'report.json'
        path.write_text(json.dumps(report, indent=2) + '\n')
        print(f'Report: {path}')
    return status


if __name__ == '__main__':
    sys.exit(main())
