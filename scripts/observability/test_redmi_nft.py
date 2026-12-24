"""REDMI collector contract: distinguish unavailable evidence from observed zero."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


MODULES = Path(__file__).resolve().parents[2] / 'src/usr/lib/home-gateway'

# Real collector and awk. Only synthetic configuration and nft listings are visible.
COLLECT = r'''
. "$1/common.sh"
. "$1/redmi.sh"
. "$1/status.sh"
uci() {
    case "$3" in
        passwall2.acl_test) echo acl_rule ;;
        passwall2.acl_test.enabled) echo 1 ;;
        passwall2.acl_test.remarks) echo TEST_REMARK ;;
        passwall2.acl_test.sources) echo '192.0.2.7 aa:bb:cc:dd:ee:ff' ;;
        passwall2.acl_test.node) echo fixture_node ;;
        passwall2.fixture_node.remarks) echo fixture ;;
        *) return 1 ;;
    esac
}
nft() {
    printf '%s\n' "$*" >>"$TRACE"
    case "$*" in
        '-a list table inet passwall2')
            mode=$POLICY
            rule='ip saddr 192.0.2.7 comment "TEST_REMARK"' ;;
        '-a list chain inet fw4 forward_lan')
            mode=$KILL
            rule='ip saddr 192.0.2.7 jump reject_to_wan comment "Redmi VPN Kill-Switch"' ;;
        *) return 64 ;;
    esac
    case "$mode" in
        empty) return 0 ;;
        unrelated) echo 'counter comment "other role"'; return 0 ;;
        matched) printf '%s\n' "$rule" "$rule"; return 0 ;;
        canonical)
            printf '%s\n' '  ip saddr 192.0.2.7 counter packets 12 bytes 34 jump reject_to_wan comment "!fw4: Redmi VPN Kill-Switch TEST_REMARK" # handle 42'
            return 0 ;;
        unlabelled)
            printf '%s\n' 'ip saddr 192.0.2.7 jump reject_to_wan comment "other role"'
            return 0 ;;
        passwall_comment)
            printf '%s\n' 'ip saddr 192.0.2.7 counter packets 12 bytes 34 jump PSW2_MANGLE comment "TEST_REMARK:TCP" # handle 42'
            return 0 ;;
        fw4_comment)
            printf '%s\n' 'ip saddr 192.0.2.7 log prefix "other \"log\"" counter packets 12 bytes 34 jump reject_to_wan comment "!fw4: Redmi VPN Kill-Switch" # handle 42'
            return 0 ;;
        label_in_log)
            printf '%s\n' 'ip saddr 192.0.2.7 log prefix "Redmi VPN Kill-Switch TEST_REMARK" jump reject_to_wan comment "unrelated" # handle 42'
            return 0 ;;
        label_in_fake_comment)
            printf '%s\n' 'ip saddr 192.0.2.7 log prefix "comment \"Redmi VPN Kill-Switch TEST_REMARK\"" jump reject_to_wan # handle 42'
            return 0 ;;
        label_in_interface)
            printf '%s\n' 'ip saddr 192.0.2.7 iifname "TEST_REMARK Redmi VPN Kill-Switch" jump reject_to_wan comment "unrelated" # handle 42'
            return 0 ;;
        label_in_chain_name)
            printf '%s\n' 'ip saddr 192.0.2.7 jump TEST_REMARK comment "unrelated" # handle 42'
            return 0 ;;
        commented_out_label)
            printf '%s\n' 'ip saddr 192.0.2.7 jump reject_to_wan # comment "TEST_REMARK Redmi VPN Kill-Switch"'
            return 0 ;;
        mac_exact) printf '%s\n' 'ether saddr AA:BB:CC:DD:EE:FF comment "TEST_REMARK"'; return 0 ;;
        mac_prefix) printf '%s\n' 'ip6 saddr aa:bb:cc:dd:ee:ff:11:22 comment "TEST_REMARK"'; return 0 ;;
        ip_prefix)
            printf '%s\n' 'ip saddr 192.0.2.70 jump reject_to_wan comment "TEST_REMARK Redmi VPN Kill-Switch"'
            return 0 ;;
        ip_range)
            printf '%s\n' 'ip saddr 192.0.2.7-192.0.2.70 jump reject_to_wan comment "TEST_REMARK Redmi VPN Kill-Switch"'
            return 0 ;;
        ip_range_spaced)
            printf '%s\n' 'ip saddr 192.0.2.7 - 192.0.2.70 jump reject_to_wan comment "TEST_REMARK Redmi VPN Kill-Switch"'
            return 0 ;;
        ip_set)
            printf '%s\n' 'ip saddr { 192.0.2.7, 192.0.2.70 } jump reject_to_wan comment "TEST_REMARK Redmi VPN Kill-Switch"'
            return 0 ;;
        ip_cidr)
            printf '%s\n' 'ip saddr 192.0.2.7/24 jump reject_to_wan comment "TEST_REMARK Redmi VPN Kill-Switch"'
            return 0 ;;
        ip_comment_only)
            printf '%s\n' 'counter comment "TEST_REMARK Redmi VPN Kill-Switch ip saddr 192.0.2.7 jump reject_to_wan"'
            return 0 ;;
        ip_log_prefix_only)
            printf '%s\n' 'log prefix "ip saddr 192.0.2.7 jump reject_to_wan" comment "TEST_REMARK Redmi VPN Kill-Switch"'
            return 0 ;;
        ip_escaped_log_prefix_only)
            printf '%s\n' 'log prefix "before \"quote\" ip saddr 192.0.2.7 jump reject_to_wan " comment "TEST_REMARK Redmi VPN Kill-Switch"'
            return 0 ;;
        ip_wrong_direction)
            printf '%s\n' 'ip daddr 192.0.2.7 jump reject_to_wan comment "TEST_REMARK Redmi VPN Kill-Switch"'
            return 0 ;;
        ip_negated)
            printf '%s\n' 'ip saddr != 192.0.2.7 jump reject_to_wan comment "TEST_REMARK Redmi VPN Kill-Switch"'
            return 0 ;;
        ip_wrong_target)
            printf '%s\n' 'ip saddr 192.0.2.7 jump reject_to_wan_other comment "TEST_REMARK Redmi VPN Kill-Switch"'
            return 0 ;;
        failed) echo 'fixture read failure' >&2; return 1 ;;
        partial) printf '%s' "$rule"; return 7 ;;
        *) return 64 ;;
    esac
}
hg_redmi_process_running() { return 0; }
hg_redmi_dns_collect() { HG_REDMI_DNS_STATE=OK; }
HG_REDMI_ACL_PROFILE=acl_test
hg_status_collect() { hg_redmi_collect; }
hg_status_print_json
'''


UNKNOWN = {'state': 'UNKNOWN', 'rules': None}
ZERO = {'state': 'DOWN', 'rules': 0}
MATCHED = {'state': 'OK', 'rules': 2}


class RedmiNftEvidenceTests(unittest.TestCase):
    def collect(self, policy, kill):
        with tempfile.TemporaryDirectory() as tmp:
            busybox = os.environ.get('HG_TEST_BUSYBOX')
            if busybox:
                busybox = shutil.which(busybox) or busybox
            shell = [busybox, 'ash'] if busybox else ['/bin/sh']
            for cmd in ('awk', 'tr'):
                (Path(tmp) / cmd).symlink_to(busybox or shutil.which(cmd))
            trace = Path(tmp) / 'trace'
            result = subprocess.run(
                [*shell, '-c', COLLECT, 'test', str(MODULES)], text=True,
                env={'PATH': tmp, 'LC_ALL': 'C', 'TRACE': str(trace), 'POLICY': policy, 'KILL': kill},
                capture_output=True, timeout=5,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, '')
            self.assertEqual(trace.read_text().splitlines(), [
                '-a list table inet passwall2', '-a list chain inet fw4 forward_lan',
            ])
            redmi = json.loads(result.stdout)['redmi']
            self.assertEqual(redmi['egress'], {'ipv4': None, 'state': 'UNKNOWN', 'source': 'unverified'})
            return redmi['routing_policy'], redmi['kill_switch'], redmi['state']

    def test_failed_reads_are_unknown_without_counts(self):
        self.assertEqual(self.collect('failed', 'failed'), (UNKNOWN, UNKNOWN, 'DEGRADED'))

    def test_matching_partial_output_from_failed_reads_is_not_evidence(self):
        self.assertEqual(self.collect('partial', 'partial'), (UNKNOWN, UNKNOWN, 'DEGRADED'))

    def test_policy_failure_does_not_hide_observed_kill_switch(self):
        self.assertEqual(self.collect('failed', 'matched'), (UNKNOWN, MATCHED, 'DEGRADED'))

    def test_kill_switch_failure_does_not_hide_observed_policy(self):
        self.assertEqual(self.collect('matched', 'failed'), (MATCHED, UNKNOWN, 'DEGRADED'))

    def test_successful_empty_or_unrelated_rules_are_observed_zero(self):
        for mode in ('empty', 'unrelated'):
            with self.subTest(mode=mode):
                self.assertEqual(self.collect(mode, mode), (ZERO, ZERO, 'DOWN'))

    def test_successful_matches_do_not_prove_client_egress(self):
        self.assertEqual(self.collect('matched', 'matched'), (MATCHED, MATCHED, 'OK'))

    def test_canonical_counter_and_handle_line_preserves_label_match(self):
        one = {'state': 'OK', 'rules': 1}
        self.assertEqual(self.collect('canonical', 'canonical'), (one, one, 'OK'))

    def test_exact_address_without_role_label_does_not_count(self):
        self.assertEqual(self.collect('unlabelled', 'unlabelled'), (ZERO, ZERO, 'DOWN'))

    def test_canonical_passwall_and_fw4_comments(self):
        one = {'state': 'OK', 'rules': 1}
        self.assertEqual(self.collect('passwall_comment', 'fw4_comment'), (one, one, 'OK'))

    def test_marker_in_other_quoted_fields_is_not_role_comment(self):
        for mode in ('label_in_log', 'label_in_fake_comment', 'label_in_interface', 'commented_out_label'):
            with self.subTest(mode=mode):
                self.assertEqual(self.collect(mode, mode), (ZERO, ZERO, 'DOWN'))

    def test_marker_in_chain_name_is_not_role_comment(self):
        self.assertEqual(self.collect('label_in_chain_name', 'matched'), (ZERO, MATCHED, 'DOWN'))

    def test_another_ipv4_is_not_a_match(self):
        self.assertEqual(self.collect('ip_prefix', 'ip_prefix'), (ZERO, ZERO, 'DOWN'))

    def test_mac_source_exact_case_insensitive(self):
        self.assertEqual(self.collect('mac_exact', 'matched'),
                         ({'state': 'OK', 'rules': 1}, MATCHED, 'OK'))

    def test_longer_address_is_not_a_mac_match(self):
        self.assertEqual(self.collect('mac_prefix', 'matched'), (ZERO, MATCHED, 'DOWN'))

    def test_nonliteral_ipv4_selectors_are_not_direct_match_evidence(self):
        for mode in ('ip_range', 'ip_range_spaced', 'ip_set', 'ip_cidr', 'ip_negated'):
            with self.subTest(mode=mode):
                self.assertEqual(self.collect(mode, mode), (ZERO, ZERO, 'DOWN'))

    def test_source_and_jump_in_strings_are_not_rule_evidence(self):
        for mode in ('ip_comment_only', 'ip_log_prefix_only', 'ip_escaped_log_prefix_only'):
            with self.subTest(mode=mode):
                self.assertEqual(self.collect(mode, mode), (ZERO, ZERO, 'DOWN'))

    def test_destination_address_is_not_a_source_rule(self):
        self.assertEqual(self.collect('ip_wrong_direction', 'ip_wrong_direction'), (ZERO, ZERO, 'DOWN'))

    def test_killswitch_jump_target_is_exact(self):
        self.assertEqual(self.collect('matched', 'ip_wrong_target'), (MATCHED, ZERO, 'DEGRADED'))


if __name__ == '__main__':
    unittest.main()
