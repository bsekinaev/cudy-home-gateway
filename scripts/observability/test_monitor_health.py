"""Observation envelope from production health adapter with fixed status fixtures."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
ROOT = Path(__file__).resolve().parents[2]

class MonitorHealthTests(unittest.TestCase):
    def collect(self, extra='', env_extra=None, human=False):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, HG_LIBDIR=str(ROOT/'src/usr/lib/home-gateway'),
                       HG_MONITOR_CONFIG_DIR=tmp, HG_MONITOR_GENERATED_DIR=tmp,
                       HG_MONITOR_INCARNATION='11111111-1111-1111-1111-111111111111',
                       HG_MONITOR_SEQUENCE='7', HG_MONITOR_ACTIVE='1')
            env.update(env_extra or {})
            code = r''' . "$HG_LIBDIR/common.sh"
. "$HG_LIBDIR/health.sh"
hg_status_collect() {
 HG_NETWORK_WAN_STATE=OK; HG_DNS_STATE=OK; HG_VPN_MAIN_STATE=OK
 HG_TORRENT_STATE=OK; HG_REDMI_STATE=OK; HG_ASATA_STATE=OK; HG_TAILSCALE_STATE=OK
 HG_NETWORK_DIRECT_STATE=OK; HG_NETWORK_DIRECT_SOURCE=live_probe
 HG_VPN_EGRESS_STATE=OK; HG_VPN_EGRESS_SOURCE=live_probe
 HG_TORRENT_EGRESS_STATE=OK; HG_TORRENT_EGRESS_SOURCE=live_probe
 HG_NETWORK_DIRECT_PROBE_ATTEMPTS=1; HG_VPN_EGRESS_PROBE_ATTEMPTS=1
 HG_REDMI_DNS_STATE=OK
 HG_NETWORK_WAN_INTERFACE=wan; HG_NETWORK_WAN_DEVICE=eth1; HG_NETWORK_WAN_IPV4=192.0.2.2
''' + extra + r'''
}
''' + ('hg_health_print\n' if human else 'hg_health_print_json\n')
            r = subprocess.run(['sh','-c',code],env=env,text=True,capture_output=True,timeout=5)
            self.assertIn(r.returncode,(0,1),r.stderr)
            if human:
                return r
            result = json.loads(r.stdout)
            self.assertEqual(r.returncode, 1 if result['overall_state'] not in ('OK','MAINTENANCE') else 0)
            return result

    def assert_invalid(self, h, reason):
        self.assertFalse(h['observation']['valid'])
        self.assertEqual(h['observation']['reason'], reason)
        self.assertEqual(h['overall_state'], 'UNKNOWN')
        self.assertEqual(h['attention_count'], 7)
        self.assertEqual(h['counts']['UNKNOWN'], 7)
        self.assertEqual(h['counts']['OK'], 0)
        for c in h['components'].values():
            self.assertEqual(c['state'], 'UNKNOWN')
            self.assertEqual(c['reason'], 'observation_invalid')
            self.assertFalse(c['sample']['valid'])
        for e in h['external_evidence'].values():
            self.assertEqual(e['state'], 'UNKNOWN')
            self.assertEqual(e['freshness'], 'unknown')

    def test_changed_config_is_unknown_not_healthy_or_down(self):
        for state in ('OK', 'DOWN'):
            with self.subTest(state=state):
                h = self.collect('HG_DNS_STATE=' + state +
                                 '; printf changed > "$HG_MONITOR_CONFIG_DIR/passwall2"')
                self.assert_invalid(h, 'config_drift')
        r = self.collect('printf changed > "$HG_MONITOR_CONFIG_DIR/passwall2"', human=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn('Overall: UNKNOWN', r.stdout)
        self.assertIn('Observation: false (config_drift)', r.stdout)

    def test_dns_or_firewall_config_change_during_sample_invalidates_votes(self):
        # A writer can replace a config between the two observations. Never
        # attribute its pre-change and post-change results to the same context.
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            for name in ('dhcp', 'firewall'):
                (cfg / name).write_text('before\n')
            environment = {'HG_MONITOR_CONFIG_DIR': tmp}
            control = self.collect(env_extra=environment)
            self.assertTrue(control['observation']['valid'])
            self.assertEqual(control['overall_state'], 'OK')
            for name in ('dhcp', 'firewall'):
                with self.subTest(name=name):
                    report = self.collect(
                        f'printf after > "$HG_MONITOR_CONFIG_DIR/{name}"', environment)
                    self.assert_invalid(report, 'config_drift')

    def test_dns_or_firewall_appearance_and_disappearance_invalidate(self):
        for name in ('dhcp', 'firewall'):
            for operation in ('appear', 'disappear'):
                with self.subTest(name=name, operation=operation), tempfile.TemporaryDirectory() as tmp:
                    cfg = Path(tmp)
                    if operation == 'disappear':
                        (cfg / name).write_text('before\n')
                        action = f'rm "$HG_MONITOR_CONFIG_DIR/{name}"'
                    else:
                        action = f'printf after > "$HG_MONITOR_CONFIG_DIR/{name}"'
                    report = self.collect(action, {'HG_MONITOR_CONFIG_DIR': tmp})
                    self.assert_invalid(report, 'config_drift')

    def test_failed_config_hash_invalidates_observation(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'dhcp').write_text('before\n')
            action = 'sha256sum() { return 1; }'
            report = self.collect(action, {'HG_MONITOR_CONFIG_DIR': tmp})
            self.assert_invalid(report, 'fingerprint_unavailable')

    def test_invalid_fingerprint_and_timing(self):
        self.assert_invalid(self.collect("HG_OBS_CONFIG_BEFORE=''"), 'fingerprint_unavailable')
        self.assert_invalid(self.collect('HG_OBS_START=bad'), 'uptime_invalid')
        self.assert_invalid(self.collect('HG_OBS_START=$((HG_OBS_START + 3600))'), 'uptime_regressed')
        # Force the window deterministically without waiting or assuming host uptime.
        self.assert_invalid(self.collect('HG_OBS_START=0; awk() { if [ "$2" = /proc/uptime ]; then printf "36\\n"; else command awk "$@"; fi; }'), 'observation_timeout')

    def test_invalid_identity_is_unknown(self):
        self.assert_invalid(self.collect(env_extra={'HG_MONITOR_INCARNATION':'bad'}), 'identity_invalid')
        self.assert_invalid(self.collect(env_extra={'HG_MONITOR_SEQUENCE':'0'}), 'identity_invalid')

    def test_live_observations_have_fresh_unique_identity(self):
        h=self.collect()
        o=h['observation']
        self.assertEqual(o['schema_version'],1)
        self.assertTrue(o['valid'])
        self.assertEqual(o['reason'],'ok')
        self.assertEqual(h['overall_state'],'OK')
        self.assertEqual(o['sequence'],7)
        self.assertEqual(o['incarnation'],'11111111-1111-1111-1111-111111111111')
        self.assertGreaterEqual(o['finished_uptime'],o['started_uptime'])
        self.assertEqual(len(o['context']),64)
        for c in h['components'].values():
            s=c['sample']; self.assertTrue(s['valid']); self.assertEqual(s['boot_id'],o['boot_id'])
            self.assertEqual(s['context'],o['context'])
            self.assertGreater(s['expires_uptime'],s['checked_uptime'])

    def test_cached_evidence_preserves_identity_across_worker_sequence(self):
        # Both workers see the same cached observation even across a minute boundary.
        cached_at = int(time.time()) - 1
        setup = f'HG_VPN_EGRESS_SOURCE=cache; HG_VPN_EGRESS_CHECKED_AT={cached_at}; HG_VPN_EGRESS_PROBE_ATTEMPTS=0'
        a=self.collect(setup); b=self.collect(setup,{'HG_MONITOR_SEQUENCE':'8'})
        first = a['components']['main']['sample']
        second = b['components']['main']['sample']
        self.assertTrue(first['valid'])
        self.assertTrue(second['valid'])
        self.assertEqual(first['id'], second['id'])

    def test_old_cache_does_not_provide_valid_vote(self):
        h=self.collect('HG_VPN_EGRESS_SOURCE=cache; HG_VPN_EGRESS_CHECKED_AT=1; HG_VPN_EGRESS_PROBE_ATTEMPTS=0')
        self.assertFalse(h['components']['main']['sample']['valid'])

    def test_active_monitor_forces_fresh_external_checks(self):
        h=self.collect('HG_DNS_STATE=DOWN; [ "$HG_EGRESS_CACHE_TTL:$HG_MAIN_EGRESS_CACHE_TTL:$HG_TORRENT_EGRESS_CACHE_TTL" = 0:0:0 ] || HG_DNS_STATE=OK')
        self.assertEqual(h['components']['dns']['state'],'DOWN')

    def test_clock_not_trusted_from_plausible_date_alone(self):
        self.assertFalse(self.collect()['observation']['wall_time_trusted'])

    def test_changed_wan_path_separates_observation_context(self):
        a=self.collect('HG_NETWORK_PATH_CONTEXT=first')
        b=self.collect('HG_NETWORK_PATH_CONTEXT=second')
        self.assertNotEqual(a['observation']['context'],b['observation']['context'])

    def test_no_external_attempt_does_not_confirm_egress_failure(self):
        h=self.collect('HG_VPN_MAIN_STATE=DEGRADED; HG_VPN_EGRESS_STATE=UNKNOWN; HG_VPN_EGRESS_PROBE_ATTEMPTS=0')
        self.assertEqual(h['components']['main']['state'],'UNKNOWN')

    def test_wan_external_failure_is_separate_from_link_up(self):
        h=self.collect('HG_NETWORK_DIRECT_STATE=UNKNOWN; HG_NETWORK_DIRECT_PROBE_ATTEMPTS=1')
        self.assertEqual(h['components']['wan']['state'],'DEGRADED')
        self.assertEqual(h['components']['wan']['reason'],'wan_egress_unconfirmed')

    def test_missing_direct_probe_is_unknown(self):
        h=self.collect('HG_NETWORK_DIRECT_STATE=UNKNOWN; HG_NETWORK_DIRECT_PROBE_ATTEMPTS=0')
        self.assertEqual(h['components']['wan']['state'],'UNKNOWN')

if __name__=='__main__': unittest.main()
