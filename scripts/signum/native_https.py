"""Native ucode/curl HTTPS protocol E2E; actual SIGNUM behind a loopback TLS relay."""
import argparse
import json
import os
import signal
from pathlib import Path
import selectors
import ssl
import subprocess
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread

from test_projection import CONTEXT
from test_snapshot import SnapshotTests

HERE = Path(__file__).resolve().parent
GATEWAY = 'gw_' + 'a'*32


class Relay(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, context, lab):
        self.lab = lab
        self.requests = []
        self.drop_next = False
        self.bad_ack_next = False
        self.duplicate_ack_remaining = 0
        self.block_next = False
        self.block_entered = Event()
        self.block_release = Event()
        super().__init__(('127.0.0.1',0),Handler)
        self.socket = context.wrap_socket(self.socket,server_side=True)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path not in ('/api/v1/session','/api/v1/challenge','/api/v1/heartbeat'):
            self.send_error(404)
            return
        size = int(self.headers.get('Content-Length','0'))
        assert 0 < size <= 8192
        raw = self.rfile.read(size)
        assert self.headers.get('Authorization') == 'Bearer '+self.server.lab.token
        status, response = self.server.lab.request(self.path,raw)
        self.server.requests.append((self.path,raw,status,response))
        if self.path.endswith('/heartbeat') and self.server.drop_next:
            self.server.drop_next = False
            self.close_connection = True
            return
        if self.path.endswith('/heartbeat') and self.server.bad_ack_next:
            self.server.bad_ack_next = False
            response = dict(response,sequence=response['sequence']+1)
        if self.path.endswith('/heartbeat') and self.server.block_next:
            self.server.block_next = False
            self.server.block_entered.set()
            self.server.block_release.wait(10)
        body = json.dumps(response).encode()
        if self.path.endswith('/heartbeat') and self.server.duplicate_ack_remaining:
            self.server.duplicate_ack_remaining -= 1
            body = body[:-1]+b', "sequence": '+str(response['sequence']).encode()+b'}'
        self.send_response(status)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass


class Native:
    def __init__(self, source, lab, port, cert, mode='agent-lab'):
        directory = source.runtime/'signum-lab'
        directory.mkdir(mode=0o700,exist_ok=True)
        config = directory/'agent.json'
        config.write_text(json.dumps(dict(gateway_id=GATEWAY,token=lab.token,port=port)))
        config.chmod(0o600)
        ca = directory/'ca.pem'
        ca.write_bytes(cert.read_bytes())
        ca.chmod(0o600)
        self.directory = directory
        self.proc = subprocess.Popen(
            ['ucode',str(HERE/'project-health.uc'),mode],
            env=source.env | {'HG_SIGNUM_LAB':'1'}, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
        )

    def read(self, timeout=20):
        with selectors.DefaultSelector() as selector:
            selector.register(self.proc.stdout,selectors.EVENT_READ)
            assert selector.select(timeout), 'native client response timed out'
            raw = self.proc.stdout.readline(1025)
        assert 0 < len(raw) <= 1024, 'native client did not report a bounded result'
        return json.loads(raw)

    def tick(self):
        self.proc.stdin.write(b'tick\n')
        self.proc.stdin.flush()
        result = self.read()
        assert not (self.directory/'curl.conf').exists()
        assert not (self.directory/'request.json').exists()
        return result

    def kill_group(self):
        assert self.proc.poll() is None
        assert os.getpgid(self.proc.pid) == self.proc.pid
        os.killpg(self.proc.pid,signal.SIGKILL)
        self.proc.wait(timeout=10)

    def close(self):
        if self.proc.poll() is None:
            self.proc.stdin.write(b'stop\n')
            self.proc.stdin.flush()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.kill_group()
                raise
        for stream in (self.proc.stdin,self.proc.stdout,self.proc.stderr):
            stream.close()


