"""Single-worker delivery journal with revalidation after interrupted publication."""
import json
import re
import sqlite3
import uuid
from pathlib import Path

from verified_delivery import deliver_verified, verify_artifact, now


class DeliveryCoordinator:
    def __init__(self, database, output_root):
        self.root = Path(output_root).resolve()
        self.db = sqlite3.connect(database)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA synchronous = FULL')
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS delivery_config (
                singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                output_root TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS deliveries (
                job_id TEXT PRIMARY KEY,
                manifest_sha256 TEXT NOT NULL,
                attempt_root TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL CHECK (status IN ('PENDING', 'DELIVERING', 'READY', 'FAILED')),
                artifact_directory TEXT,
                result_json TEXT,
                error TEXT,
                updated_at TEXT NOT NULL
            );
        """)
        row = self.db.execute('SELECT output_root FROM delivery_config WHERE singleton = 1').fetchone()
        if row is not None and row['output_root'] != str(self.root):
            self.db.close()
            raise ValueError('Database belongs to a different output root')
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO delivery_config VALUES (1, ?)', (str(self.root),))

    def register_job(self, job_id, manifest_sha256):
        if not isinstance(job_id, str) or not job_id:
            raise ValueError('Expected a nonempty job ID')
        if not isinstance(manifest_sha256, str) or not re.fullmatch(r'[a-f0-9]{64}', manifest_sha256):
            raise ValueError('Expected a lowercase SHA-256 manifest digest')
        with self.db:
            row = self.db.execute('SELECT manifest_sha256 FROM deliveries WHERE job_id = ?', (job_id,)).fetchone()
            if row is not None:
                if row['manifest_sha256'] != manifest_sha256:
                    raise ValueError('Job already belongs to a different manifest')
            else:
                root = self.root / ('job-' + uuid.uuid4().hex)
                self.db.execute(
                    'INSERT INTO deliveries(job_id, manifest_sha256, attempt_root, status, updated_at) VALUES (?, ?, ?, ?, ?)',
                    (job_id, manifest_sha256, str(root), 'PENDING', now()),
                )
        return self.record(job_id)

    def record(self, job_id):
        row = self.db.execute('SELECT * FROM deliveries WHERE job_id = ?', (job_id,)).fetchone()
        if row is None:
            raise KeyError(job_id)
        result = dict(row)
        result['result'] = json.loads(result.pop('result_json') or 'null')
        return result

    def _failed(self, job_id, error, details=None):
        with self.db:
            self.db.execute(
                'UPDATE deliveries SET status = ?, artifact_directory = NULL, error = ?, result_json = ?, updated_at = ? WHERE job_id = ?',
                ('FAILED', str(error), json.dumps(details), now(), job_id),
            )
        return self.record(job_id)

    def _ready(self, job_id, artifact, before_commit=None):
        row = self.record(job_id)
        attempt_root = Path(row['attempt_root'])
        artifact = Path(artifact)
        if attempt_root.parent != self.root or attempt_root.is_symlink():
            raise ValueError('Unexpected attempt directory')
        if artifact.parent != attempt_root or not artifact.name.startswith('verified-'):
            raise ValueError('Artifact is outside the registered attempt')
        verification = verify_artifact(artifact, row['manifest_sha256'])
        with self.db:
            self.db.execute(
                'UPDATE deliveries SET status = ?, artifact_directory = ?, result_json = ?, error = NULL, updated_at = ? WHERE job_id = ?',
                ('READY', str(artifact), json.dumps(verification), now(), job_id),
            )
            if before_commit is not None:
                before_commit()
        return self.record(job_id)

    def recover(self, job_id):
        row = self.record(job_id)
        if row['status'] in ('PENDING', 'FAILED'):
            return row
        root = Path(row['attempt_root'])
        if root.parent != self.root or root.is_symlink():
            return self._failed(job_id, 'Unexpected attempt directory')
        candidates = list(root.glob('verified-*'))
        if len(candidates) != 1:
            return self._failed(job_id, 'Expected exactly one published artifact for recovery')
        if row['status'] == 'READY' and str(candidates[0]) != row['artifact_directory']:
            return self._failed(job_id, 'Published artifact differs from recorded artifact')
        try:
            return self._ready(job_id, candidates[0])
        except Exception as error:
            return self._failed(job_id, error)

    def deliver(self, job_id, transfer, after_intent=None, after_publish=None,
                before_ready_commit=None, after_ready_commit=None):
        row = self.record(job_id)
        if row['status'] in ('DELIVERING', 'READY'):
            return self.recover(job_id)
        if row['status'] == 'FAILED':
            return row
        with self.db:
            self.db.execute('UPDATE deliveries SET status = ?, updated_at = ? WHERE job_id = ?',
                            ('DELIVERING', now(), job_id))
        if after_intent is not None:
            after_intent()
        result = deliver_verified(row['attempt_root'], row['manifest_sha256'], transfer)
        if result['status'] != 'READY':
            return self._failed(job_id, result.get('error', 'Delivery failed'), result)
        if after_publish is not None:
            after_publish()
        # Exceptions from this transaction intentionally leave a recoverable
        # DELIVERING row; published data is not a READY database record yet.
        final = self._ready(job_id, result['artifact_directory'], before_ready_commit)
        if after_ready_commit is not None:
            after_ready_commit()
        return final

    def close(self):
        self.db.close()
