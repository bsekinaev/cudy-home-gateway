"""AGT-001: actual incidents.uc tick and atomic local snapshot, synthetic Health Core input."""
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import threading
import time
import unittest

from test_projection import frame, INCARNATION, CONTEXT

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / 'src/usr/lib/home-gateway/incidents.uc'
PROJECT = Path(__file__).resolve().parent / 'project-health.uc'


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.runtime = self.base / 'runtime'
        self.runtime.mkdir(mode=0o700)
        self.state = self.base / 'state'
        self.state.mkdir()
        self.gateway = self.base / 'gateway'
        self.gateway.write_text(
            '#!/bin/sh\nprintf x >> "$HG_TEST_CALLS"\ncat "$HG_TEST_HEALTH"\n'
        )
        self.boot = Path('/proc/sys/kernel/random/boot_id').read_text().strip()
        self.env = dict(os.environ, HG_NOTIFICATION_STATE_DIR=str(self.state),
                        HG_NOTIFICATION_RUNTIME_DIR=str(self.runtime),
                        HG_TEST_CALLS=str(self.base/'calls'), HG_TEST_HEALTH=str(self.base/'health'),
                        HG_MONITOR_ACTIVE='1', HG_MONITOR_INCARNATION=INCARNATION,
                        HG_SIGNUM_EXPORT='1')
        self.env.pop('HG_INCIDENTS_LEGACY_SAMPLES', None)
        self.snapshot = self.runtime / 'signum/health.json'
        self.seq = 0

    def source(self, state='OK'):
        self.seq += 1
        uptime = int(float(Path('/proc/uptime').read_text().split()[0]))
        h = frame()['health']
        h['generated_at'] = {'epoch':int(time.time())}
        e = h['observation']
        e.update(boot_id=self.boot, sequence=self.seq, started_uptime=max(0, uptime-1),
                 finished_uptime=uptime)
        for name, item in h['components'].items():
            item['state'] = state
            item['sample'].update(boot_id=self.boot, checked_uptime=uptime,
                                  expires_uptime=uptime+120,
                                  id=f'{self.boot}:{INCARNATION}:{self.seq}:{name}')
        h['components']['redmi'] = {'state':'OK','reason':'SECRET_REDMi'}
        h['external_evidence']['direct_egress']['private_ip'] = '192.0.2.77'
        return h

    def tick(self, h=None, code=0):
        self.env['HG_MONITOR_SEQUENCE'] = str(self.seq)
        (self.base/'health').write_text(json.dumps(h) if h is not None else '{broken')
        result = subprocess.run(['ucode',str(ENGINE),str(self.gateway),'tick'],
                                env=self.env, capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,code,result.stderr)
        return result

    def read(self):
        raw = self.snapshot.read_bytes()
        self.assertLessEqual(len(raw),8192)
        return json.loads(raw)

    def test_default_disabled_and_single_probe(self):
        self.env.pop('HG_SIGNUM_EXPORT')
        self.tick(self.source())
        self.assertFalse(self.snapshot.exists())
        self.assertEqual((self.base/'calls').read_text(),'x')

    def test_real_tick_exports_allowlist_and_projects(self):
        h = self.source()
        self.tick(h)
        data = self.read()
        self.assertEqual(stat.S_IMODE(self.snapshot.stat().st_mode),0o600)
        self.assertEqual(stat.S_IMODE(self.snapshot.parent.stat().st_mode),0o700)
        self.assertEqual(set(data['components']),{'wan','main','torrent','dns'})
        self.assertEqual(data['observation']['sequence'],self.seq)
        for secret in ('PRIVATE_REASON','192.0.2.1','192.0.2.77','SECRET_REDMi'):
            self.assertNotIn(secret,self.snapshot.read_text())
        self.assertEqual((self.base/'calls').read_text(),'x')
        projected = self.project()
        self.assertEqual(projected['boot_id'],self.boot.replace('-',''))
        for name in ('wan','main','torrent','dns'):
            self.assertEqual(projected['observations'][name]['status'],'OK')

    def project(self):
        f = frame()
        f['sample_profile'] = 'ordered-v1'
        result = subprocess.run(['ucode',str(PROJECT),'snapshot'],input=json.dumps(f),
                                env=self.env,text=True,capture_output=True,timeout=10,check=True)
        value = json.loads(result.stdout)
        self.assertIsInstance(value,dict,(result.stdout,result.stderr))
        self.assertEqual(value['schema_version'],1)
        return value

    def test_bounded_reader_fails_closed(self):
        self.tick(self.source())
        baseline = self.snapshot.read_bytes()
        for case in ('malformed','oversize','wrong_mode','wrong_boot','future','disabled','symlink'):
            with self.subTest(case=case):
                self.snapshot.write_bytes(baseline)
                self.snapshot.chmod(0o600)
                if case == 'malformed':
                    self.snapshot.write_text('{broken')
                elif case == 'oversize':
                    self.snapshot.write_bytes(b'x'*8193)
                elif case == 'wrong_mode':
                    self.snapshot.chmod(0o644)
                elif case in ('wrong_boot','future'):
                    value = json.loads(baseline)
                    if case == 'wrong_boot':
                        value['observation']['boot_id'] = INCARNATION
                    else:
                        value['observation']['finished_uptime'] += 1000
                    self.snapshot.write_text(json.dumps(value))
                elif case == 'disabled':
                    self.env['HG_SIGNUM_EXPORT'] = '0'
                else:
                    self.snapshot.unlink()
                    victim = self.base/'reader-victim'
                    victim.write_bytes(baseline)
                    self.snapshot.symlink_to(victim)
                self.assertTrue(all(v == {'status':'UNKNOWN'}
                                    for v in self.project()['observations'].values()))
                if case == 'disabled':
                    self.env['HG_SIGNUM_EXPORT'] = '1'
                if case == 'symlink':
                    self.assertEqual(victim.read_bytes(),baseline)
                    self.snapshot.unlink()

    def test_invalid_cached_and_unconfirmed_evidence(self):
        h = self.source()
        h['components']['main']['sample']['source'] = 'cache'
        h['external_evidence']['direct_egress']['probe_attempts'] = 0
        self.tick(h)
        self.assertEqual(self.read()['components']['main'],{'state':'UNKNOWN'})
        self.assertEqual(self.read()['components']['wan'],{'state':'UNKNOWN'})
        h = self.source()
        h['observation']['valid'] = False
        self.tick(h)
        self.assertFalse(self.read()['observation']['valid'])
        self.assertEqual(self.read()['components'],{})

    def test_failed_health_invalidates_previous_snapshot(self):
        self.tick(self.source())
        self.assertTrue(self.read()['observation']['valid'])
        self.seq += 1
        self.tick(None,code=70)
        self.assertFalse(self.read()['observation']['valid'])

    def test_unsafe_target_does_not_break_local_tick(self):
        self.snapshot.parent.mkdir(mode=0o700)
        victim = self.base/'victim'
        victim.write_text('unchanged')
        self.snapshot.symlink_to(victim)
        result = self.tick(self.source())
        self.assertIn('SIGNUM snapshot unavailable',result.stderr)
        self.assertEqual(victim.read_text(),'unchanged')
        self.assertTrue(self.snapshot.is_symlink())
        self.assertTrue((self.runtime/'incidents.runtime.json').is_file())

    def test_atomic_reader_and_crash_staging(self):
        self.tick(self.source())
        staging = self.snapshot.parent/'health.next'
        staging.write_text('{partial')
        staging.chmod(0o600)
        stop = threading.Event()
        errors = []
        seen = set()
        def reader():
            while not stop.is_set():
                try:
                    value = self.read()
                    seen.add(value['observation']['sequence'])
                except Exception as exc:
                    errors.append(str(exc))
                    return
                time.sleep(0.001)
        thread = threading.Thread(target=reader)
        thread.start()
        try:
            for _ in range(5):
                self.tick(self.source())
            self.assertEqual(self.read()['observation']['sequence'],self.seq)
        finally:
            stop.set()
            thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        self.assertFalse(errors,errors)
        self.assertGreaterEqual(len(seen),2)
        self.assertFalse(staging.exists())
        self.assertEqual(len((self.base/'calls').read_text()),6)

    def test_unsafe_directory_and_nonmonitor_call(self):
        self.env['HG_MONITOR_ACTIVE'] = '0'
        self.tick(self.source())
        self.assertFalse(self.snapshot.exists())
        self.env['HG_MONITOR_ACTIVE'] = '1'
        self.snapshot.parent.mkdir(mode=0o755)
        result = self.tick(self.source())
        self.assertIn('SIGNUM snapshot unavailable',result.stderr)
        self.assertFalse(self.snapshot.exists())


if __name__ == '__main__':
    unittest.main()
