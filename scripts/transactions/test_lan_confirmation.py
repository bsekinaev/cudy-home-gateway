"""Exercise the router CLI and persistent operation journal with an isolated config."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
GATEWAY = ROOT / 'src/usr/bin/gateway'
LIB = ROOT / 'src/usr/lib/home-gateway'
TARGETS = ('https://www.google.com/generate_204', 'https://cp.cloudflare.com/')


class LanConfirmation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.lib = self.base / 'lib'
        self.lib.mkdir()
        for name in ('common.sh', 'incidents.uc', 'vpn.sh'):
            (self.lib / name).write_bytes((LIB / name).read_bytes())
        with (self.lib / 'vpn.sh').open('a') as f:
            f.write('\nhg_main_verify_runtime() { [ "$1" = backup ] && [ ! -f "$HG_MAIN_CONFIG_FILE.failed" ]; }\n')
        for name, data in (('main-intent.passwall2', b'original'), ('main-intent.candidate', b'candidate'),
                           ('live', b'candidate')):
            path = self.base / name
            path.write_bytes(data)
            path.chmod(0o600)
        self.env = dict(os.environ, HG_LIBDIR=str(self.lib), HG_NOTIFICATION_STATE_DIR=str(self.base),
                        HG_MAIN_CONFIG_FILE=str(self.base / 'live'))
        self.journal = self.base / 'main-intent.json'
        up = int(float(Path('/proc/uptime').read_text().split()[0]))
        self.tx = dict(schema_version=1, id='a' * 32, token='b' * 32, phase='APPLIED', candidate='backup',
                       boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
                       apply_uptime=up, deadline_uptime=up + 120,
                       before_sha256=hashlib.sha256(b'original').hexdigest(),
                       candidate_sha256=hashlib.sha256(b'candidate').hexdigest())
        self.journal.write_text(json.dumps(self.tx))
        self.receipt = dict(schema_version=2, transaction_id=self.tx['id'], token=self.tx['token'],
                            boot_id=self.tx['boot_id'], checks=[
                                dict(Target=url, HTTP='204', CurlExit=0, Passed=True) for url in TARGETS])

    def invoke(self, mode, payload=None, ident=None):
        return subprocess.run([os.environ.get('HG_TEST_BUSYBOX', 'busybox'), 'ash', str(GATEWAY),
                               'main-transaction', mode, ident or self.tx['id']], env=self.env,
                              input=json.dumps(payload), text=True, capture_output=True, timeout=8)

    def test_commit_exactly_once_after_runtime_and_lan(self):
        challenge = self.invoke('challenge')
        self.assertEqual(challenge.returncode, 0, challenge.stderr)
        data = json.loads(challenge.stdout)
        self.assertEqual(set(data), {'schema_version', 'transaction_id', 'token', 'boot_id', 'phase',
                                     'issued_uptime', 'deadline_uptime'})
        self.assertEqual((data['schema_version'], data['token'], data['phase']), (2, self.tx['token'], 'VERIFYING'))
        confirm = self.invoke('confirm', self.receipt)
        self.assertEqual(confirm.returncode, 0, confirm.stderr)
        self.assertEqual(json.loads(confirm.stdout), dict(schema_version=2, transaction_id=self.tx['id'], phase='COMMITTED'))
        self.assertEqual(json.loads(self.journal.read_text())['phase'], 'COMMITTED')
        self.assertNotEqual(self.invoke('confirm', self.receipt).returncode, 0)
        self.assertNotEqual(self.invoke('challenge').returncode, 0)

    def test_reject_invalid_or_stale_witness_without_changing_config_or_phase(self):
        for changes in ({'boot_id': 'other'}, {'token': 'c' * 32}, {'transaction_id': 'd' * 32},
                        {'schema_version': 1}, {'checks': [self.receipt['checks'][0]] * 2},
                        {'checks': [self.receipt['checks'][0], dict(self.receipt['checks'][1], CurlExit=False)]},
                        {'checks': [self.receipt['checks'][0], dict(self.receipt['checks'][1], Passed=1)]}):
            self.assertNotEqual(self.invoke('confirm', dict(self.receipt, **changes)).returncode, 0)
        for change in ({'phase': 'PREPARED'}, {'boot_id': 'old'}, {'deadline_uptime': 1}):
            self.journal.write_text(json.dumps(dict(self.tx, **change)))
            self.assertNotEqual(self.invoke('challenge').returncode, 0)
            self.assertNotEqual(self.invoke('confirm', self.receipt).returncode, 0)
        self.journal.write_text(json.dumps(self.tx))
        self.assertNotEqual(self.invoke('challenge', ident='c' * 32).returncode, 0)
        (self.base / 'live.failed').touch()
        self.assertNotEqual(self.invoke('confirm', self.receipt).returncode, 0)
        (self.base / 'live').write_bytes(b'external-edit')
        self.assertNotEqual(self.invoke('confirm', self.receipt).returncode, 0)
        self.assertEqual((self.base / 'live').read_bytes(), b'external-edit')
        self.assertEqual(json.loads(self.journal.read_text())['phase'], 'APPLIED')
