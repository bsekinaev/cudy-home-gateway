"""Verify the journal and disposable config together, not just the decision string."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

INCIDENTS = Path(__file__).resolve().parents[2] / 'src/usr/lib/home-gateway/incidents.uc'
BEFORE, CANDIDATE = b'fixture: original\n', b'fixture: staged\n'
TARGETS = ('https://www.google.com/generate_204', 'https://cp.cloudflare.com/')


class FixtureDeadlineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir='/tmp', prefix='hg-main-fixture.')
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.live = base / 'fixture-passwall2'
        self.journal = base / 'main-intent.json'
        self.env = dict(os.environ, HG_NOTIFICATION_STATE_DIR=str(base), HG_MAIN_CONFIG_FILE=str(self.live),
                        HG_MAIN_FIXTURE_WINDOW='30', HG_MAIN_FIXTURE_PROCD='0')
        for path, data in ((self.live, BEFORE), (base / 'main-intent.passwall2', BEFORE),
                           (base / 'main-intent.candidate', CANDIDATE)):
            path.write_bytes(data)
            path.chmod(0o600)
        # Start from an already-staged synthetic operation; no UCI or production config.
        self.journal.write_text(json.dumps(dict(schema_version=1, phase='PREPARED', id='a' * 32,
            candidate='backup', before_sha256=hashlib.sha256(BEFORE).hexdigest(),
            candidate_sha256=hashlib.sha256(CANDIDATE).hexdigest())))
        self.invoke('apply', 100)
        tx = json.loads(self.journal.read_text())
        self.assertEqual((tx['phase'], tx['deadline_uptime'], self.live.read_bytes()), ('APPLIED', 130, CANDIDATE))
        self.witness = {'socks': 'OK', 'receipt': {'schema_version': 1, 'token': tx['token'], 'checks': [
            dict(Target=url, HTTP='204', CurlExit=0, Passed=True) for url in TARGETS]}}

    def invoke(self, mode, uptime, *, sample=None, rc=0):
        proc = subprocess.run(
            ['ucode', str(INCIDENTS), '/usr/bin/gateway', 'transaction-fixture-' + mode],
            env=dict(self.env, HG_MAIN_FIXTURE_UPTIME=str(uptime)), input=json.dumps(sample),
            capture_output=True, text=True, timeout=5)
        self.assertEqual(proc.returncode, rc, proc.stderr)

    def verify_then_replay(self, uptime, phase, data):
        self.invoke('verify', uptime, sample=self.witness)
        self.assertEqual((json.loads(self.journal.read_text())['phase'], self.live.read_bytes()), (phase, data))
        terminal = self.journal.read_bytes()
        self.invoke('verify', uptime, sample=self.witness, rc=75)
        self.assertEqual((self.journal.read_bytes(), self.live.read_bytes()), (terminal, data))

    def test_last_second_before_deadline_can_commit_once(self):
        self.verify_then_replay(129, 'COMMITTED', CANDIDATE)

    def test_at_deadline_restore_bytes_instead_of_committing_late_witness(self):
        self.verify_then_replay(130, 'ROLLED_BACK', BEFORE)

    def test_other_boot_cannot_commit_even_before_deadline(self):
        self.journal.write_text(json.dumps(dict(json.loads(self.journal.read_text()), boot_id='previous-boot')))
        self.verify_then_replay(129, 'ROLLED_BACK', BEFORE)

    def test_new_bytes_only_mode_is_explicit_false(self):
        tx = json.loads(self.journal.read_text())
        self.assertIn('fixture_service', tx)
        self.assertIs(tx['fixture_service'], False)

    def test_legacy_absent_mode_on_nonservice_host_can_recover_bytes(self):
        tx = json.loads(self.journal.read_text())
        tx.pop('fixture_service', None)
        tx['phase'] = 'RESTORING'
        self.journal.write_text(json.dumps(tx))
        self.invoke('watch', 131)
        final = json.loads(self.journal.read_text())
        self.assertEqual((final['phase'], self.live.read_bytes()), ('ROLLED_BACK', BEFORE))
        self.assertIn('fixture_service', final)
        self.assertIs(final['fixture_service'], False)

    def test_explicit_null_and_malformed_modes_are_not_legacy_absent(self):
        for state in (None, 'true', 1, {}):
            tx = dict(json.loads(self.journal.read_text()), fixture_service=state, phase='RESTORING')
            self.journal.write_text(json.dumps(tx))
            stored, content = self.journal.read_bytes(), self.live.read_bytes()
            self.invoke('watch', 131, rc=75)
            self.assertEqual((self.journal.read_bytes(), self.live.read_bytes()), (stored, content))

    def test_explicit_false_cannot_be_upgraded_by_environment(self):
        tx = dict(json.loads(self.journal.read_text()), fixture_service=False, phase='RESTORING')
        self.journal.write_text(json.dumps(tx))
        stored, content = self.journal.read_bytes(), self.live.read_bytes()
        self.env['HG_MAIN_FIXTURE_PROCD'] = '1'
        self.invoke('watch', 131, rc=75)
        self.assertEqual((self.journal.read_bytes(), self.live.read_bytes()), (stored, content))
        self.env['HG_MAIN_FIXTURE_PROCD'] = '0'
        self.invoke('watch', 131)
        self.assertEqual((json.loads(self.journal.read_text())['phase'], self.live.read_bytes()), ('ROLLED_BACK', BEFORE))

    def test_foreign_edit_at_deadline_is_not_overwritten(self):
        self.live.write_bytes(b'foreign edit')
        applied = self.journal.read_bytes()
        self.invoke('verify', 130, sample=self.witness, rc=75)
        self.assertEqual((self.journal.read_bytes(), self.live.read_bytes()), (applied, b'foreign edit'))
