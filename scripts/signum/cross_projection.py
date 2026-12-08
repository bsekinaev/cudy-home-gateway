"""Cross-repository projection E2E: real ucode output over TCP to actual SIGNUM.

Synthetic Health Core input only; this is not the native HTTP agent or physical LAB.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from test_projection import BOOT, CONTEXT, INCARNATION, frame
from test_snapshot import SnapshotTests

HERE = Path(__file__).resolve().parent
GATEWAY = 'gw_' + 'a' * 32
NEW_CONTEXT = 'f' * 64
WIRE_BOOT = BOOT.replace('-', '')


def project(value):
    result = subprocess.run(
        ['ucode', str(HERE / 'project-health.uc')],
        input=json.dumps(value), text=True, capture_output=True, timeout=10, check=True,
    )
    raw = result.stdout.encode()
    assert 0 < len(raw) <= 8192
    return raw, json.loads(raw)


def beat(lab, sid, seq, checked, context, previous, vpn):
    challenge = lab.post('challenge', {
        'schema_version': 1, 'gateway_id': GATEWAY, 'session_id': sid, 'sequence': seq,
    })
    value = frame()
    value.update(sample_profile='ordered-v1', sequence=seq, session_id=sid,
                 challenge=challenge['challenge'], uptime_seconds=checked + 1,
                 previous_context=previous)
    health = value['health']
    scope = health['observation']
    scope.update(sequence=seq, context=context, started_uptime=checked - 1,
                 finished_uptime=checked)
    for name in ('wan', 'main', 'torrent', 'dns'):
        component = health['components'][name]
        component['state'] = vpn if name in ('main', 'torrent') else 'OK'
        component['sample'].update(
            context=context, checked_uptime=checked, expires_uptime=checked + 120,
            id=f'{BOOT}:{INCARNATION}:{seq}:{name}',
        )
    raw, body = project(value)
    assert 'sample_profile' not in body
    for private in (context, 'PRIVATE_REASON', '192.0.2.1', INCARNATION):
        assert private.encode() not in raw
    assert lab.request('/api/v1/heartbeat', raw) == (
        200, {'schema_version': 1, 'sequence': seq, 'status': 'ACCEPTED'},
    )
    time.sleep(0.35)
    return body


def run(lab, report):
    lab.cli('init-db', str(lab.db))
    lab.token = lab.cli('provision', str(lab.db), GATEWAY, '--ordered-samples')
    lab.launch()
    sid = lab.post('session', {
        'schema_version': 1, 'gateway_id': GATEWAY, 'boot_id': WIRE_BOOT,
    })['session_id']
    beat(lab, sid, 1, 101, CONTEXT, CONTEXT, 'DOWN')
    beat(lab, sid, 2, 102, CONTEXT, CONTEXT, 'DOWN')
    assert not lab.active()
    unknown = beat(lab, sid, 3, 103, NEW_CONTEXT, CONTEXT, 'DOWN')
    assert all(v == {'status': 'UNKNOWN'} for v in unknown['observations'].values())
    assert lab.query('SELECT DISTINCT status FROM component_evidence') == [('UNKNOWN',)]
    report('CROSS-PROJ-01', boundary='native projection, real HTTP UNKNOWN ACK')
    for seq in (4, 5, 6):
        result = beat(lab, sid, seq, 100 + seq, NEW_CONTEXT, NEW_CONTEXT, 'DOWN')
        if seq < 6:
            assert not lab.active()
    assert lab.active() == {'MAIN_VPN_DOWN', 'TORRENT_VPN_DOWN', 'BOTH_VPN_DOWN'}
    assert lab.query('SELECT count(*) FROM notification_outbox') == [(4,)]
    assert lab.query('SELECT count(*) FROM ordered_samples') == [(4,)]
    assert lab.query('SELECT count(*) FROM sample_identities') == [(0,)]
    report('CROSS-PROJ-02', boundary='new context, three actual native observations to outbox')
    repeated = beat(lab, sid, 7, 106, NEW_CONTEXT, NEW_CONTEXT, 'DOWN')
    assert repeated['observations']['main']['sample']['sample_id'] == (
        result['observations']['main']['sample']['sample_id']
    )
    assert lab.query('SELECT count(*) FROM notification_outbox') == [(4,)]
    beat(lab, sid, 8, 108, NEW_CONTEXT, NEW_CONTEXT, 'OK')
    assert len(lab.active()) == 3
    beat(lab, sid, 9, 109, NEW_CONTEXT, NEW_CONTEXT, 'OK')
    assert not lab.active()
    assert lab.query('SELECT count(*) FROM notification_outbox') == [(8,)]
    assert lab.query('PRAGMA integrity_check') == [('ok',)]
    assert lab.query('PRAGMA foreign_key_check') == []
    report('CROSS-PROJ-03', boundary='native repeat, recovery, bounded ledger, durable outbox')


def run_export(lab, report):
    # Reuse the same isolated tick fixture as the native integration tests.
    source = SnapshotTests()
    source.setUp()
    try:
        lab.cli('init-db', str(lab.db))
        lab.token = lab.cli('provision', str(lab.db), GATEWAY, '--ordered-samples')
        lab.launch()
        sid = lab.post('session', {
            'schema_version': 1, 'gateway_id': GATEWAY, 'boot_id': source.boot.replace('-', ''),
        })['session_id']

        def send(seq, vpn, previous):
            h = source.source()
            for name in ('main','torrent'):
                h['components'][name]['state'] = vpn
            source.tick(h)
            challenge = lab.post('challenge', {
                'schema_version':1,'gateway_id':GATEWAY,'session_id':sid,'sequence':seq,
            })
            f = frame()
            f.update(sample_profile='ordered-v1', sequence=seq, session_id=sid,
                     challenge=challenge['challenge'], previous_context=previous)
            result = subprocess.run(
                ['ucode',str(HERE/'project-health.uc'),'--snapshot'],
                input=json.dumps(f),env=source.env,text=True,capture_output=True,timeout=10,
                check=True,
            )
            raw = result.stdout.encode()
            assert 0 < len(raw) <= 8192
            assert b'PRIVATE_REASON' not in raw and INCARNATION.encode() not in raw
            assert lab.request('/api/v1/heartbeat',raw) == (
                200, {'schema_version':1,'sequence':seq,'status':'ACCEPTED'},
            )
            time.sleep(1.2)  # Distinct real kernel monotonic source seconds.
            return json.loads(raw)

        initial = send(1,'DOWN',None)
        assert all(v == {'status':'UNKNOWN'} for v in initial['observations'].values())
        report('CROSS-SNAPSHOT-01',boundary='actual tick, private file, native reader and UNKNOWN ACK')
        for seq in (2,3,4):
            send(seq,'DOWN',CONTEXT)
        assert lab.active() == {'MAIN_VPN_DOWN','TORRENT_VPN_DOWN','BOTH_VPN_DOWN'}
        assert lab.query('SELECT count(*) FROM ordered_samples') == [(4,)]
        assert lab.query('SELECT count(*) FROM sample_identities') == [(0,)]
        assert lab.query('SELECT count(*) FROM notification_outbox') == [(4,)]
        report('CROSS-SNAPSHOT-02',boundary='actual snapshot cycles to durable server incidents')
        for seq in (5,6):
            send(seq,'OK',CONTEXT)
        assert not lab.active()
        assert lab.query('SELECT count(*) FROM notification_outbox') == [(8,)]
        assert lab.query('PRAGMA integrity_check') == [('ok',)]
        assert len((source.base/'calls').read_text()) == 6
        report('CROSS-SNAPSHOT-03',boundary='recovery and exactly one health collection per tick')
    finally:
        source.doCleanups()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--signum-root', type=Path, required=True)
    args = parser.parse_args()
    root = args.signum_root.resolve()
    manifest = json.loads((HERE / 'contract/manifest.json').read_text())
    actual = subprocess.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD'],
                                     text=True).strip()
    assert actual == manifest['ordered_profile_commit']
    sys.path.insert(0, str(root / 'scripts/e2e'))
    from system import Lab, report
    with tempfile.TemporaryDirectory(prefix='cudy-signum-cross-') as directory:
        lab = Lab(Path(directory))
        try:
            run(lab, report)
        finally:
            lab.kill()
    with tempfile.TemporaryDirectory(prefix='cudy-signum-snapshot-') as directory:
        lab = Lab(Path(directory))
        try:
            run_export(lab, report)
        finally:
            lab.kill()
    print('CROSS_PROJECTION_E2E_RESULT=PASS', flush=True)
    print('CROSS_SNAPSHOT_E2E_RESULT=PASS', flush=True)


if __name__ == '__main__':
    main()