def exercise(lab, report, path):
    source = SnapshotTests()
    source.setUp()
    cert,key = path/'cert.pem',path/'key.pem'
    subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes',
                    '-days','1','-subj','/CN=127.0.0.1',
                    '-addext','subjectAltName=IP:127.0.0.1',
                    '-keyout',str(key),'-out',str(cert)],
                   capture_output=True,check=True,timeout=30)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert,key)
    lab.cli('init-db',str(lab.db))
    lab.token = lab.cli('provision',str(lab.db),GATEWAY,'--ordered-samples')
    lab.launch()
    with Relay(context,lab) as relay:
        thread = Thread(target=relay.serve_forever,daemon=True)
        thread.start()
        agent = None
        try:
            agent = Native(source,lab,relay.server_address[1],cert)
            assert agent.read() == {'result':'READY'}

            def tick(vpn, context=CONTEXT):
                health = source.source()
                health['observation']['context'] = context
                for name, item in health['components'].items():
                    if name in ('main','torrent'):
                        item['state'] = vpn
                    if 'sample' in item:
                        item['sample']['context'] = context
                source.tick(health)
                value = agent.tick()
                time.sleep(1.2)
                return value

            relay.drop_next = True
            assert tick('DOWN') == {'result':'DUPLICATE','fence':True,'retried':True}
            beats = [r for r in relay.requests if r[0].endswith('/heartbeat')]
            assert len(beats) == 2 and beats[0][1] == beats[1][1]
            assert [r[3]['status'] for r in beats] == ['ACCEPTED','DUPLICATE']
            assert all(v == {'status':'UNKNOWN'}
                       for v in json.loads(beats[0][1])['observations'].values())
            report('NATIVE-HTTPS-01',boundary='real TLS, session/challenge, lost ACK and identical retry')

            for i in range(3):
                assert tick('DOWN') == {'result':'ACCEPTED','fence':False,'retried':False}
                if i < 2:
                    assert not lab.active()
            assert lab.active() == {'MAIN_VPN_DOWN','TORRENT_VPN_DOWN','BOTH_VPN_DOWN'}
            report('NATIVE-HTTPS-02',boundary='three actual snapshot ticks to durable incidents')
            assert tick('OK','f'*64)['fence'] is True
            assert len(lab.active()) == 3
            assert tick('OK','f'*64)['fence'] is False
            assert len(lab.active()) == 3
            assert tick('OK','f'*64)['fence'] is False
            assert not lab.active()
            assert lab.query('SELECT count(*) FROM sample_identities') == [(0,)]
            assert lab.query('PRAGMA integrity_check') == [('ok',)]
            report('NATIVE-HTTPS-03',boundary='native context fence and two distinct recovery samples')

            lab.kill()
            lab.launch()
            assert tick('DOWN','f'*64)['result'] == 'UNAVAILABLE'
            assert tick('DOWN','f'*64)['fence'] is True
            assert not lab.active()
            report('NATIVE-HTTPS-04',boundary='real server restart, old session refused, new fence')

            relay.bad_ack_next = True
            assert tick('DOWN','e'*64)['result'] == 'UNAVAILABLE'
            assert tick('DOWN','e'*64)['fence'] is True
            assert not lab.active()
            report('NATIVE-HTTPS-05',boundary='mismatched ACK cannot commit context or sequence')

            relay.duplicate_ack_remaining = 2
            assert tick('DOWN','a'*64)['result'] == 'UNAVAILABLE'
            assert relay.duplicate_ack_remaining == 0
            assert tick('DOWN','a'*64)['fence'] is True
            report('NATIVE-HTTPS-07',boundary='duplicate JSON keys rejected, new fence required')

            agent.close()
            agent = None
            other_cert,other_key = path/'other.pem',path/'other.key'
            subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes',
                            '-days','1','-subj','/CN=untrusted-test-ca',
                            '-keyout',str(other_key),'-out',str(other_cert)],
                           capture_output=True,check=True,timeout=30)
            count = len(relay.requests)
            agent = Native(source,lab,relay.server_address[1],other_cert)
            assert agent.read() == {'result':'READY'}
            assert agent.tick() == {'result':'UNAVAILABLE'}
            assert len(relay.requests) == count
            report('NATIVE-HTTPS-06',boundary='untrusted TLS certificate rejected before HTTP')
            agent.close()
            agent = None

            # Start an actual autonomous process, no tick input.
            source.tick(source.source())
            agent = Native(source,lab,relay.server_address[1],cert,'agent-auto-lab')
            assert agent.read() == {'result':'READY'}
            assert agent.read()['fence'] is True
            first = time.monotonic()
            source.tick(source.source())
            assert agent.read(timeout=40)['fence'] is False
            elapsed = time.monotonic()-first
            assert 29 <= elapsed <= 35, elapsed
            agent.proc.wait(timeout=10)
            assert agent.proc.returncode == 0
            assert not (agent.directory/'curl.conf').exists()
            assert not (agent.directory/'request.json').exists()
            report('NATIVE-AUTO-01',interval_ms=round(elapsed*1000),
                   boundary='actual 30-second autonomous cadence, natural shutdown')
            agent.close()
            agent = None

            # Block response after actual server acceptance. Kill only this test process group.
            relay.block_next = True
            source.tick(source.source())
            agent = Native(source,lab,relay.server_address[1],cert,'agent-auto-lab')
            assert agent.read() == {'result':'READY'}
            assert relay.block_entered.wait(10)
            assert (agent.directory/'curl.conf').is_file()
            assert (agent.directory/'request.json').is_file()
            agent.kill_group()
            relay.block_release.set()
            agent.close()
            agent = None
            agent = Native(source,lab,relay.server_address[1],cert)
            assert agent.read() == {'result':'READY'}
            assert not (agent.directory/'curl.conf').exists()
            assert not (agent.directory/'request.json').exists()
            assert agent.tick()['fence'] is True
            report('NATIVE-AUTO-02',boundary='actual process group crash, private remnants and new fence')

            def rejected_start():
                count = len(relay.requests)
                contender = subprocess.run(
                    ['ucode',str(HERE/'project-health.uc'),'agent-lab'],
                    env=source.env | {'HG_SIGNUM_LAB':'1'}, input=b'tick\n',
                    capture_output=True,timeout=10,
                )
                assert contender.returncode == 2 and contender.stdout == b''
                assert len(relay.requests) == count

            rejected_start()  # First owner is still alive and holds the lock.
            assert agent.tick()['result'] == 'ACCEPTED'
            directory = agent.directory
            agent.close()
            agent = None
            victim = path/'victim'
            victim.write_bytes(b'unchanged')
            stale = directory/'curl.conf'
            stale.symlink_to(victim)
            rejected_start()
            assert stale.is_symlink() and victim.read_bytes() == b'unchanged'
            stale.unlink()
            report('NATIVE-AUTO-03',boundary='exclusive owner and unsafe crash remnant refusal')
        finally:
            if agent is not None:
                agent.close()
            relay.shutdown()
            thread.join(timeout=5)
            source.doCleanups()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--signum-root',type=Path,required=True)
    root = parser.parse_args().signum_root.resolve()
    manifest = json.loads((HERE/'contract/manifest.json').read_text())
    actual = subprocess.check_output(['git','-C',str(root),'rev-parse','HEAD'],text=True).strip()
    assert actual == manifest['ordered_profile_commit']
    sys.path.insert(0,str(root/'scripts/e2e'))
    from system import Lab,report
    with tempfile.TemporaryDirectory(prefix='cudy-native-https-') as directory:
        path = Path(directory)
        lab = Lab(path)
        try:
            exercise(lab,report,path)
        finally:
            lab.kill()
    print('NATIVE_HTTPS_E2E_RESULT=PASS',flush=True)


if __name__ == '__main__':
    main()
