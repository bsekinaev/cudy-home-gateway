import copy
import json
import subprocess
import unittest
from pathlib import Path


INCIDENTS = Path(__file__).resolve().parents[2] / 'src/usr/lib/home-gateway/incidents.uc'
BOOT = '5589c1a2-6ab0-4dca-8dc6-3da975204681'
INCARNATION = '2bc35a28-9016-4f07-8fc8-ba5955ef460c'
CONTEXT = 'c' * 64
EPOCH = 1800000000


def snapshot(sequence, uptime):
    return {
        'schema_version': 1,
        'observation': {'schema_version': 1, 'boot_id': BOOT, 'context': CONTEXT,
                        'valid': True, 'incarnation': INCARNATION, 'sequence': sequence,
                        'started_uptime': uptime - 3, 'finished_uptime': uptime},
        'components': {
            name: {'state': state,
                   'sample': {'boot_id': BOOT, 'context': CONTEXT, 'source': 'live_probe',
                              'valid': True, 'id': f'{BOOT}:{INCARNATION}:{sequence}:{name}',
                              'checked_uptime': uptime, 'expires_uptime': uptime + 120}}
            for name, state in [('wan', 'OK'), ('main', 'DEGRADED')]},
        'external_evidence': {
            name: {'state': state, 'source': 'live_probe', 'freshness': 'live',
                   'checked_at': EPOCH - 1, 'age_seconds': 1, 'probe_attempts': attempts,
                   'secondary_attempted': attempts == 2}
            for name, state, attempts in [('direct_egress', 'OK', 1), ('main_egress', 'UNKNOWN', 2)]}}


def policy(now=1000):
    return {'schema_version': 1, 'enabled': True, 'owner': 'exclusive',
            'boot_id': BOOT, 'context': CONTEXT, 'now_uptime': now, 'now_epoch': EPOCH,
            'active': 'current', 'allowed': ['current', 'first', 'second'],
            'incident': {'incident_id': 'main-123', 'component': 'main', 'state': 'DEGRADED',
                         'opened_boot_id': BOOT, 'opened_context': CONTEXT, 'opened_uptime': 1},
            'ledger': {'schema_version': 1, 'episode_id': None, 'attempted': [], 'last_attempt': None},
            'observations': [snapshot(i, now - (3-i)*12) for i in (1, 2, 3)]}


