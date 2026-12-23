"""Run actual gateway inspection and poller with an isolated Telegram boundary."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
GATEWAY = ROOT / 'src/usr/bin/gateway'
POLLER = ROOT / 'src/usr/lib/home-gateway/telegram-poller.uc'


class VtestInspectionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.busybox = os.environ.get('HG_TEST_BUSYBOX', 'busybox')
        for name in ('runtime', 'secrets'):
            (self.base / name).mkdir()
        self.provider = self.base / 'vtest'
        self.provider.write_text('#!/bin/sh\ntouch "$HG_VTEST_SENTINEL"\necho PRIVATE_PROVIDER_CONTENT\n')
        self.provider.chmod(0o755)
        self.cron = self.base / 'cron'
        self.cron.write_text('0 4 * * 0 /usr/bin/vtest --private PRIVATE_CRON_CONTENT\n')
        (self.base / 'secrets/telegram.user_id').write_text('111\n')
        (self.base / 'secrets/telegram.chat_id').write_text('222\n')
        self.env = dict(os.environ, HG_VTEST_RESULTS_DIR=str(self.base / 'results'), HG_LIBDIR=str(GATEWAY.parents[1] / 'lib/home-gateway'),
                        HG_VTEST_PATH=str(self.provider), HG_VTEST_CRONTAB=str(self.cron),
                        HG_VTEST_SENTINEL=str(self.base / 'executed'),
                        HG_TELEGRAM_RUNTIME_DIR=str(self.base / 'runtime'),
                        HG_TELEGRAM_SECRETS_DIR=str(self.base / 'secrets'),
                        HG_VTEST_TEST_BASE=str(self.base), HG_VTEST_REAL_GATEWAY=str(GATEWAY),
                        HG_VTEST_TEST_BUSYBOX=self.busybox)
        self.helper = self.base / 'helper.py'
        self.helper.write_text('''import json, os, pathlib, subprocess, sys
base = pathlib.Path(os.environ['HG_VTEST_TEST_BASE'])
args = sys.argv[1:]
with (base / 'calls').open('a') as out: out.write(json.dumps(args) + '\\n')
if args == ['recovery-history']:
    print(json.dumps({'schema_version': 1, 'reviews': [{'decision': 'REVIEW_CANDIDATES'}]}))
    sys.exit(0)
if args[0] == 'vtest':
    result = subprocess.run([os.environ['HG_VTEST_TEST_BUSYBOX'], 'ash', os.environ['HG_VTEST_REAL_GATEWAY'], *args], capture_output=True)
    sys.stdout.buffer.write(result.stdout)
    sys.exit(result.returncode)
if args[:2] == ['actions', 'cancel'] and (base / 'fail-cancel').exists(): sys.exit(73)
if args[:2] == ['telegram', 'edit-message'] and (base / 'unchanged').exists():
    print(json.dumps({'ok': False, 'error_code': 400, 'description': 'Bad Request: message is not modified: same content'})); sys.exit(22)
if args[:2] == ['telegram', 'edit-message'] and (base / 'fail-edit').exists():
    print(json.dumps({'ok': False, 'error_code': 400, 'description': 'Bad Request: message to edit not found'})); sys.exit(22)
if args[:2] == ['telegram', 'edit-message'] and (base / 'ambiguous-edit').exists():
    print(json.dumps({'ok': False, 'error_code': 400, 'description': 'Bad Request: message to edit not found'})); sys.exit(28)
if args[:2] == ['telegram', 'edit-message'] and (base / 'other-edit-error').exists():
    print(json.dumps({'ok': False, 'error_code': 400, 'description': 'Bad Request: invalid markup'})); sys.exit(22)
if args[:2] == ['telegram', 'get-updates']:
    print(json.dumps({'ok': True, 'result': json.loads((base / 'updates').read_text())}))
else:
    print(json.dumps({'ok': True, 'result': {'message_id': 900}}))
''')
        self.bridge = self.base / 'gateway'
        self.bridge.write_text('#!/bin/sh\nexec python3 ' + shlex.quote(str(self.helper)) + ' "$@"\n')

    def cli(self, *args):
        return subprocess.run([self.busybox, 'ash', str(GATEWAY), 'vtest', *args],
                              env=self.env, text=True, capture_output=True, timeout=5)

    def inspect(self):
        result = self.cli('--json')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('PRIVATE_', result.stdout)
        self.assertFalse((self.base / 'executed').exists())
        return json.loads(result.stdout)

    def poll(self, update):
        (self.base / 'updates').write_text(json.dumps([update]))
        result = subprocess.run(['ucode', str(POLLER), str(self.bridge), 'once'],
                                env=self.env, capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.base / 'executed').exists())
        return [json.loads(line) for line in (self.base / 'calls').read_text().splitlines()]

    def message(self, user=111, chat=222, at=None):
        return {'update_id': 1, 'message': {'from': {'id': user}, 'chat': {'id': chat},
                'date': int(time.time()) if at is None else at, 'text': '/vtest'}}

    def test_ranked_summary_requires_digest_of_the_parsed_snapshot(self):
        import hashlib

        path = self.base / 'rank.tsv'
        payload = (
            'node_id\tname\tscore\teligible\tmedian_mbps\tmedian_latency_ms\t'
            'success_rate_pct\tspread_pct\tfailures\tstalls\tprovider_good\t'
            'capability\tchatgpt_pass\topenai_pass\thttps_pass\tloc\tsource_stage\n'
            'node_A\tprivate name\t90\tYES\t10\t100\t100\t10\t0\t0\t2\tYES\t3\t3\t3\tCH\tdeep\n'
        ).encode()
        path.write_bytes(payload)
        digest = hashlib.sha256(payload).hexdigest()
        command = [self.busybox, 'ash', '-c',
                   '. "$1"; hg_vtest_result_json "$2" summary "$3" ranking',
                   'rank', str(ROOT / 'src/usr/lib/home-gateway/doctor.sh'),
                   str(path), digest]
        result = subprocess.run(command, capture_output=True, check=True, text=True)
        self.assertEqual(json.loads(result.stdout), [{'id': 'node_A', 'eligible': True}])
        path.write_bytes(payload.replace(b'90', b'91'))
        result = subprocess.run(command, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(result.stdout)

    def test_fingerprint_cron_and_explicit_unknown_results(self):
        data = self.inspect()
        self.assertEqual(data['provider']['sha256'], hashlib.sha256(self.provider.read_bytes()).hexdigest())
        self.assertTrue(data['provider']['installed'])
        self.assertTrue(data['provider']['executable'])
        self.assertTrue(data['cron_configured'])
        self.assertEqual(data['state'], 'UNKNOWN')
        self.assertEqual(data['integration'], 'BLOCKED')
        self.assertIsNone(data['latest'])
        self.assertIsNone(data['history'])

    def test_inspection_never_counts_unbounded_file_streams(self):
        tools = self.base / 'bin'
        tools.mkdir()
        wc = tools / 'wc'
        wc.write_text('#!/bin/sh\ntouch "$HG_VTEST_SENTINEL"\nexit 97\n')
        wc.chmod(0o755)
        self.env['PATH'] = str(tools) + ':' + self.env['PATH']
        data = self.inspect()
        self.assertTrue(data['cron_configured'])
        self.assertIsNotNone(data['provider']['sha256'])
        self.provider.write_bytes(b'')
        with self.provider.open('r+b') as out:
            out.truncate(100 * 1024 * 1024)  # Sparse; no large test payload allocation.
        self.assertEqual(self.inspect()['reason'], 'PROVIDER_TOO_LARGE')

    def test_partial_reader_failure_discards_digest_and_cron(self):
        tools = self.base / 'bin'
        tools.mkdir()
        head = tools / 'head'
        head.write_text('#!/bin/sh\nprintf "0 4 * * 0 /usr/bin/vtest\\n"\nexit 97\n')
        head.chmod(0o755)
        self.env['PATH'] = str(tools) + ':' + self.env['PATH']
        data = self.inspect()
        self.assertIsNone(data['provider']['sha256'])
        self.assertEqual(data['reason'], 'PROVIDER_UNREADABLE')
        self.assertFalse(data['cron_configured'])

    def test_hasher_failure_discards_plausible_partial_digest(self):
        tools = self.base / 'bin'
        tools.mkdir()
        hasher = tools / 'sha256sum'
        hasher.write_text('#!/bin/sh\nprintf "' + 'a' * 64 + '  -\\n"\nexit 97\n')
        hasher.chmod(0o755)
        self.env['PATH'] = str(tools) + ':' + self.env['PATH']
        data = self.inspect()
        self.assertIsNone(data['provider']['sha256'])
        self.assertEqual(data['reason'], 'PROVIDER_UNREADABLE')

    def test_provider_growth_after_stat_never_publishes_prefix_hash(self):
        tools = self.base / 'bin'
        tools.mkdir()
        head = tools / 'head'
        head.write_text("""#!/usr/bin/env python3
