"""Offline Azure adapter checks; no credentials or network required."""
import gzip
import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from azure_public_restore import SUBSCRIPTION, TENANT, round_trip

with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    source = root / 'source'
    source.mkdir()
    entries = []
    for mate in (1, 2):
        name = f'reads_{mate}.fastq.gz'
        content = gzip.compress(f'@read/{mate}\nACGT\n+\nIIII\n'.encode(), mtime=0)
        (source / name).write_bytes(content)
        entries.append({'sample_id': 'sample', 'mate': mate, 'path': name,
                        'size_bytes': len(content), 'sha256': hashlib.sha256(content).hexdigest()})
    (source / 'manifest.json').write_text(json.dumps({'schema_version': 1, 'files': entries}))
    storage = {'storage_account_id': f'/subscriptions/{SUBSCRIPTION}/resourceGroups/test/providers/Microsoft.Storage/storageAccounts/test',
               'storage_account_name': 'test', 'container_name': 'test'}
    for case in ('intact', 'wrong_tenant', 'upload_failure', 'download_failure', 'corrupt', 'changed_manifest'):
        report = {'status': 'failed'}
        blobs = {}
        calls = []
        def execute(args, env):
            calls.append(args)
            if args[1:3] == ['account', 'show']:
                return json.dumps({'id': SUBSCRIPTION, 'tenantId': 'wrong' if case == 'wrong_tenant' else TENANT})
            name = args[args.index('--name') + 1]
            file = Path(args[args.index('--file') + 1])
            if args[3] == 'upload':
                if case == 'upload_failure':
                    raise OSError('Injected upload failure')
                blobs[name] = file.read_bytes()
            else:
                if case == 'download_failure':
                    raise OSError('Injected download failure')
                data = blobs[name]
                if case == 'corrupt' and name.endswith(entries[0]['path']):
                    data = bytes([data[0] ^ 1]) + data[1:]
                if case == 'changed_manifest' and name.endswith('manifest.json'):
                    data += b' '
                file.write_bytes(data)
            return '{}'
        output = root / case
        try:
            round_trip(source, output, storage, {}, report, lambda: None, execute)
        except (ValueError, OSError):
            if case == 'intact':
                raise
        else:
            if case != 'intact':
                raise SystemExit('FAIL: accepted ' + case)
        if case == 'intact':
            assert report['status'] == 'passed' and report['consumer']['read_pairs'] == 1
        else:
            assert 'consumer' not in report and not list(output.glob('verified-*'))
        if case == 'wrong_tenant':
            assert len(calls) == 1
        print('PASS: ' + case)
print('PASS: offline cloud adapter success and five failure cases.')
