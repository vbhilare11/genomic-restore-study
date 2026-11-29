import hashlib
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from delivery_coordinator import DeliveryCoordinator

SOURCE = ROOT / 'data/synthetic'
manifest_bytes = (SOURCE / 'manifest.json').read_bytes()
digest = hashlib.sha256(manifest_bytes).hexdigest()
first = json.loads(manifest_bytes)['files'][0]['path']


def require(value, message):
    if not value:
        raise SystemExit('FAIL: ' + message)


def interruption():
    raise RuntimeError('Injected interruption')


class SimulatedStop(BaseException):
    pass


with tempfile.TemporaryDirectory() as temporary:
    for case in ('normal', 'after_intent', 'after_publish', 'before_ready_commit',
                 'after_ready_commit', 'corrupt_after_publish', 'missing_ready_artifact',
                 'ambiguous_artifacts', 'transfer_failure', 'during_transfer'):
        case_root = Path(temporary) / case
        case_root.mkdir()
        db = case_root / 'state.sqlite3'
        outputs = case_root / 'artifacts'
        coordinator = DeliveryCoordinator(db, outputs)
        coordinator.register_job('job', digest)
        calls = []

        def transfer(staging):
            calls.append('transfer')
            if case in ('transfer_failure', 'during_transfer'):
                (staging / first).write_bytes(b'partial')
                if case == 'during_transfer':
                    raise SimulatedStop()
                raise OSError('Injected transfer failure')
            shutil.copytree(SOURCE, staging, dirs_exist_ok=True)

        hooks = {}
        if case in ('after_intent', 'after_publish', 'before_ready_commit', 'after_ready_commit'):
            hooks[case] = interruption
        if case in ('corrupt_after_publish', 'ambiguous_artifacts'):
            hooks['after_publish'] = interruption
        try:
            coordinator.deliver('job', transfer, **hooks)
        except (RuntimeError, SimulatedStop):
            pass
        else:
            require(not hooks and case != 'during_transfer', case + ': injected stop missing')

        saved = coordinator.record('job')
        if case in ('after_intent', 'after_publish', 'before_ready_commit', 'corrupt_after_publish', 'ambiguous_artifacts', 'during_transfer'):
            require(saved['status'] == 'DELIVERING', case + ': interrupted operation marked complete')
        if case == 'after_ready_commit':
            require(saved['status'] == 'READY', 'committed READY lost')

        root = Path(saved['attempt_root'])
        candidates = list(root.glob('verified-*'))
        if case == 'corrupt_after_publish':
            target = candidates[0] / first
            content = bytearray(target.read_bytes())
            content[0] ^= 1
            target.write_bytes(content)
        elif case == 'missing_ready_artifact':
            shutil.rmtree(saved['artifact_directory'])
        elif case == 'ambiguous_artifacts':
            shutil.copytree(candidates[0], root / 'verified-extra')

        coordinator.close()
        coordinator = DeliveryCoordinator(db, outputs)
        recovered = coordinator.recover('job')
        expected = 'READY' if case in ('normal', 'after_publish', 'before_ready_commit', 'after_ready_commit') else 'FAILED'
        require(recovered['status'] == expected, case + ': unexpected recovery status')
        calls_before = len(calls)
        repeated = coordinator.deliver('job', transfer)
        require(repeated['status'] == expected, case + ': repeated delivery changed outcome')
        require(len(calls) == calls_before, case + ': implicit repeated transfer')
        require(len(calls) == (0 if case == 'after_intent' else 1), case + ': incorrect transfer count')
        if expected == 'READY':
            artifact = Path(recovered['artifact_directory'])
            require(artifact.is_dir(), case + ': recovered artifact missing')
            for source in SOURCE.rglob('*'):
                if source.is_file():
                    require((artifact / source.relative_to(SOURCE)).read_bytes() == source.read_bytes(), case + ': recovered contents differ')
        else:
            require(recovered['artifact_directory'] is None, case + ': failed job exposes READY artifact')
        try:
            coordinator.register_job('job', '0' * 64)
        except ValueError:
            pass
        else:
            raise SystemExit('FAIL: manifest identity changed')
        coordinator.close()
        try:
            wrong = DeliveryCoordinator(db, case_root / 'different-output')
        except ValueError:
            pass
        else:
            wrong.close()
            raise SystemExit('FAIL: output-root mismatch accepted')
        print('PASS: ' + case + ' -> ' + expected)

print('PASS: ten recovery cases; manifest and output-root bindings preserved.')