import os, pathlib, sys
if sys.argv[-1] == os.environ['HG_VTEST_PATH']:
    pathlib.Path(sys.argv[-1]).write_bytes(b'x' * 262145)
os.execvp(os.environ['HG_VTEST_TEST_BUSYBOX'], [os.environ['HG_VTEST_TEST_BUSYBOX'], 'head', *sys.argv[1:]])
""")
        head.chmod(0o755)
        self.env['PATH'] = str(tools) + ':' + self.env['PATH']
        data = self.inspect()
        self.assertIsNone(data['provider']['sha256'])
        self.assertEqual(data['reason'], 'PROVIDER_UNREADABLE')

    def test_missing_provider_not_reported_as_idle(self):
        self.provider.unlink()
        data = self.inspect()
        self.assertEqual(data['reason'], 'PROVIDER_MISSING')
        self.assertFalse(data['provider']['installed'])
        self.assertEqual(data['state'], 'UNKNOWN')

    def test_symlink_provider_not_followed(self):
        actual = self.base / 'actual'
        self.provider.rename(actual)
        self.provider.symlink_to(actual)
        data = self.inspect()
        self.assertEqual(data['reason'], 'PROVIDER_SYMLINK')
        self.assertIsNone(data['provider']['sha256'])

    def test_oversized_provider_bounded(self):
        self.provider.write_bytes(b'x' * 262145)
        data = self.inspect()
        self.assertEqual(data['reason'], 'PROVIDER_TOO_LARGE')
        self.assertIsNone(data['provider']['sha256'])

    def test_commented_cron_and_large_cron_not_exposed(self):
        for contents in ('# 0 4 * * 0 /usr/bin/vtest\n', 'x' * 65537):
            self.cron.write_text(contents)
            self.assertFalse(self.inspect()['cron_configured'])

    def test_runs_and_arbitrary_arguments_never_execute_provider(self):
        for profile in ('quick', 'full', 'capability'):
            self.assertEqual(self.cli('run', profile).returncode, 70)
        for args in (('run', 'arbitrary'), ('run', 'quick;touch /tmp/test'), ('exec',), ('--json', 'extra')):
            self.assertEqual(self.cli(*args).returncode, 2)
        self.assertFalse((self.base / 'executed').exists())

    def test_authorized_telegram_view_uses_actual_inspection(self):
        calls = self.poll(self.message())
        self.assertIn(['vtest', '--json'], calls)
        sent = next(c for c in calls if c[:2] == ['telegram', 'send-message'])
        self.assertIn('Нет читаемого отчёта', sent[3])
        self.assertIn('Автовосстановление MAIN в Home Gateway ещё не включено.', sent[3])
        self.assertIn('Последнее наблюдение MAIN — проверить резервы', sent[3])
        self.assertNotIn('PRIVATE_', sent[3])
        buttons = json.loads(sent[4])['inline_keyboard'][0]
        self.assertTrue(any(b['callback_data'] == 'nav:vtest' for b in buttons))

    def test_wrong_identity_or_stale_message_does_not_inspect(self):
        for update in (self.message(user=999), self.message(chat=999), self.message(at=1)):
            calls = self.poll(update)
            self.assertNotIn(['vtest', '--json'], calls)

    def test_vtest_callback_validates_nonce_and_message_identity(self):
        calls = self.poll(self.message())
        # Old deployed menus still require their original nonce/message/TTL.
        issued, nonce, message = (self.base / 'runtime/telegram.callback').read_text().strip().split(':')
        button = {'callback_data': f'vtest:{issued}:{nonce}'}
        callback = {'id': 'cb', 'from': {'id': 111}, 'message': {'chat': {'id': 222}, 'message_id': 900},
                    'data': button['callback_data']}
        count = calls.count(['vtest', '--json'])
        callback['data'] += 'bad'
        calls = self.poll({'update_id': 2, 'callback_query': callback})
        self.assertEqual(calls.count(['vtest', '--json']), count)
        callback['data'] = button['callback_data']
        calls = self.poll({'update_id': 3, 'callback_query': callback})
        self.assertEqual(calls.count(['vtest', '--json']), count + 1)
        edit = next(c for c in calls if c[:2] == ['telegram', 'edit-message'])
        self.assertIn('Нет читаемого отчёта', edit[4])

    def test_expired_callback_rejected(self):
        self.poll(self.message())
        issued = int(time.time()) - 200
        (self.base / 'runtime/telegram.callback').write_text(f'{issued}:nonce:900\n')
        callback = {'id': 'cb', 'from': {'id': 111}, 'message': {'chat': {'id': 222}, 'message_id': 900},
                    'data': f'vtest:{issued}:nonce'}
        calls = self.poll({'update_id': 2, 'callback_query': callback})
        self.assertEqual(calls.count(['vtest', '--json']), 1)


    def nav(self, view, message=900, user=111, chat=222):
        return self.poll({'update_id': 10, 'callback_query': {
            'id': 'nav-cb', 'from': {'id': user},
            'message': {'chat': {'id': chat}, 'message_id': message}, 'data': 'nav:' + view}})

    def test_navigation_reopens_old_message_without_expiring_privileged_tokens(self):
        self.poll(self.message())
        (self.base / 'runtime/telegram.callback').write_text('1:oldnonce:999\n')
        calls = self.nav('vtest', message=800)
        self.assertEqual(calls.count(['vtest', '--json']), 2)
        self.assertTrue(any(c[:4] == ['telegram', 'edit-message', '222', '800'] for c in calls))
        self.assertFalse(any(c[:2] in (['actions', 'prepare'], ['actions', 'confirm']) for c in calls))

    def test_refresh_vtest_stays_in_results_and_home_returns_status(self):
        calls = self.poll(self.message())
        sent = next(c for c in calls if c[:2] == ['telegram', 'send-message'])
        buttons = [b for row in json.loads(sent[4])['inline_keyboard'] for b in row]
        refresh = buttons[0]
        self.assertEqual(refresh['text'], '🔄 Обновить результаты')
        self.assertEqual(refresh['style'], 'primary')
        calls = self.nav(refresh['callback_data'].split(':')[1])
        edit = [c for c in calls if c[:2] == ['telegram', 'edit-message']][-1]
        self.assertIn('Результаты vtest', edit[4])
        self.assertIn('Обновление перечитывает сохранённый отчёт.', edit[4])
        self.assertNotIn(['status', '--json'], calls)
        calls = self.nav('status')
        self.assertIn(['status', '--json'], calls)
        self.assertIn('CUDY Home Gateway', [c for c in calls if c[:2] == ['telegram', 'edit-message']][-1][4])

    def test_start_and_status_always_open_home_even_after_results(self):
        self.poll(self.message())
        for command in ('/start', '/status'):
            update = self.message(); update['message']['text'] = command
            before = [json.loads(line) for line in (self.base / 'calls').read_text().splitlines()].count(['vtest', '--json'])
            calls = self.poll(update)
            sent = [c for c in calls if c[:2] == ['telegram', 'send-message']][-1]
            self.assertIn('CUDY Home Gateway', sent[3])
            self.assertEqual(calls.count(['vtest', '--json']), before)

    def test_all_pages_have_home_results_actions_help_and_small_callback_data(self):
        for page in ('status', 'vtest', 'actions', 'help'):
            calls = self.nav(page)
            edit = [c for c in calls if c[:2] == ['telegram', 'edit-message']][-1]
            buttons = [b for row in json.loads(edit[5])['inline_keyboard'] for b in row]
            self.assertEqual({b['callback_data'] for b in buttons}, {'nav:status', 'nav:vtest', 'nav:actions', 'nav:help', 'nav:day', 'nav:week'})
            self.assertTrue(all(len(b['callback_data'].encode()) <= 64 for b in buttons))

    def test_navigation_authorization_and_unknown_routes_cannot_execute_actions(self):
        for view, user, chat in [('vtest', 999, 222), ('status', 111, 999), ('prepare-tailscale', 111, 222), ('confirm', 111, 222), ('status:extra', 111, 222)]:
            calls = self.nav(view, user=user, chat=chat)
            self.assertFalse(any(c[0] in ('status', 'vtest', 'actions') for c in calls))
            self.assertFalse(any(c[:2] == ['telegram', 'edit-message'] for c in calls))

    def test_explicit_results_label_no_question_mark_wall_or_run_button(self):
        calls = self.nav('vtest')
        edit = [c for c in calls if c[:2] == ['telegram', 'edit-message']][-1]
        self.assertIn('Нет читаемого отчёта', edit[4])
        self.assertNotIn('?', edit[4])
        self.assertIn('Результаты vtest', edit[4])
        self.assertNotIn('prepare-', edit[5])

    def test_identical_refresh_does_not_spam_or_rotate_capability_state(self):
        self.nav('vtest')
        original = (self.base / 'runtime/telegram.callback').read_bytes()
        (self.base / 'unchanged').touch()
        calls = self.nav('vtest')
        self.assertFalse(any(c[:2] == ['telegram', 'send-message'] for c in calls))
        self.assertEqual((self.base / 'runtime/telegram.callback').read_bytes(), original)

    def test_cancel_failure_is_visible_without_blocking_read_only_navigation(self):
        (self.base / 'fail-cancel').touch()
        calls = self.nav('vtest')
        self.assertIn(['vtest', '--json'], calls)
        warning = next(c for c in calls if c[:2] == ['telegram', 'send-message'])
        self.assertIn('Отмена действия не подтверждена', warning[3])
        self.assertFalse(any(c[:2] in (['actions','prepare'], ['actions','confirm']) for c in calls))

    def test_ambiguous_edit_transport_failure_does_not_create_duplicate(self):
        self.nav('vtest')
        original = (self.base / 'runtime/telegram.callback').read_bytes()
        (self.base / 'ambiguous-edit').touch()
        calls = self.nav('vtest')
        self.assertFalse(any(c[:2] == ['telegram', 'send-message'] for c in calls))
        self.assertEqual((self.base / 'runtime/telegram.callback').read_bytes(), original)

    def test_other_api_errors_do_not_trigger_fresh_dashboard(self):
        (self.base / 'other-edit-error').touch()
        calls = self.nav('help')
        self.assertFalse(any(c[:2] == ['telegram', 'send-message'] for c in calls))
        self.assertFalse((self.base / 'runtime/telegram.callback').exists())

    def test_deleted_or_uneditable_dashboard_sends_fresh_view(self):
        (self.base / 'fail-edit').touch()
        calls = self.nav('help')
        sent = [c for c in calls if c[:2] == ['telegram', 'send-message']][-1]
        self.assertIn('Управление Gateway', sent[3])
        self.assertEqual((self.base / 'runtime/telegram.callback').read_text().strip().split(':')[-1], '900')
        ack = next(i for i,c in enumerate(calls) if c[:2] == ['telegram', 'answer-callback'])
        edit = next(i for i,c in enumerate(calls) if c[:2] == ['telegram', 'edit-message'])
        self.assertLess(ack, edit)

    RAW_HEADER = 'run_id\tstage\tnode_id\tname\tround\tprovider\tstatus\tcurl_rc\thttp_code\tlatency_ms\tttfb_ms\tspeed_mbps\ttotal_sec\tbytes\terror\n'
    RAW_OK = '20261010-220000\tquick\tprivate-id\tPRIVATE_NODE\t1\tCF\tOK\t0\t200\t20\t30\t12.3\t2.1\t100\tPRIVATE_ERROR\n'

    def results(self):
        directory = self.base / 'results'
        directory.mkdir(exist_ok=True)
        (directory / 'history').mkdir(exist_ok=True)
        # Isolated hash boundary confirms the schema provider for result projection tests.
        # Original private scripts never enter public fixtures and are never executed.
        tools = self.base / 'audit-bin'
        tools.mkdir(exist_ok=True)
        hasher = tools / 'sha256sum'
        hasher.write_text('#!/bin/sh\nprintf "cab3ffda3cdbdff192c3a91729b806c3998f2340418306ce5c4af67573fb6279  -\\n"\n')
        hasher.chmod(0o755)
        self.env['PATH'] = str(tools) + ':' + os.environ['PATH']
        return directory

    def test_latest_real_schema_is_redacted_observations(self):
        directory = self.results()
        (directory / 'latest.tsv').write_text(self.RAW_HEADER + self.RAW_OK + self.RAW_OK.replace('\tOK\t', '\tFAIL\t'))
        data = self.inspect()
        self.assertEqual(data['latest']['speed'], dict(samples=2, success=1, failed=1))
        self.assertIsNone(data['latest']['summary'])
        self.assertFalse(data['run_supported'])
        self.assertEqual(data['state'], 'UNKNOWN')
        calls = self.poll(self.message())
        sent = next(c for c in calls if c[:2] == ['telegram', 'send-message'])
        self.assertIn('Замеры скорости: 2', sent[3])
        self.assertNotIn('private-id', sent[3])
        self.assertNotIn('PRIVATE_', sent[3])

    def test_header_only_files_are_not_measurement_evidence(self):
        directory = self.results()
        for name, header in (
            ('latest.tsv', self.RAW_HEADER),
            ('latest-summary.tsv', 'node_id\tname\tscore\teligible\tmedian_mbps\tmedian_latency_ms\t'
             'success_rate_pct\tspread_pct\tfailures\tstalls\tprovider_good\tcapability\t'
             'chatgpt_pass\topenai_pass\thttps_pass\tloc\tsource_stage\n'),
            ('latest-capability.tsv', 'stage\tnode_id\tname\teligible\tgoogle_pass\tchatgpt_pass\t'
             'openai_pass\thttps_pass\tloc\n'),
            ('history/20261010-220000.tsv', self.RAW_HEADER),
        ):
            (directory / name).write_text(header)
        data = self.inspect()
        self.assertEqual(data['state'], 'UNKNOWN')
        self.assertFalse(data['run_supported'])
        self.assertEqual(data['latest'], dict(speed=None, summary=None, capability=None))
        self.assertEqual(data['history'], [dict(run_id='20261010-220000', speed=None)])

    def test_header_only_latest_reports_no_measurements_in_telegram(self):
        directory = self.results()
        (directory / 'latest.tsv').write_text(self.RAW_HEADER)
        calls = self.poll(self.message())
        text = next(c[3] for c in calls if c[:2] == ['telegram', 'send-message'])
        self.assertIn('Нет читаемого отчёта', text)
        self.assertNotIn('Замеры скорости:', text)

    def test_corrupt_oversized_and_symlink_results_fail_closed(self):
        directory = self.results()
        file = directory / 'latest.tsv'
        for text in (self.RAW_HEADER + self.RAW_OK.replace('\tOK\t', '\tWRONG\t'),
                     self.RAW_HEADER + self.RAW_OK.replace('12.3', 'nan'),
                     self.RAW_HEADER + 'x' * 262144, (self.RAW_HEADER + self.RAW_OK).rstrip('\n'), 'unrecognized schema\n'):
            file.write_text(text)
            self.assertIsNone(self.inspect()['latest']['speed'])
        file.unlink()
        file.symlink_to(self.provider)
        self.assertIsNone(self.inspect()['latest']['speed'])

    def test_history_caps_twenty_and_ignores_unsafe_names(self):
        directory = self.results()
        history = directory / 'history'
        for day in range(1, 26):
            (history / f'202610{day:02d}-220000.tsv').write_text(self.RAW_HEADER + self.RAW_OK.replace('20261010-220000', f'202610{day:02d}-220000'))
        (history / 'PRIVATE_NAME.tsv').write_text(self.RAW_HEADER + self.RAW_OK)
        data = self.inspect()
        self.assertEqual(len(data['history']), 20)
        self.assertEqual(data['history'][0]['run_id'], '20261025-220000')
        self.assertEqual(data['history'][-1]['run_id'], '20261006-220000')
        self.assertTrue(all(row['speed']['samples'] == 1 for row in data['history']))

    def test_history_listing_budget_fails_closed(self):
        history = self.results() / 'history'
        for i in range(100):
            (history / (str(i) + 'x' * 140 + '.tsv')).write_text('')
        self.assertIsNone(self.inspect()['history'])

    def test_unconfirmed_or_missing_provider_hides_stale_results(self):
        directory = self.results()
        (directory / 'latest.tsv').write_text(self.RAW_HEADER + self.RAW_OK)
        (self.base / 'audit-bin/sha256sum').unlink()
        self.assertIsNone(self.inspect()['latest'])
        self.provider.unlink()
        self.assertIsNone(self.inspect()['history'])

    def test_history_run_mismatch_and_mixed_rows_are_rejected(self):
        history = self.results() / 'history'
        file = history / '20261011-220000.tsv'
        file.write_text(self.RAW_HEADER + self.RAW_OK)
        self.assertIsNone(self.inspect()['history'][0]['speed'])
        file.write_text(self.RAW_HEADER + self.RAW_OK.replace('20261010','20261011') + self.RAW_OK)
        self.assertIsNone(self.inspect()['history'][0]['speed'])

    def test_non_tsv_history_entries_are_bounded_before_filtering(self):
        history = self.results() / 'history'
        for i in range(100):
            (history / (str(i) + 'x' * 140 + '.log')).write_text('')
        self.assertIsNone(self.inspect()['history'])

    def test_results_directory_symlink_refused(self):
        directory = self.results()
        (directory / 'latest.tsv').write_text(self.RAW_HEADER + self.RAW_OK)
        moved = self.base / 'moved'
        directory.rename(moved)
        directory.symlink_to(moved, target_is_directory=True)
        self.assertIsNone(self.inspect()['latest'])

    def test_summary_and_capability_actual_headers(self):
        directory = self.results()
        summary = 'node_id\tname\tscore\teligible\tmedian_mbps\tmedian_latency_ms\tsuccess_rate_pct\tspread_pct\tfailures\tstalls\tprovider_good\tcapability\tchatgpt_pass\topenai_pass\thttps_pass\tloc\tsource_stage\n'
        (directory / 'latest-summary.tsv').write_text(summary + 'private-id\tPRIVATE_NODE\t90.0\tYES\t12.1\t20\t100\t0\t0\t0\t2\tYES\t2\t2\t2\tXX\tdeep\n')
        cap = 'stage\tnode_id\tname\teligible\tgoogle_pass\tchatgpt_pass\topenai_pass\thttps_pass\tloc\n'
        (directory / 'latest-capability.tsv').write_text(cap + 'cap_only\tprivate-id\tPRIVATE_NODE\tNO\t0\t0\t0\t0\tXX\n')
        data = self.inspect()
        self.assertEqual(data['latest']['summary'], dict(nodes=1, eligible=1, top=[dict(country='XX', mbps=12.1, latency_ms=20)]))
        self.assertEqual(data['latest']['capability'], dict(nodes=1, eligible=0))


if __name__ == '__main__':
    unittest.main()
