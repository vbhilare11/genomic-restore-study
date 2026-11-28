import hashlib
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from compare_verified_delivery import cases, run_delivery_case

SOURCE = ROOT / 'data/synthetic'
original = {
    str(p.relative_to(SOURCE)): hashlib.sha256(p.read_bytes()).hexdigest()
    for p in SOURCE.rglob('*') if p.is_file()
}


def require(value, message):
    if not value:
        raise SystemExit('FAIL: ' + message)


counts = {'READY': 0, 'FAILED': 0, 'TIMED_OUT': 0}
with tempfile.TemporaryDirectory() as temporary:
    for index, (strategy, scenario, fault) in enumerate(cases()):
        root = Path(temporary) / str(index)
        trial = run_delivery_case(strategy, scenario, fault, SOURCE, root)
        label = scenario['name'] + ' / ' + strategy + ' / ' + fault
        counts[trial['status']] += 1
        if scenario['name'] == 'never_available':
            require(trial['status'] == 'TIMED_OUT', label + ': wrong outcome')
            require(trial['transfer_attempts'] == 0, label + ': premature transfer')
            require(trial['delivery'] is None, label + ': delivery attempted')
            require(not root.exists(), label + ': output created before availability')
        elif fault == 'none':
            require(trial['status'] == 'READY', label + ': intact delivery failed')
            require(trial['transfer_attempts'] == 1, label + ': incorrect attempt count')
            artifact = Path(trial['delivery']['artifact_directory'])
            require(artifact.is_dir(), label + ': artifact missing')
            require(trial['delivery']['verified_files'] == 6, label + ': wrong file count')
            actual = {
                str(p.relative_to(artifact)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in artifact.rglob('*') if p.is_file()
            }
            require(actual == original, label + ': published contents differ')
        else:
            require(trial['status'] == 'FAILED', label + ': faulty delivery accepted')
            require(trial['transfer_attempts'] == 1, label + ': incorrect attempt count')
            require('artifact_directory' not in trial['delivery'], label + ': artifact exposed')
            require(not list(root.glob('verified-*')), label + ': artifact published')
            require(Path(trial['delivery']['staging_directory']).is_dir(), label + ': failure evidence missing')
        print('PASS: ' + label)

require(counts == {'READY': 15, 'FAILED': 12, 'TIMED_OUT': 3}, 'incorrect outcome totals')
current = {
    str(p.relative_to(SOURCE)): hashlib.sha256(p.read_bytes()).hexdigest()
    for p in SOURCE.rglob('*') if p.is_file()
}
require(current == original, 'source fixture changed')
print('PASS: 30 integration cases: 15 READY, 12 expected failures, 3 timeouts.')
