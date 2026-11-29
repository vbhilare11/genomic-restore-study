"""One resumable, operator-run archive feasibility trial; not a strategy comparison."""
import argparse
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from archive_gate import evaluate
from check_paired_fastq import inspect_pair
from verified_delivery import deliver_verified, verify_artifact

ROOT = Path(__file__).resolve().parents[1]
SUBSCRIPTION = '518cf38b-320b-4485-a9a2-8b3eff87cb62'
TENANT = '291f16f0-9676-4038-808d-25e07e28c097'


def stamp(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


def execute(arguments, env):
    # Output is captured; credentials and token responses are never requested.
    return subprocess.check_output(arguments, cwd=ROOT, env=env, text=True, timeout=900)


class Pilot:
    def __init__(self, config_path, report_path, env, call=execute, clock=time.time):
        self.config_path, self.path = Path(config_path), Path(report_path)
        self.env, self.call, self.clock = env, call, clock
        raw = self.config_path.read_bytes()
        self.config = c = json.loads(raw)
        if not c.get('cost_estimate_reviewed') or c['planning_budget_usd'] != 10:
            raise ValueError('Expected reviewed $10 pilot configuration')
        if (c['independent_trials'], c['rehydration_priority'], c['target_tier'], c['manifest_tier'], c['poll_interval_seconds'], c['monitoring_timeout_seconds']) != (1, 'Standard', 'Hot', 'Hot', 300, 86400):
            raise ValueError('Unexpected pilot limits; revise protocol before execution')
        if c['prefix'] != 'public-hot/960f0932bc1c4c5fa4cd63be26fe5d1a':
            raise ValueError('Unexpected public dataset prefix')
        self.storage = c['storage']
        if self.storage['storage_account_id'].split('/')[2] != SUBSCRIPTION:
            raise ValueError('Unexpected subscription')
        self.common = ['--account-name', self.storage['storage_account_name'], '--auth-mode', 'login', '--subscription', SUBSCRIPTION, '--only-show-errors', '--output', 'json']
        digest = hashlib.sha256(raw).hexdigest()
        self.r = json.loads(self.path.read_text()) if self.path.exists() else None
        if self.r and self.r['config_sha256'] != digest:
            raise ValueError('Configuration changed since trial creation')
        self.config_digest = digest

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix('.json.tmp')
        temporary.write_text(json.dumps(self.r, indent=2) + '\n')
        temporary.replace(self.path)

    def authenticate(self):
        account = json.loads(self.call(['az', 'account', 'show', '--subscription', SUBSCRIPTION, '--output', 'json'], self.env))
        if account['id'] != SUBSCRIPTION or account['tenantId'] != TENANT:
            raise ValueError('Personal subscription/tenant authentication required')
        info = json.loads(self.call(['az', 'storage', 'account', 'show', '--name', self.storage['storage_account_name'], '--subscription', SUBSCRIPTION, '--output', 'json'], self.env))
        if (info['location'], info['kind'], info['sku']['name'], info.get('isHnsEnabled', False)) != ('eastus2', 'StorageV2', 'Standard_LRS', False):
            raise ValueError('Storage differs from cost-reviewed East US 2 flat Standard LRS account')

    def inventory(self):
        begin = self.clock()
        blobs = json.loads(self.call(['az', 'storage', 'blob', 'list', '--container-name', self.storage['container_name'], '--prefix', self.config['prefix'] + '/', *self.common], self.env))
        return {'started_at': stamp(begin), 'started_epoch': begin, 'observed_at': stamp(self.clock()), 'prefix': self.config['prefix'], 'storage_account': self.storage['storage_account_name'], 'container': self.storage['container_name'], 'blobs': blobs}

    def preparation(self):
        return {'prefix': self.config['prefix'], 'storage': self.storage, 'manifest': self.r['manifest']}

    def tier(self, name, value):
        action = {'blob': name, 'target_tier': value, 'started_at': stamp(self.clock()), 'status': 'started'}
        self.r['requests'].append(action)
        if value == 'Hot' and 'first_rehydration_request_epoch' not in self.r:
            self.r['first_rehydration_request_epoch'] = self.clock()
            self.r['deadline_epoch'] = self.clock() + self.config['monitoring_timeout_seconds']
        self.save()
        args = ['az', 'storage', 'blob', 'set-tier', '--container-name', self.storage['container_name'], '--name', name, '--tier', value]
        if value == 'Hot':
            args += ['--rehydrate-priority', 'Standard']
        self.call(args + self.common, self.env)
        action.update(status='response_succeeded', response_received_at=stamp(self.clock()))
        self.save()

    def start(self, source):
        self.authenticate()
        if self.r is None:
            raw = (Path(source) / 'manifest.json').read_bytes()
            if hashlib.sha256(raw).hexdigest() != self.config['manifest_sha256']:
                raise ValueError('Local manifest differs from pinned cloud round trip')
            verify_artifact(source, self.config['manifest_sha256'])
            manifest = json.loads(raw)
            entries = manifest['files']
            if len(entries) != 2 or sorted(e['mate'] for e in entries) != [1, 2] or sum(e['size_bytes'] for e in entries) != self.config['payload_bytes']:
                raise ValueError('Unexpected workload files')
            if any(Path(e['path']).name != e['path'] for e in entries):
                raise ValueError('Flat filenames required')
            observation = self.inventory()
            provisional = {'prefix': self.config['prefix'], 'storage': self.storage, 'manifest': manifest}
            if evaluate(provisional, observation):
                raise ValueError('Initial exact inventory must be Hot and complete')
            self.r = {'config_sha256': self.config_digest, 'config': self.config, 'manifest': manifest,
                      'started_at': stamp(self.clock()), 'phase': 'ARCHIVING', 'requests': [], 'observations': [], 'initial_inventory': observation,
                      'scope': 'One live trial; CLI invocations are not billable request counts.'}
            self.r['git_commit'] = self.call(['git', 'rev-parse', 'HEAD'], self.env).strip()
            self.r['python'] = sys.version
            self.r['git_status'] = self.call(['git', 'status', '--porcelain'], self.env)
            self.r['azure_cli'] = json.loads(self.call(['az', 'version', '--output', 'json'], self.env))
            self.save()
        if self.r['phase'] == 'ARCHIVING':
            for entry in self.r['manifest']['files']:
                name = self.config['prefix'] + '/' + entry['path']
                blobs = {b['name']: b for b in self.inventory()['blobs']}
                properties = blobs[name]['properties']
                if properties.get('contentLength') != entry['size_bytes']:
                    raise ValueError('Payload size changed before archive request')
                if properties.get('rehydrationStatus'):
                    raise ValueError('Unexpected pending rehydration during archive phase')
                if properties['blobTier'] == 'Hot':
                    self.tier(name, 'Archive')
                elif properties['blobTier'] != 'Archive':
                    raise ValueError('Unexpected payload tier')
            archived = self.inventory()
            blobs = {b['name']: b for b in archived['blobs']}
            if not all(blobs[self.config['prefix'] + '/' + e['path']]['properties']['blobTier'] == 'Archive' for e in self.r['manifest']['files']):
                raise ValueError('Archive confirmation incomplete; resume start later')
            self.r['archive_confirmation'] = archived
            self.r['last_blocked_observation_started_at'] = archived['started_at']
            self.r['phase'] = 'REHYDRATING'
            self.save()
        if self.r['phase'] == 'REHYDRATING':
            if self.clock() > self.r.get('deadline_epoch', float('inf')):
                self.r['phase'] = 'TIMED_OUT'
                self.save()
                print('Phase: TIMED_OUT')
                return
            for entry in self.r['manifest']['files']:
                name = self.config['prefix'] + '/' + entry['path']
                blobs = {b['name']: b for b in self.inventory()['blobs']}
                blob = blobs[name]
                properties = blob['properties']
                if properties.get('contentLength') != entry['size_bytes']:
                    raise ValueError('Payload size changed before rehydration request')
                pending = properties.get('rehydrationStatus')
                if pending:
                    if pending != 'rehydrate-pending-to-hot' or blob.get('rehydratePriority') != 'Standard':
                        raise ValueError('Unexpected pending target or priority')
                    continue
                if properties['blobTier'] == 'Archive':
                    self.tier(name, 'Hot')
                elif properties['blobTier'] != 'Hot':
                    raise ValueError('Unexpected payload tier')
            self.r['phase'] = 'WAITING'
            self.r['next_poll_epoch'] = self.clock()
            self.save()
        print('Phase:', self.r['phase'], flush=True)

    def check(self, output):
        if not self.r or self.r['phase'] not in ('WAITING', 'ONLINE_UNVERIFIED'):
            raise ValueError('Start first; terminal outcomes do not start a new trial')
        if self.r['phase'] == 'WAITING':
            begin = self.clock()
            if begin > self.r['deadline_epoch']:
                self.r['phase'] = 'TIMED_OUT'
                self.save()
                return
            try:
                observation = self.inventory()
                problems = evaluate(self.preparation(), observation)
                observation['problems'] = problems
                self.r['observations'].append(observation)
                if problems:
                    self.r['last_blocked_observation_started_at'] = observation['started_at']
                else:
                    self.r['phase'] = 'ONLINE_UNVERIFIED'
                    self.r['online_observed_at'] = observation['observed_at']
                    self.r['completion_observation_interval'] = [self.r['last_blocked_observation_started_at'], observation['observed_at']]
            except Exception as error:
                self.r['observations'].append({'started_at': stamp(begin), 'error': str(error), 'status': 'observation_failed'})
            self.r['next_poll_epoch'] = max(begin + 300, self.clock())
            if self.r['phase'] == 'WAITING' and self.clock() >= self.r['deadline_epoch']:
                self.r['phase'] = 'TIMED_OUT'
            self.save()
        if self.r['phase'] == 'ONLINE_UNVERIFIED':
            # A restart after transfer begins is preserved as unresolved, not retried automatically.
            self.r['phase'] = 'DELIVERING'
            self.save()
            try:
                names = [e['path'] for e in self.r['manifest']['files']] + ['manifest.json']
                def transfer(staging):
                    for name in names:
                        self.call(['az', 'storage', 'blob', 'download', '--container-name', self.storage['container_name'], '--name', self.config['prefix'] + '/' + name, '--file', str(staging / name), *self.common], self.env)
                self.r['delivery'] = deliver_verified(output, self.config['manifest_sha256'], transfer)
                self.save()
                if self.r['delivery']['status'] != 'READY':
                    raise ValueError(self.r['delivery'].get('error', 'Delivery failed'))
                artifact = Path(self.r['delivery']['artifact_directory'])
                entries = sorted(self.r['manifest']['files'], key=lambda e: e['mate'])
                counts = inspect_pair(artifact / entries[0]['path'], artifact / entries[1]['path'], progress=True)
                self.r['consumer'] = counts
                if counts['read_pairs'] != self.config['expected_read_pairs']:
                    raise ValueError('Read-pair count differs from pinned public workload')
                self.r['phase'] = 'VERIFIED'
            except Exception as error:
                self.r.update(phase='DELIVERY_FAILED', error=str(error))
            self.r['finished_at'] = stamp(self.clock())
            self.save()
        print('Phase:', self.r['phase'], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['start', 'watch'])
    parser.add_argument('--config', type=Path, default=ROOT / 'configs/experiments/public-archive-pilot-v1.json')
    args = parser.parse_args()
    env = os.environ.copy()
    env['AZURE_CONFIG_DIR'] = str(Path.home() / '.azure-genomic-restore-study')
    path = ROOT / 'results/public-archive-pilot-v1/report.json'
    lockdir = ROOT / 'data/runtime'
    lockdir.mkdir(parents=True, exist_ok=True)
    with (lockdir / 'public-archive-pilot-v1.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        pilot = Pilot(args.config, path, env)
        try:
            if args.action == 'start':
                pilot.start(ROOT / 'data/public/SRR2584863')
            else:
                pilot.authenticate()
                if not pilot.r:
                    raise ValueError('Run start first')
                while pilot.r['phase'] in ('WAITING', 'ONLINE_UNVERIFIED'):
                    delay = min(pilot.r.get('next_poll_epoch', 0), pilot.r.get('deadline_epoch', float('inf'))) - time.time()
                    if delay > 0:
                        time.sleep(min(delay, 30))
                        continue
                    pilot.check(ROOT / 'data/public-archive-pilot-v1')
                print('Final phase:', pilot.r['phase'])
                if pilot.r['phase'] != 'VERIFIED':
                    return 1
            return 0
        except KeyboardInterrupt:
            print('Paused. Resume with the same command and report; do not delete trial state.')
            return 130
        except Exception as error:
            if pilot.r:
                pilot.r['last_operator_error'] = {'at': stamp(time.time()), 'error': str(error)}
                pilot.save()
            print('STOPPED:', error, file=sys.stderr)
            return 1
        finally:
            print('Report:', path)


if __name__ == '__main__':
    sys.exit(main())
