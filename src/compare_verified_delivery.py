"""Join virtual availability detection to real local fixture verification."""
import hashlib
import json
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

from compare_event_strategies import SCENARIOS, STRATEGIES, run_case
from validate_dataset import validate
from verified_delivery import deliver_verified, now

ROOT = Path(__file__).resolve().parents[1]
FAULTS = ('interrupted', 'missing_payload', 'corrupt_payload', 'changed_manifest')


def cases():
    for scenario in SCENARIOS:
        for strategy in STRATEGIES:
            yield strategy, scenario, 'none'
    normal = next(s for s in SCENARIOS if s['name'] == 'normal')
    for fault in FAULTS:
        for strategy in STRATEGIES:
            yield strategy, normal, fault


def run_delivery_case(strategy, scenario, fault, source, output_root):
    if fault not in ('none', *FAULTS):
        raise ValueError('Unknown transfer fault')
    source = Path(source)
    manifest_bytes = (source / 'manifest.json').read_bytes()
    manifest = json.loads(manifest_bytes)
    digest = hashlib.sha256(manifest_bytes).hexdigest()
    availability = run_case(strategy, scenario, manifest)
    result = {
        'strategy': strategy, 'scenario': scenario['name'], 'transfer_fault': fault,
        'manifest_sha256': digest, 'availability': availability,
        'transfer_attempts': 0, 'delivery': None,
    }
    if availability['status'] != 'online_unverified':
        result['status'] = 'TIMED_OUT'
        return result

    first = manifest['files'][0]['path']

    def transfer(staging):
        result['transfer_attempts'] += 1
        if fault == 'interrupted':
            target = staging / first
            target.parent.mkdir(parents=True, exist_ok=True)
            content = (source / first).read_bytes()
            target.write_bytes(content[:len(content) // 2])
            raise OSError('Injected partial-file transfer interruption')
        shutil.copytree(source, staging, dirs_exist_ok=True)
        if fault == 'missing_payload':
            (staging / first).unlink()
        elif fault == 'corrupt_payload':
            target = staging / first
            content = bytearray(target.read_bytes())
            content[0] ^= 1
            target.write_bytes(content)
        elif fault == 'changed_manifest':
            target = staging / 'manifest.json'
            target.write_bytes(target.read_bytes() + b'\n')

    result['delivery'] = deliver_verified(output_root, digest, transfer)
    result['status'] = result['delivery']['status']
    return result


def main():
    source = ROOT / 'data/synthetic'
    if validate(source) != 0:
        raise SystemExit('Source fixture failed validation')
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    git_status = subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT, text=True)
    run_id = uuid.uuid4().hex[:12]
    folder = ROOT / 'results' / ('delivery-comparison-' + run_id)
    folder.mkdir(parents=True, exist_ok=False)
    report_path = folder / 'report.json'
    artifacts = ROOT / 'data/delivery-comparison' / run_id
    report = {
        'started_at': now(), 'git_commit': commit, 'git_status': git_status,
        'python': sys.version,
        'scope': 'Virtual availability plus real local fixture copies and verification; no Azure transfers.',
        'availability_clock': 'virtual seconds',
        'delivery_clock': 'local UTC wall-clock timestamps',
        'combined_delivery_duration': None,
        'artifacts_retained': True, 'trials': [],
    }

    def save():
        temporary = report_path.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(report, indent=2) + '\n')
        temporary.replace(report_path)

    save()
    try:
        for index, (strategy, scenario, fault) in enumerate(cases()):
            trial = run_delivery_case(strategy, scenario, fault, source, artifacts / str(index))
            report['trials'].append(trial)
            save()
            print(f"{scenario['name']} / {strategy} / {fault}: {trial['status']}", flush=True)
        report['execution_status'] = 'completed'
    except Exception as error:
        report['execution_status'] = 'failed'
        report['error'] = str(error)
        raise
    finally:
        report['finished_at'] = now()
        save()
        print(f'Report: {report_path}', flush=True)


if __name__ == '__main__':
    main()
