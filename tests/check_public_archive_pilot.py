"""Deterministic offline trial orchestration and restart checks."""
import copy
import gzip
import hashlib
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from run_public_archive_pilot import Pilot, SUBSCRIPTION, TENANT

PREFIX = 'public-hot/960f0932bc1c4c5fa4cd63be26fe5d1a'


def trial(case):
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        source = root / 'source'; source.mkdir()
        entries = []
        blobs = {}
        payloads = {}
        for mate in (1, 2):
            name = f'reads_{mate}.fastq.gz'
            data = gzip.compress(f'@read/{mate}\nACGT\n+\nIIII\n'.encode(), mtime=0)
            (source / name).write_bytes(data)
            entries.append({'sample_id': 'sample', 'mate': mate, 'path': name, 'size_bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()})
            payloads[PREFIX + '/' + name] = data
        raw = json.dumps({'schema_version': 1, 'files': entries}).encode()
        (source / 'manifest.json').write_bytes(raw)
        payloads[PREFIX + '/manifest.json'] = raw
        for name, data in payloads.items():
            blobs[name] = {'name': name, 'rehydratePriority': None, 'properties': {'blobTier': 'Hot', 'rehydrationStatus': None, 'contentLength': len(data)}}
        config = {'cost_estimate_reviewed': True, 'planning_budget_usd': 10,
                  'independent_trials': 1, 'rehydration_priority': 'Standard', 'target_tier': 'Hot', 'manifest_tier': 'Hot',
                  'poll_interval_seconds': 300, 'monitoring_timeout_seconds': 86400, 'prefix': PREFIX,
                  'storage': {'storage_account_name': 'test', 'storage_account_id': f'/subscriptions/{SUBSCRIPTION}/resourceGroups/test/providers/Microsoft.Storage/storageAccounts/test', 'container_name': 'test'},
                  'manifest_sha256': hashlib.sha256(raw).hexdigest(), 'payload_bytes': sum(e['size_bytes'] for e in entries), 'expected_read_pairs': 1}
        path = root / 'config.json'; path.write_text(json.dumps(config))
        calls = []; fail_inventory = [False]; fail_response = [case == 'ambiguous_response']; epoch = [0]
        def call(args, env):
            calls.append(args)
            if args[0] == 'git': return 'offline-fixture\n'
            if args[1] == 'version': return '{}'
            if args[1:3] == ['account', 'show']:
                return json.dumps({'id': SUBSCRIPTION, 'tenantId': 'wrong' if case == 'wrong_tenant' else TENANT})
            if args[1:4] == ['storage', 'account', 'show']:
                return json.dumps({'location': 'eastus2', 'kind': 'StorageV2', 'sku': {'name': 'Standard_LRS'}, 'isHnsEnabled': False})
            action = args[3]
            if action == 'list':
                if fail_inventory[0]:
                    fail_inventory[0] = False
                    raise OSError('Injected observation failure')
                return json.dumps(list(blobs.values()))
            name = args[args.index('--name') + 1]
            if action == 'set-tier':
                tier = args[args.index('--tier') + 1]
                if tier == 'Archive': blobs[name]['properties']['blobTier'] = 'Archive'
                else:
                    blobs[name]['properties']['rehydrationStatus'] = 'rehydrate-pending-to-hot'
                    blobs[name]['rehydratePriority'] = 'Standard'
                    if fail_response[0]:
                        fail_response[0] = False
                        raise OSError('Response lost after accepted request')
                return '{}'
            if action == 'download':
                data = payloads[name]
                if case == 'corrupt' and name.endswith(entries[0]['path']): data = bytes([data[0] ^ 1]) + data[1:]
                Path(args[args.index('--file') + 1]).write_bytes(data)
                return '{}'
            raise AssertionError(args)
        report = root / 'report.json'
        pilot = Pilot(path, report, {}, call, lambda: epoch[0])
        if case == 'wrong_tenant':
            try: pilot.start(source)
            except ValueError: pass
            else: raise AssertionError('Wrong tenant accepted')
            assert not any('set-tier' in c for c in calls)
            return
        try: pilot.start(source)
        except OSError:
            assert case == 'ambiguous_response'
            pilot = Pilot(path, report, {}, call, lambda: epoch[0])
            pilot.start(source)
        assert pilot.r['phase'] == 'WAITING'
        count = len([c for c in calls if 'set-tier' in c])
        assert count == 4, calls
        pilot = Pilot(path, report, {}, call, lambda: epoch[0])
        pilot.start(source)
        assert len([c for c in calls if 'set-tier' in c]) == count
        if case == 'changed_config':
            config['expected_read_pairs'] = 2
            path.write_text(json.dumps(config))
            try: Pilot(path, report, {}, call, lambda: epoch[0])
            except ValueError: return
            raise AssertionError('Changed config accepted')
        pilot.check(root / 'out')
        assert pilot.r['phase'] == 'WAITING' and not (root / 'out').exists()
        if case == 'timeout':
            epoch[0] = 86401
            pilot.check(root / 'out')
            assert pilot.r['phase'] == 'TIMED_OUT'
            return
        for name, blob in blobs.items():
            blob['properties'].update(blobTier='Hot', rehydrationStatus=None)
        if case == 'missing_payload':
            blobs.pop(PREFIX + '/' + entries[0]['path'])
            epoch[0] = 300
            pilot.check(root / 'out')
            assert pilot.r['phase'] == 'WAITING' and not (root / 'out').exists()
            return
        if case == 'observation_failure':
            fail_inventory[0] = True
            epoch[0] = 300
            pilot.check(root / 'out')
            assert pilot.r['phase'] == 'WAITING' and 'online_observed_at' not in pilot.r
        epoch[0] = 600
        pilot.check(root / 'out')
        assert pilot.r['phase'] == ('DELIVERY_FAILED' if case == 'corrupt' else 'VERIFIED')
        if case != 'corrupt': assert pilot.r['consumer']['read_pairs'] == 1
        else: assert 'consumer' not in pilot.r and not list((root / 'out').glob('verified-*'))
        assert len([c for c in calls if 'set-tier' in c]) == 4
        assert blobs[PREFIX + '/manifest.json']['properties']['blobTier'] == 'Hot'
        assert pilot.r['completion_observation_interval'][0] <= pilot.r['completion_observation_interval'][1]
        if case == 'delivery_kill':
            pilot.r['phase'] = 'DELIVERING'; pilot.save()
            restarted = Pilot(path, report, {}, call, lambda: epoch[0])
            try: restarted.check(root / 'out')
            except ValueError: pass
            else: raise AssertionError('Ambiguous delivery automatically retried')

for case in ('intact', 'ambiguous_response', 'observation_failure', 'missing_payload', 'corrupt', 'timeout', 'wrong_tenant', 'changed_config', 'delivery_kill'):
    trial(case)
    print('PASS:', case)
print('PASS: nine offline pilot cases; no live Azure requests.')
