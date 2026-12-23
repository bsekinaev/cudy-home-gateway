"""Offline native projection tests; never read actual gateway state or use network."""
import copy
import hashlib
import json
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
BOOT = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa'
INCARNATION = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'
CONTEXT = 'c' * 64


def frame():
    scope = dict(schema_version=1, valid=True, boot_id=BOOT, incarnation=INCARNATION,
                 sequence=7, started_uptime=90, finished_uptime=100, context=CONTEXT)
    components = {}
    for name in ('wan', 'main', 'torrent', 'dns'):
        components[name] = dict(state='OK', reason='PRIVATE_REASON',
                                sample=dict(valid=True, source='live_probe', boot_id=BOOT,
                                            context=CONTEXT, checked_uptime=100,
                                            expires_uptime=220,
                                            id=f'{BOOT}:{INCARNATION}:7:{name}'))
    return dict(gateway_id='gw_'+'a'*32, boot_id=BOOT, session_id='d'*64,
                challenge='e'*64, sequence=1, gateway_version='1.0.0-rc.3',
                uptime_seconds=101, previous_context=CONTEXT,
                health=dict(schema_version=1, observation=scope, components=components,
                            external_evidence=dict(direct_egress=dict(
                                state='OK', source='live_probe', probe_attempts=1)),
                            private_address='192.0.2.1'))


class ProjectionTests(unittest.TestCase):
    def run_projection(self, value):
        result = subprocess.run(['ucode', str(HERE/'project-health.uc')],
                                input=json.dumps(value), text=True, capture_output=True,
                                timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLessEqual(len(result.stdout.encode()), 8192)
        return json.loads(result.stdout)

    def test_pinned_contract(self):
        manifest = json.loads((HERE/'contract/manifest.json').read_text())
        self.assertEqual(manifest['source_commit'], 'bd3bbe8b9a94a587946a2ae48c7a6fea26751ed7')
        self.assertEqual(manifest['ordered_profile_commit'], 'd29c3d4ea6fe090e3e0627b3fadcb67a3452344c')
        workflow = (ROOT/'.github/workflows/ci.yml').read_text()
        # One CI-only checkout of the exact reviewed candidate, never persist credentials.
        pin = ('repository: bsekinaev/SIGNUM\n'
               f"          ref: {manifest['ordered_profile_commit']}\n"
               '          path: _signum_e2e\n'
               '          persist-credentials: false')
        self.assertEqual(workflow.count('repository: bsekinaev/SIGNUM'), 1)
        self.assertIn(pin, workflow)
        for name, digest in manifest['sha256'].items():
            self.assertEqual(hashlib.sha256((HERE/'contract'/name).read_bytes()).hexdigest(),
                             digest)

    def test_shape_and_privacy(self):
        result = self.run_projection(frame())
        canonical = json.loads((HERE/'contract/fixtures/valid/heartbeat.json').read_text())
        self.assertEqual(set(result), set(canonical))
        self.assertEqual(set(result['observations']), set(canonical['observations']))
        for name in ('wan','main','torrent','dns'):
            item = result['observations'][name]
            self.assertEqual(item['status'], 'OK')
            key = f'signum-live-v1:{BOOT}:{INCARNATION}:7:{name}'
            self.assertEqual(item['sample']['sample_id'],
                             hashlib.sha256(key.encode()).hexdigest()[:32])
            self.assertEqual(item['sample']['age_seconds'], 1)
        for name in ('health_core','lan_egress'):
            self.assertEqual(result['observations'][name], {'status':'UNKNOWN'})
        serialized = json.dumps(result)
        for private in (CONTEXT, 'PRIVATE_REASON', '192.0.2.1', INCARNATION):
            self.assertNotIn(private, serialized)

    def test_same_sample_stays_same_id_and_ages(self):
        f = frame()
        first = self.run_projection(f)
        f['sequence'] = 2
        f['uptime_seconds'] = 130
        later = self.run_projection(f)
        self.assertEqual(first['observations']['main']['sample']['sample_id'],
                         later['observations']['main']['sample']['sample_id'])
        self.assertEqual(later['observations']['main']['sample']['age_seconds'], 30)
        f['uptime_seconds'] = 220
        self.assertEqual(self.run_projection(f)['observations']['main'], {'status':'STALE'})

    def test_invalid_scope_and_context(self):
        for change in ('boot','context','invalid','future'):
            f = frame()
            if change == 'boot':
                f['health']['observation']['boot_id'] = INCARNATION
            elif change == 'context':
                f['previous_context'] = 'f'*64
            elif change == 'invalid':
                f['health']['observation']['valid'] = False
            else:
                f['health']['observation']['finished_uptime'] = 102
            self.assertTrue(all(v == {'status':'UNKNOWN'}
                                for v in self.run_projection(f)['observations'].values()))

    def test_cache_and_bad_sample_rejected(self):
        base = frame()
        for change in ('cache','context','id','future','valid'):
            f = copy.deepcopy(base)
            s = f['health']['components']['main']['sample']
            key, val = {
                'cache':('source','cache'), 'context':('context','f'*64),
                'id':('id','arbitrary'), 'future':('checked_uptime',102),
                'valid':('valid',False),
            }[change]
            s[key] = val
            self.assertEqual(self.run_projection(f)['observations']['main'],
                             {'status':'UNKNOWN'})

    def test_wan_requires_direct_evidence(self):
        f = frame()
        f['health']['external_evidence']['direct_egress']['probe_attempts'] = 0
        self.assertEqual(self.run_projection(f)['observations']['wan'], {'status':'UNKNOWN'})

    def test_invalid_wire_metadata(self):
        f = frame()
        f['sequence'] = True
        result = subprocess.run(['ucode',str(HERE/'project-health.uc')],
                                input=json.dumps(f),text=True,capture_output=True,timeout=10)
        self.assertEqual(result.returncode,2)
        self.assertEqual(result.stdout,'')


    def test_ordered_profile_matches_server_contract(self):
        f = frame()
        f['sample_profile'] = 'ordered-v1'
        result = self.run_projection(f)
        for name in ('wan', 'main', 'torrent', 'dns'):
            key = f"signum-ordered-v1:{BOOT.replace('-', '')}:{name}:100"
            self.assertEqual(result['observations'][name]['sample']['sample_id'],
                             hashlib.sha256(key.encode('ascii')).hexdigest()[:32])
        self.assertNotIn('sample_profile', result)
        f['sequence'] = 2
        f['uptime_seconds'] = 130
        later = self.run_projection(f)
        self.assertEqual(later['observations']['main']['sample']['sample_id'],
                         result['observations']['main']['sample']['sample_id'])
        self.assertEqual(later['observations']['main']['sample']['age_seconds'], 30)
        f['previous_context'] = 'f' * 64
        self.assertTrue(all(v == {'status':'UNKNOWN'}
                            for v in self.run_projection(f)['observations'].values()))

    def test_ordered_identity_does_not_change_with_cycle_sequence(self):
        f = frame()
        f['sample_profile'] = 'ordered-v1'
        first = self.run_projection(f)
        f['health']['observation']['sequence'] = 8
        for name in ('wan', 'main', 'torrent', 'dns'):
            f['health']['components'][name]['sample']['id'] = f'{BOOT}:{INCARNATION}:8:{name}'
        later = self.run_projection(f)
        self.assertEqual(first['observations'], later['observations'])

    def test_invalid_profile_fails_closed(self):
        f = frame()
        f['sample_profile'] = 'unsupported'
        result = subprocess.run(['ucode', str(HERE/'project-health.uc')],
                                input=json.dumps(f), text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, '')
