"""Public paired-read Azure Hot round trip with shared verified delivery."""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

from check_paired_fastq import inspect_pair
from verified_delivery import deliver_verified, verify_artifact

ROOT = Path(__file__).resolve().parents[1]
SUBSCRIPTION = '518cf38b-320b-4485-a9a2-8b3eff87cb62'
TENANT = '291f16f0-9676-4038-808d-25e07e28c097'


def now():
    return datetime.now(timezone.utc).isoformat()


def command(arguments, env):
    return subprocess.check_output(arguments, cwd=ROOT, env=env, text=True)


def round_trip(source, output, storage, env, report, save, execute=command):
    source, output = Path(source), Path(output)
    raw = (source / 'manifest.json').read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    verify_artifact(source, digest)
    manifest = json.loads(raw)
    entries = sorted(manifest['files'], key=lambda item: item['mate'])
    if len(entries) != 2 or [e['mate'] for e in entries] != [1, 2] or len({e['sample_id'] for e in entries}) != 1:
        raise ValueError('Expected one paired sample')
    total = sum(e['size_bytes'] for e in entries)
    if total <= 0 or total > 512 * 1024 * 1024:
        raise ValueError('Payload must be positive and at most 512 MiB')
    names = [e['path'] for e in entries] + ['manifest.json']
    if any(Path(name).name != name or name in ('', '.', '..') for name in names):
        raise ValueError('This runner requires flat payload filenames')
    resource = storage['storage_account_id'].split('/')
    if len(resource) < 3 or resource[1] != 'subscriptions' or resource[2] != SUBSCRIPTION:
        raise ValueError('Terraform output is outside the personal research subscription')
    account = json.loads(execute(['az', 'account', 'show', '--subscription', SUBSCRIPTION, '--output', 'json'], env))
    if account['id'] != SUBSCRIPTION or account['tenantId'] != TENANT:
        raise ValueError('Azure account or tenant differs from the personal research environment')
    common = ['--account-name', storage['storage_account_name'], '--auth-mode', 'login',
              '--subscription', SUBSCRIPTION, '--only-show-errors', '--output', 'json']
    prefix = 'public-hot/' + uuid.uuid4().hex
    report.update({'prefix': prefix, 'storage': storage, 'manifest_sha256': digest,
                   'payload_bytes': total, 'uploads': [], 'downloads': []})
    save()
    for name in names:
        item = {'name': prefix + '/' + name, 'started_at': now(), 'status': 'started'}
        report['uploads'].append(item)
        save()
        execute(['az', 'storage', 'blob', 'upload', '--container-name', storage['container_name'],
                 '--name', item['name'], '--file', str(source / name), '--overwrite', 'false',
                 '--tier', 'Hot', *common], env)
        item.update({'status': 'succeeded', 'finished_at': now()})
        save()
        print('Uploaded: ' + name, flush=True)

    def transfer(staging):
        for name in names:
            item = {'name': prefix + '/' + name, 'started_at': now(), 'status': 'started'}
            report['downloads'].append(item)
            save()
            execute(['az', 'storage', 'blob', 'download', '--container-name', storage['container_name'],
                     '--name', item['name'], '--file', str(staging / name), *common], env)
            item.update({'status': 'succeeded', 'finished_at': now()})
            save()
            print('Downloaded: ' + name, flush=True)

    report['delivery'] = deliver_verified(output, digest, transfer)
    save()
    if report['delivery']['status'] != 'READY':
        raise ValueError('Delivery rejected: ' + report['delivery'].get('error', 'unknown'))
    artifact = Path(report['delivery']['artifact_directory'])
    report['consumer_started_at'] = now()
    save()
    report['consumer'] = inspect_pair(artifact / entries[0]['path'], artifact / entries[1]['path'], progress=True)
    report['consumer_finished_at'] = now()
    report['status'] = 'passed'
    save()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--azure-config-dir', type=Path, default=Path.home() / '.azure-genomic-restore-study')
    args = parser.parse_args()
    env = os.environ.copy()
    env['AZURE_CONFIG_DIR'] = str(args.azure_config_dir.expanduser())
    run_id = uuid.uuid4().hex[:12]
    folder = ROOT / 'results' / ('public-azure-' + run_id)
    folder.mkdir(parents=True, exist_ok=False)
    path = folder / 'report.json'
    report = {'started_at': now(), 'status': 'failed', 'experiment': 'public-hot-round-trip',
              'scope': 'Connectivity, shared verified delivery and read consumption; not archive or cost comparison.'}

    def save():
        temporary = path.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(report, indent=2) + '\n')
        temporary.replace(path)

    save()
    status = 1
    try:
        report['git_commit'] = command(['git', 'rev-parse', 'HEAD'], env).strip()
        report['git_status'] = command(['git', 'status', '--porcelain'], env)
        report['python'] = sys.version
        report['azure_cli'] = json.loads(command(['az', 'version', '--output', 'json'], env))
        storage = json.loads(command(['terraform', '-chdir=infra/environments/research', 'output', '-json', 'research_storage'], env))
        round_trip(ROOT / 'data/public/SRR2584863', ROOT / 'data/public-azure' / run_id, storage, env, report, save)
        print(f"PASS: Azure delivery and {report['consumer']['read_pairs']:,} restored read pairs verified.")
        status = 0
    except Exception as error:
        report['status'] = 'failed'
        report['error'] = str(error)
        print(f'FAIL: {error}', file=sys.stderr)
    finally:
        report['finished_at'] = now()
        save()
        print(f'Report: {path}')
    return status


if __name__ == '__main__':
    sys.exit(main())
