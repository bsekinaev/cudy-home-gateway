"""Real BusyBox DNS adapter against an isolated loopback UDP resolver."""
import os
from pathlib import Path
import shlex
import socket
import struct
import subprocess
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
DNS = Path(os.environ.get('HG_DNS_TEST_ADAPTER', ROOT / 'src/usr/lib/home-gateway/dns.sh'))
BUSYBOX = os.environ.get('HG_TEST_BUSYBOX', 'busybox')


class Resolver:
    def __init__(self, mode):
        self.mode = mode
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(('127.0.0.1', 0))
        self.sock.settimeout(.1)
        self.port = self.sock.getsockname()[1]
        self.stop = threading.Event()
        self.queries = []
        self.thread = threading.Thread(target=self.serve, daemon=True)
        self.thread.start()

    def serve(self):
        while not self.stop.is_set():
            try:
                data, peer = self.sock.recvfrom(4096)
            except socket.timeout:
                continue
            self.queries.append(data)
            if self.mode == 'silence':
                continue
            end = 12
            while data[end]:
                end += data[end] + 1
            question = data[12:end+5]
            def name(value):
                return b''.join(bytes([len(part)]) + part.encode()
                                for part in value.split('.')) + b'\0'

            def rr(owner, kind, value):
                return owner + struct.pack('!HHIH', kind, 1, 30, len(value)) + value

            query = b'\xc0\x0c'
            alias, other = name('alias.invalid'), name('other.invalid')
            ip, ip2 = socket.inet_aton('192.0.2.7'), socket.inet_aton('192.0.2.8')
            fixtures = {
                'ok': [rr(query, 1, ip)],
                'authoritative': [rr(query, 1, ip)],
                'multi': [rr(query, 1, ip), rr(query, 1, ip2)],
                'cname': [rr(query, 5, alias), rr(alias, 1, ip)],
                'cname_multi': [rr(query, 5, alias), rr(alias, 1, ip), rr(alias, 1, ip2)],
                'chain': [rr(query, 5, alias), rr(alias, 5, other), rr(other, 1, ip)],
                'mixed': [rr(query, 1, ip), rr(other, 1, ip2)],
                'wrong': [rr(other, 1, ip)],
                'cname_unrelated': [rr(query, 5, alias), rr(other, 1, ip)],
                'cname_only': [rr(query, 5, alias)],
                'cname_cycle': [rr(query, 5, alias), rr(alias, 5, query), rr(query, 1, ip)],
                'cname_late': [rr(alias, 1, ip), rr(query, 5, alias)],
                'cname_branch': [rr(query, 5, alias), rr(query, 5, other), rr(other, 1, ip)],
            }
            answers = fixtures.get(self.mode, [])
            flags = {'authoritative': 0x8580, 'nxdomain': 0x8183,
                     'servfail': 0x8182, 'refused': 0x8185}.get(self.mode, 0x8180)
            response = data[:2] + struct.pack('!HHHHH', flags, 1, len(answers), 0, 0)
            self.sock.sendto(response + question + b''.join(answers), peer)

    def close(self):
        self.stop.set()
        self.thread.join(1)
        self.sock.close()


