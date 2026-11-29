"""Local public-workload delivery checks; no Azure operations or performance comparison."""
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from check_paired_fastq import inspect_pair
from verified_delivery import deliver_verified, verify_artifact

ROOT = Path(__file__).resolve().parents[1]


def run_case(source, output, fault='none'):
    source, output = Path(source), Path(output)
    if fault not in ('none', 'interrupted', 'corrupt'):
        raise ValueError('Unknown transfer fault')
    raw = (source / 'manifest.json').read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    verify_artifact(source, digest)
    manifest = json.loads(raw)
    entries = sorted(manifest['files'], key=lambda entry: entry['mate'])
    if len(entries) != 2 or [entry['mate'] for entry in entries] != [1, 2]:
        raise ValueError('Expected exactly one paired sample')
    if entries[0]['sample_id'] != entries[1]['sample_id']:
        raise ValueError('Expected one sample ID')
    expected_bytes = sum(entry['size_bytes'] for entry in entries)
    if entries[0]['size_bytes'] <= 1:
        raise ValueError('First payload too small for fault injection')
    copied = 0

    def transfer(staging):
        nonlocal copied
        (staging / 'manifest.json').write_bytes(raw)
        for number, entry in enumerate(entries):
            target = staging / entry['path']
            target.parent.mkdir(parents=True, exist_ok=True)
            with (source / entry['path']).open('rb') as reader, target.open('wb') as writer:
                remaining = entry['size_bytes'] // 2 if fault == 'interrupted' and number == 0 else None
                while True:
                    chunk = reader.read(min(1024 * 1024, remaining) if remaining is not None else 1024 * 1024)
                    if not chunk:
                        break
                    writer.write(chunk)
                    copied += len(chunk)
                    if remaining is not None:
                        remaining -= len(chunk)
                        if remaining == 0:
                            raise OSError('Injected interruption halfway through first payload')
            if fault == 'corrupt' and number == 0:
                with target.open('r+b') as handle:
                    first = handle.read(1)
                    handle.seek(0)
                    handle.write(bytes([first[0] ^ 1]))

    delivery = deliver_verified(output, digest, transfer)
    result = {'fault': fault, 'manifest_sha256': digest, 'delivery': delivery,
              'payload_bytes_written': copied, 'consumer_attempted': False}
    publications = list(output.glob('verified-*'))
    if fault == 'none':
        if delivery['status'] != 'READY':
            raise ValueError('Intact delivery failed: ' + delivery.get('error', 'unknown'))
        artifact = Path(delivery['artifact_directory'])
        result['consumer_attempted'] = True
        result['consumer'] = inspect_pair(artifact / entries[0]['path'], artifact / entries[1]['path'])
        result['passed'] = len(publications) == 1 and copied == expected_bytes
    else:
        expected_error = 'Injected interruption' if fault == 'interrupted' else 'checksum validation failed'
        staging = Path(delivery['staging_directory'])
        partial = staging / entries[0]['path']
        output_condition = (0 < partial.stat().st_size < entries[0]['size_bytes']) if fault == 'interrupted' else partial.stat().st_size == entries[0]['size_bytes']
        expected_written = entries[0]['size_bytes'] // 2 if fault == 'interrupted' else expected_bytes
        result['passed'] = (delivery['status'] == 'FAILED' and not publications
                            and expected_error in delivery.get('error', '')
                            and output_condition and copied == expected_written)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT / 'data/public/SRR2584863')
    args = parser.parse_args()
    folder = ROOT / 'results' / ('public-restoration-' + uuid.uuid4().hex[:12])
    folder.mkdir(parents=True, exist_ok=False)
    report = {'started_at': datetime.now(timezone.utc).isoformat(), 'status': 'failed',
              'scope': 'Local delivery and downstream readability; no cloud or performance comparison.', 'trials': []}
    status = 1
    try:
        report['git_commit'] = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
        report['git_status'] = subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT, text=True)
        report['python'] = sys.version
        # Independent trial outputs are temporary. Reports retain evidence, not live artifact paths.
        scratch = ROOT / 'data/public-restoration'
        scratch.mkdir(parents=True, exist_ok=True)
        for fault in ('none', 'interrupted', 'corrupt'):
            with tempfile.TemporaryDirectory(prefix=fault + '-', dir=scratch) as temporary:
                trial = run_case(args.source, Path(temporary), fault)
                trial['artifacts_retained'] = False
                report['trials'].append(trial)
                print(f"{'PASS' if trial['passed'] else 'FAIL'}: {fault}; delivery={trial['delivery']['status']}; consumer={trial['consumer_attempted']}", flush=True)
                if trial.get('consumer'):
                    print(f"  Restored read pairs: {trial['consumer']['read_pairs']:,}", flush=True)
                if not trial['passed']:
                    raise ValueError('Unexpected trial outcome')
        report['status'] = 'passed'
        status = 0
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