class AutoPolicyTests(unittest.TestCase):
    def evaluate(self, payload, decision='HOLD'):
        result = subprocess.run(['ucode', str(INCIDENTS), '/usr/bin/gateway', 'auto-policy'],
                                input=json.dumps(payload), text=True, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        output = json.loads(result.stdout)
        self.assertIs(output['changes_applied'], False)
        self.assertEqual(output['decision'], decision, output)
        if decision == 'HOLD':
            self.assertIsNone(output['candidate'])
            self.assertIsNone(output['reservation'])
            self.assertTrue(output['reason'])
        return output

    def test_reserve_before_probe_and_exhaust_once_per_incident(self):
        payload = policy()
        first = self.evaluate(payload, 'PROBE_CANDIDATE')
        self.assertEqual((first['source'], first['candidate']), ('configured', 'first'))
        self.assertEqual(first['reservation'], {'schema_version': 1, 'episode_id': 'main-123',
                         'attempted': ['first'], 'last_attempt': {'boot_id': BOOT, 'uptime': 1000}})
        for when in [1000, 1899]:
            self.evaluate({**policy(when), 'ledger': first['reservation']})
        next_attempt = self.evaluate({**policy(1900), 'ledger': first['reservation']}, 'PROBE_CANDIDATE')
        self.assertEqual(next_attempt['candidate'], 'second')
        self.assertEqual(next_attempt['reservation']['attempted'], ['first', 'second'])
        self.evaluate({**policy(2800), 'ledger': next_attempt['reservation']})

    def test_attempt_cap_does_not_reset_when_configured_list_changes(self):
        p = policy()
        p['ledger'] = {'schema_version': 1, 'episode_id': 'main-123',
                       'attempted': ['one','two','three'], 'last_attempt': {'boot_id': BOOT, 'uptime': 10}}
        self.evaluate(p)

    def test_first_attempt_in_new_episode_still_obeys_global_cooldown_even_after_reboot(self):
        for last_boot, uptime, now, allow in [(BOOT, 120, 1019, False), (BOOT, 120, 1020, True),
                                              (INCARNATION, 400000, 899, False),
                                              (INCARNATION, 400000, 900, True)]:
            with self.subTest(last_boot=last_boot, now=now):
                p = policy(now)
                p['ledger'] = {'schema_version': 1, 'episode_id': 'main-122', 'attempted': ['first'],
                               'last_attempt': {'boot_id': last_boot, 'uptime': uptime}}
                result = self.evaluate(p, 'PROBE_CANDIDATE' if allow else 'HOLD')
                if allow:
                    self.assertEqual(result['reservation']['attempted'], ['first'])

    def test_missing_owner_evidence_or_interlock_never_reserves(self):
        cases = [
            ('enabled', False), ('enabled', 1), ('owner', 'passwall'), ('owner', None), ('schema_version', '1'),
            ('boot_id', INCARNATION), ('context', 'f'*64), ('allowed', []),
            ('allowed', ['a','b','c','d']), ('allowed', ['one','one']), ('allowed', ['../other']),
            ('allowed', ['current']), ('active', None), ('now_uptime', -2), ('now_uptime', 1300), ('ledger', None),
            ('ledger', {}), ('incident', None), ('observations', []),
        ]
        for field, value in cases:
            with self.subTest(field=field, value=value):
                self.evaluate({**policy(), field: value})
        for field, value in [('opened_boot_id', INCARNATION), ('opened_context','0'*64),
                             ('opened_uptime', 9999), ('component', 'wan'), ('incident_id','main/')]:
            p = policy()
            p['incident'][field] = value
            self.evaluate(p)

    def test_each_failure_requires_distinct_scoped_current_two_endpoint_evidence(self):
        cases = [
            ('observation','valid', False), ('observation','sequence', 1),
            ('observation','incarnation', BOOT), ('observation','context','e'*64),
            ('observation','boot_id', INCARNATION), ('observation','finished_uptime', 1300),
            ('components.wan','state','DOWN'), ('components.main','state','OK'),
            ('components.wan.sample','source','cache'), ('components.main.sample','id','reused'),
            ('components.main.sample','expires_uptime',990), ('components.main.sample','valid',False),
            ('external_evidence.direct_egress','source','cache'), ('external_evidence.direct_egress','state','DOWN'),
            ('external_evidence.direct_egress','age_seconds',200), ('external_evidence.main_egress','state','OK'),
            ('external_evidence.main_egress','freshness','cached'), ('external_evidence.main_egress','probe_attempts',1),
            ('external_evidence.main_egress','secondary_attempted',False), ('external_evidence.main_egress','probe_attempts','2'),
        ]
        for path, field, value in cases:
            with self.subTest(path=path, field=field, value=value):
                p = policy()
                row = p['observations'][1]
                for part in path.split('.'):
                    row = row[part]
                row[field] = value
                self.evaluate(p)
        p = policy()
        p['observations'][1] = copy.deepcopy(p['observations'][0])
        self.evaluate(p)

    def test_oldest_vote_must_not_reach_its_expiry_at_decision_time(self):
        for age, decision, reason in [(119, 'PROBE_CANDIDATE', 'confirmed_main_failure'),
                                      (120, 'HOLD', 'stale_or_unbound_sample'),
                                      (121, 'HOLD', 'invalid_observation')]:
            with self.subTest(age=age):
                p = policy(now=1000)
                p['observations'] = [snapshot(1, 1000 - age), snapshot(2, 940), snapshot(3, 1000)]
                self.assertEqual(self.evaluate(p, decision)['reason'], reason)

    def test_reported_expiry_must_match_the_v1_producers_120_second_budget(self):
        for name in ['wan', 'main']:
            for delta in [-1, 1]:
                with self.subTest(name=name, delta=delta):
                    p = policy()
                    p['observations'][0]['components'][name]['sample']['expires_uptime'] += delta
                    self.assertEqual(self.evaluate(p)['reason'], 'stale_or_unbound_sample')

    def test_placeholder_anywhere_in_allowed_blocks_the_entire_proposal(self):
        for allowed in [['current', 'examplenode', 'second'], ['current', 'first', 'ExampleNode']]:
            with self.subTest(allowed=allowed):
                p = policy()
                p['allowed'] = allowed
                self.assertEqual(self.evaluate(p)['reason'], 'placeholder_candidate')

    def test_unknown_wan_never_reserves_despite_repeated_main_failures(self):
        for path, key in [('components', 'wan'), ('external_evidence', 'direct_egress')]:
            with self.subTest(path=path):
                p = policy()
                p['observations'][1][path][key]['state'] = 'UNKNOWN'
                self.assertEqual(self.evaluate(p)['reason'], 'wan_unavailable')

    def test_corrupt_or_missing_ledger_is_not_a_fresh_install(self):
        last = {'boot_id': BOOT, 'uptime': 10}
        for attempts, last_attempt in [(['first'], None), (['first', 'first'], last),
                                       (['a', 'b', 'c', 'd'], last), ([], last), (['../node'], last),
                                       (['first'], {'boot_id': BOOT, 'uptime': 1300})]:
            p = policy()
            p['ledger'].update(episode_id='main-122', attempted=attempts, last_attempt=last_attempt)
            self.evaluate(p)
        p = policy()
        del p['ledger']['last_attempt']
        self.evaluate(p)

    def test_vtest_reorders_only_configured_nodes_from_this_boot_and_context(self):
        p = policy()
        p['expected'] = {'provider_sha256': '1'*64, 'summary_sha256': '2'*64, 'boot_id': BOOT}
        p['report'] = {'schema_version': 1, 'complete': True, 'context': CONTEXT, 'generated_at': EPOCH-2,
                       'ranked': [{'id':'outside','eligible':True}, {'id':'second','eligible':True}],
                       'receipt': {**p['expected'], 'schema_version': 1, 'exit_code': 0, 'run_id':'20261129-010203',
                                   'started_at': EPOCH-10, 'finished_at': EPOCH-2,
                                   'context_before': CONTEXT, 'context_after': CONTEXT}}
        self.assertEqual(self.evaluate(p, 'PROBE_CANDIDATE')['candidate'], 'second')
        old = copy.deepcopy(p)
        old['expected']['boot_id'] = old['report']['receipt']['boot_id'] = INCARNATION
        self.assertEqual(self.evaluate(old, 'PROBE_CANDIDATE')['candidate'], 'first')
        p['now_epoch'] += 21601
        result = self.evaluate(p, 'PROBE_CANDIDATE')
        self.assertEqual((result['candidate'], result['source']), ('first','configured'))