class DNSProbeTests(unittest.TestCase):
    def resolver(self, mode):
        server = Resolver(mode)
        self.addCleanup(server.close)
        return server

    def probe(self, port, domain='probe.invalid', prefix='', detail=False):
        command = (f'. {shlex.quote(str(DNS))}\n' + prefix
                   + f'\nhg_dns_probe {shlex.quote(domain)} {shlex.quote(str(port))}\n'
                   + 'printf "%s|%s\\n" "$HG_DNS_PROBE_STATE" "$HG_DNS_PROBE_REASON"')
        if detail:
            command += '\nprintf "%s\\n" "$HG_DNS_PROBE_DETAIL"'
        result = subprocess.run([BUSYBOX, 'ash', '-c', command],
                                text=True, capture_output=True, timeout=7)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('not found', result.stderr)
        return result.stdout.strip()

    def test_success_uses_nonstandard_port(self):
        server = self.resolver('ok')
        self.assertEqual(self.probe(server.port), 'OK|answer')
        self.assertTrue(server.queries)
        self.assertEqual(server.queries[0][-4:], b'\x00\x01\x00\x01')

    def test_nxdomain_is_down(self):
        self.assertEqual(self.probe(self.resolver('nxdomain').port), 'DOWN|query_failed')

    def test_typed_negative_is_exact_actual_resolver_receipt(self):
        for mode, expected in [('nxdomain', 'NXDOMAIN'), ('servfail', 'SERVFAIL'),
                               ('refused', 'UNKNOWN'), ('empty', 'UNKNOWN')]:
            server = self.resolver(mode)
            self.assertEqual(self.probe(server.port, detail=True), f'DOWN|query_failed\n{expected}')
        server = self.resolver('nxdomain')
        self.assertEqual(self.probe(server.port, 'PrObE.invalid.', detail=True),
                         'DOWN|query_failed\nNXDOMAIN')

    def test_negative_tokens_are_not_guesses_from_other_names_or_rc(self):
        for text, rc in [("** server can't find other.invalid: NXDOMAIN", 1),
                         ("** server can't find probe.invalid: NXDOMAIN", 124),
                         ("notice: NXDOMAIN for probe.invalid", 1),
                         ("** server can't find probe.invalid: SERVFAIL\n"
                          "** server can't find probe.invalid: NXDOMAIN", 1),
                         ("** server can't find probe.invalid: NXDOMAIN\nName: probe.invalid", 1)]:
            # Standalone timeout mock only emits output; sends no packet.
            header = 'Server:\t\t127.0.0.1:53\nAddress:\t127.0.0.1:53\n\n'
            prefix = ('timeout() { case "$1" in --help) printf -- "-k\\n" ;; '
                      '* ) printf "%s\\n" ' + shlex.quote(header+text) + '; return ' + str(rc) + ' ;; esac; }')
            self.assertEqual(self.probe(53, prefix=prefix, detail=True),
                             'DOWN|query_failed\nUNKNOWN')

    def test_answer_detail_does_not_promote_unrelated_name(self):
        message = ('Server:\t\t127.0.0.1:53\nAddress:\t127.0.0.1:53\n\n'
                   'Name: other.invalid\nAddress: 192.0.2.7')
        prefix = ('timeout() { case "$1" in --help) printf -- "-k\\n" ;; '
                  '* ) printf "%s\\n" '+shlex.quote(message)+' ;; esac; }')
        # Incoherent positive output must not promote the established state.
        self.assertEqual(self.probe(53, prefix=prefix, detail=True), 'UNKNOWN|query_failed\nUNKNOWN')
        for message in (
            'Server: 127.0.0.1:99\nAddress: 127.0.0.1:99\nName: probe.invalid\nAddress: 192.0.2.7',
            'Name: probe.invalid\nAddress: 192.0.2.7',
            'Server: 127.0.0.1:53\nAddress: 127.0.0.1:53\nName: probe.invalid\nAddress: 192.0.2.7\n'
            "** server can't find probe.invalid: SERVFAIL",
        ):
            prefix = ('timeout() { case "$1" in --help) printf -- "-k\\n" ;; '
                      '* ) printf "%s\\n" '+shlex.quote(message)+' ;; esac; }')
            self.assertEqual(self.probe(53, prefix=prefix, detail=True), 'UNKNOWN|query_failed\nUNKNOWN')

    def test_real_wire_valid_answer_chain_and_multiple_records(self):
        for mode, query in [('ok', 'PrObE.invalid.'), ('ok', 'PrObE.invalid'),
                            ('authoritative', 'probe.invalid'), ('multi', 'probe.invalid'),
                            ('cname', 'probe.invalid'), ('cname_multi', 'PrObE.invalid.'),
                            ('chain', 'probe.invalid')]:
            with self.subTest(mode=mode, query=query):
                server = self.resolver(mode)
                self.assertEqual(self.probe(server.port, query, detail=True), 'OK|answer\nANSWER')
                self.assertTrue(server.queries)

    def test_real_wire_wrong_mixed_and_ambiguous_alias_states(self):
        for mode in ('mixed', 'wrong', 'cname_unrelated', 'cname_only',
                     'cname_cycle', 'cname_late', 'cname_branch'):
            with self.subTest(mode=mode):
                server = self.resolver(mode)
                self.assertEqual(self.probe(server.port, detail=True), 'UNKNOWN|query_failed\nUNKNOWN')
                self.assertTrue(server.queries)

    def test_positive_stream_partial_duplicate_headers_malformed_and_ordering(self):
        header = 'Server: 127.0.0.1:53\nAddress: 127.0.0.1:53\n'
        for body in ('Name: probe.invalid\nAddress: 192.0.2.7\nName: other.invalid\nAddress: 192.0.2.8',
                     'Address: 192.0.2.7\nName: probe.invalid',
                     'Name: probe.invalid\nAddress: 192.0.2.7\nName: probe.invalid',
                     'Name: probe.invalid\nAddress: 192.0.2.999',
                     'Name: probe.invalid\nAddress: 192.0.2.7 unexpected',
                     'Server: 127.0.0.1:53\nName: probe.invalid\nAddress: 192.0.2.7',
                     'Name: probe.invalid\nAddress: 192.0.2.7\nother response'):
            prefix = ('timeout() { case "$1" in --help) printf -- "-k\\n" ;; '
                      '* ) printf "%s\\n" '+shlex.quote(header+body)+' ;; esac; }')
            self.assertEqual(self.probe(53, prefix=prefix, detail=True),
                             'UNKNOWN|query_failed\nUNKNOWN', body)

    def test_positive_alias_and_record_finite_bounds(self):
        header = 'Server: 127.0.0.1:53\nAddress: 127.0.0.1:53\n'
        for aliases, records in ((16, 32), (17, 1), (0, 33)):
            terminal = 'probe.invalid'
            body = []
            for i in range(aliases):
                target = f'alias{i}.invalid'
                body.append(f'{terminal} canonical name = {target}')
                terminal = target
            for _ in range(records):
                body.extend([f'Name: {terminal}', 'Address: 192.0.2.7'])
            message = header+'\n'.join(body)
            prefix = ('timeout() { case "$1" in --help) printf -- "-k\\n" ;; '
                      '* ) printf "%s\\n" '+shlex.quote(message)+' ;; esac; }')
            expected = 'OK|answer\nANSWER' if aliases <= 16 and records <= 32 else 'UNKNOWN|query_failed\nUNKNOWN'
            self.assertEqual(self.probe(53, prefix=prefix, detail=True), expected)

    def test_detail_reset_missing_tool_and_silence(self):
        self.assertEqual(self.probe(0, prefix='HG_DNS_PROBE_DETAIL=SERVFAIL', detail=True),
                         'UNKNOWN|invalid_endpoint\nNOT_RUN')
        self.assertEqual(self.probe(self.resolver('ok').port, detail=True), 'OK|answer\nANSWER')
        self.assertEqual(self.probe(self.resolver('silence').port, detail=True),
                         'DOWN|query_failed\nUNKNOWN')

    def test_empty_noerror_is_not_success(self):
        self.assertTrue(self.probe(self.resolver('empty').port).startswith('DOWN|'))

    def test_silence_has_overall_deadline(self):
        server = self.resolver('silence')
        started = time.monotonic()
        self.assertTrue(self.probe(server.port).startswith('DOWN|'))
        self.assertLess(time.monotonic() - started, 5.5)

    def test_invalid_port_is_unknown_without_query(self):
        for port in ('0', '65536', '-1', '53;true', 'abc', '00053'):
            with self.subTest(port=port):
                self.assertEqual(self.probe(port), 'UNKNOWN|invalid_endpoint')

    def test_invalid_domain_is_unknown_without_query(self):
        server = self.resolver('ok')
        for domain in ('-debug', 'name;true', '', 'bad name', 'a..b',
                       'a' * 64 + '.invalid', '.invalid', 'bad-.invalid'):
            self.assertEqual(self.probe(server.port, domain), 'UNKNOWN|invalid_domain')
        self.assertEqual(server.queries, [])

    def test_missing_tool_is_unknown(self):
        self.assertEqual(self.probe(53, prefix='PATH=/nonexistent'), 'UNKNOWN|tool_unavailable')

    def test_partial_busybox_uses_standalone_timeout_and_awk(self):
        server = self.resolver('ok')
        prefix = '''busybox() {
case "$1" in --list) printf 'nslookup\\n';; awk|timeout) return 127;; *) command busybox "$@";; esac
}'''
        self.assertEqual(self.probe(server.port, prefix=prefix), 'OK|answer')

    def test_broken_standalone_parser_is_unknown(self):
        server = self.resolver('ok')
        self.assertEqual(self.probe(server.port, prefix='awk() { return 127; }'),
                         'UNKNOWN|tool_unavailable')
        self.assertEqual(server.queries, [])

    def test_unsupported_standalone_timeout_is_unknown(self):
        server = self.resolver('ok')
        self.assertEqual(self.probe(server.port, prefix='timeout() { return 127; }'),
                         'UNKNOWN|tool_unavailable')
        self.assertEqual(server.queries, [])

    def test_small_nslookup_is_unknown_without_network_query(self):
        server = self.resolver('ok')
        prefix = '''busybox() {
if [ "$1" = nslookup ]; then printf 'Usage: nslookup HOST [SERVER]\\n' >&2; return 1; fi
command busybox "$@"
}'''
        self.assertEqual(self.probe(server.port, prefix=prefix), 'UNKNOWN|tool_unavailable')
        self.assertEqual(server.queries, [])

    def test_collection_uses_configured_port(self):
        server = self.resolver('ok')
        command = f'''
. {shlex.quote(str(DNS))}
ps() {{ printf '/usr/sbin/dnsmasq\\n'; }}
uci() {{ case "$*" in *dnsmasq*port*) printf '%s' {server.port} ;; esac; }}
hg_dns_collect
printf '%s|%s|%s|%s\\n' "$HG_DNS_STATE" "$HG_DNS_RESOLUTION_STATE" "$HG_DNS_PORT" "$HG_DNS_RESOLUTION_DETAIL"
'''
        result = subprocess.run([BUSYBOX, 'ash', '-c', command], text=True,
                                capture_output=True, timeout=8)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), f'OK|OK|{server.port}|ANSWER')
        self.assertTrue(server.queries)


if __name__ == '__main__':
    unittest.main()
