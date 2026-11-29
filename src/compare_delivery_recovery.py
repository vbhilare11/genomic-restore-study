"""Virtual monitoring plus real local, journaled delivery-recovery checks."""
import hashlib
import json
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

from compare_event_strategies import SCENARIOS, STRATEGIES, run_case
from delivery_coordinator import DeliveryCoordinator
from validate_dataset import validate
from verified_delivery import now

ROOT = Path(__file__).resolve().parents[1]
RECOVERY_CASES = (
    'after_intent', 'after_publish', 'before_ready_commit', 'after_ready_commit',
    'corrupt_after_publish', 'missing_ready_artifact', 'ambiguous_artifacts',
    'transfer_failure', 'during_transfer',
)


class InjectedStop(BaseException):
    """Controlled interruption caught only by the experiment driver."""


def cases():
    for scenario in SCENARIOS:
        for strategy in STRATEGIES:
            yield strategy, scenario, 'normal'
    normal = next(s for s in SCENARIOS if s['name'] == 'normal')
    for fault in RECOVERY_CASES:
        for strategy in STRATEGIES:
            yield strategy, normal, fault


def run_recovery_case(strategy, scenario, fault, source, output_root):
    if fault not in ('normal', *RECOVERY_CASES):
        raise ValueError('Unknown recovery case')
    source = Path(source)
    manifest_bytes = (source / 'manifest.json').read_bytes()
    manifest = json.loads(manifest_bytes)
    digest = hashlib.sha256(manifest_bytes).hexdigest()
    availability = run_case(strategy, scenario, manifest)
    trial = {
        'strategy': strategy, 'scenario': scenario['name'], 'recovery_case': fault,
        'manifest_sha256': digest, 'availability': availability,
        'transfer_attempts': 0, 'recovery_transfer_attempts': 0,
        'status': 'TIMED_OUT', 'started_at': now(),
    }
    if availability['status'] != 'online_unverified':
        trial['finished_at'] = now()
        return trial

    output_root = Path(output_root)
    output_root.mkdir(parents=True, exist_ok=False)
    database = output_root / 'delivery.sqlite3'
    artifacts = output_root / 'artifacts'
    first = manifest['files'][0]['path']
    coordinator = DeliveryCoordinator(database, artifacts)
    calls = []

    def transfer(staging):
        calls.append('transfer')
        if fault in ('transfer_failure', 'during_transfer'):
            target = staging / first
            target.parent.mkdir(parents=True, exist_ok=True)
            content = (source / first).read_bytes()
            target.write_bytes(content[:len(content) // 2])
            if fault == 'during_transfer':
                raise InjectedStop('Injected interruption during transfer')
            raise OSError('Injected transfer failure')
        shutil.copytree(source, staging, dirs_exist_ok=True)

    def stop():
        raise InjectedStop('Injected interruption: ' + fault)

    hooks = {}
    if fault in ('after_intent', 'after_publish', 'before_ready_commit', 'after_ready_commit'):
        hooks[fault] = stop
    elif fault in ('corrupt_after_publish', 'ambiguous_artifacts'):
        hooks['after_publish'] = stop

    try:
        coordinator.register_job('job', digest)
        try:
            coordinator.deliver('job', transfer, **hooks)
        except InjectedStop as error:
            trial['injected_interruption'] = str(error)
        before = coordinator.record('job')
        trial['before_reopen_record'] = before
        trial['transfer_attempts'] = len(calls)
        root = Path(before['attempt_root'])
        candidates = list(root.glob('verified-*'))
        if fault == 'corrupt_after_publish':
            target = candidates[0] / first
            content = bytearray(target.read_bytes())
            content[0] ^= 1
            target.write_bytes(content)
        elif fault == 'missing_ready_artifact':
            shutil.rmtree(before['artifact_directory'])
        elif fault == 'ambiguous_artifacts':
            shutil.copytree(candidates[0], root / 'verified-extra')
    finally:
        coordinator.close()

    coordinator = DeliveryCoordinator(database, artifacts)
    before_recovery_calls = len(calls)
    try:
        recovered = coordinator.recover('job')
        repeated = coordinator.deliver('job', transfer)
        trial['recovered_record'] = recovered
        trial['repeated_delivery_record'] = repeated
        trial['status'] = repeated['status']
        trial['recovery_transfer_attempts'] = len(calls) - before_recovery_calls
    finally:
        coordinator.close()
    trial['finished_at'] = now()
    return trial


def main():
    source = ROOT / 'data/synthetic'
    if validate(source) != 0:
        raise SystemExit('Source fixture failed validation')
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()
    git_status = subprocess.check_output(['git', 'status', '--porcelain'], cwd=ROOT, text=True)
    run_id = uuid.uuid4().hex[:12]
    folder = ROOT / 'results' / ('recovery-comparison-' + run_id)
    folder.mkdir(parents=True, exist_ok=False)
    report_path = folder / 'report.json'
    outputs = ROOT / 'data/recovery-comparison' / run_id
    report = {
        'started_at': now(), 'git_commit': commit, 'git_status': git_status,
        'python': sys.version, 'trials': [], 'artifacts_retained': True,
        'scope': 'Virtual availability plus real local copies, exception injection, and SQLite reopening; no Azure or machine-crash tests.',
        'availability_clock': 'virtual seconds', 'recovery_clock': 'local UTC timestamps',
        'combined_delivery_duration': None,
    }

    def save():
        temporary = report_path.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(report, indent=2) + '\n')
        temporary.replace(report_path)

    save()
    try:
        for index, (strategy, scenario, fault) in enumerate(cases()):
            trial = run_recovery_case(strategy, scenario, fault, source, outputs / str(index))
            report['trials'].append(trial)
            save()
            print(f"{scenario['name']} / {strategy} / {fault}: {trial['status']}; "
                  f"transfers={trial['transfer_attempts']}; recovery_transfers={trial['recovery_transfer_attempts']}", flush=True)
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
