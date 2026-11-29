import hashlib
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from compare_delivery_recovery import cases, run_recovery_case

SOURCE = ROOT / 'data/synthetic'
original = {
    str(p.relative_to(SOURCE)): hashlib.sha256(p.read_bytes()).hexdigest()
    for p in SOURCE.rglob('*') if p.is_file()
}


def require(value, message):
    if not value:
        raise SystemExit('FAIL: ' + message)


ready_cases = {'normal', 'after_publish', 'before_ready_commit', 'after_ready_commit'}
counts = Counter()
with tempfile.TemporaryDirectory() as temporary:
    for index, (strategy, scenario, fault) in enumerate(cases()):
        root = Path(temporary) / str(index)
        trial = run_recovery_case(strategy, scenario, fault, SOURCE, root)
        label = scenario['name'] + ' / ' + strategy + ' / ' + fault
        counts[trial['status']] += 1
        if scenario['name'] == 'never_available':
            require(trial['status'] == 'TIMED_OUT', label + ': wrong outcome')
            require(trial['transfer_attempts'] == 0, label + ': premature transfer')
            require('recovered_record' not in trial, label + ': recovery ran before availability')
            require(not root.exists(), label + ': output created before availability')
        else:
            expected = 'READY' if fault in ready_cases else 'FAILED'
            require(trial['status'] == expected, label + ': wrong final outcome')
            require(trial['recovered_record']['status'] == expected, label + ': wrong recovery outcome')
            require(trial['recovery_transfer_attempts'] == 0, label + ': transfer repeated during recovery')
            require(trial['transfer_attempts'] == (0 if fault == 'after_intent' else 1), label + ': wrong initial transfer count')
            if fault in ('after_intent', 'after_publish', 'before_ready_commit', 'corrupt_after_publish', 'ambiguous_artifacts', 'during_transfer'):
                require(trial['before_reopen_record']['status'] == 'DELIVERING', label + ': premature completion')
            final = trial['repeated_delivery_record']
            if expected == 'READY':
                artifact = Path(final['artifact_directory'])
                actual = {
                    str(p.relative_to(artifact)): hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in artifact.rglob('*') if p.is_file()
                }
                require(actual == original, label + ': recovered artifact differs')
                require(final['result']['verified_files'] == 6, label + ': wrong verified count')
            else:
                require(final['artifact_directory'] is None, label + ': failed job exposes READY artifact')
        print('PASS: ' + label)

require(counts == Counter({'READY': 24, 'FAILED': 18, 'TIMED_OUT': 3}), 'wrong totals')
current = {
    str(p.relative_to(SOURCE)): hashlib.sha256(p.read_bytes()).hexdigest()
    for p in SOURCE.rglob('*') if p.is_file()
}
require(current == original, 'source fixture changed')
print('PASS: 45 cases: 24 READY, 18 expected failures, 3 timeouts; no recovery retransfers.')
