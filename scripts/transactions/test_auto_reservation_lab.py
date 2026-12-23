"""CP10b durable reservation laboratory. Never executes a real probe or runtime writer."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import signal
import re
import stat
import subprocess
import sys
import tempfile
import unittest
from test_auto_policy import BOOT, CONTEXT, INCARNATION, INCIDENTS, policy, snapshot

ALLOWED=['first','second','third']


def encoded(value): return (json.dumps(value, sort_keys=True, separators=(',',':'))+'\n').encode()


def digest(raw): return hashlib.sha256(raw).hexdigest()


def initial():
    return dict(schema_version=1, mode='synthetic', role='MAIN', generation=7, boot_id=BOOT,
                context=CONTEXT, active='current', allowed=ALLOWED,
                ledger=dict(schema_version=1, episode_id=None, attempted=[], last_attempt=None),
                operations=[], episodes=[])


def request(now=1000,episode='main-123',boot=BOOT):
    p=policy(now);p.pop('ledger');p['allowed']=list(ALLOWED);p['boot_id']=boot
    p['incident'].update(incident_id=episode,opened_boot_id=boot)
    for observation in p['observations']:
        sc=observation['observation'];sc['boot_id']=boot
        for name,c in observation['components'].items():
            c['sample'].update(boot_id=boot,id=f"{boot}:{sc['incarnation']}:{sc['sequence']}:{name}")
    return p


class DurableReservation(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir='/tmp',prefix='hg-auto-reserve.')
        self.addCleanup(tmp.cleanup);self.base=Path(tmp.name);self.state=self.base/'state.json'
        self.state.write_bytes(encoded(initial()));self.state.chmod(0o600)
        self.lock=self.base/'lock';self.lock.touch(mode=0o600)

    def envelope(self,operation,p=None,fault='none',expected=None):
        return dict(mode='synthetic',role='MAIN',generation=7,operation=operation,
                    expected_state_sha256=digest(self.state.read_bytes()) if expected is None else expected,
                    policy=request() if p is None else p,fault=fault)

    def launch(self,frame):
        return subprocess.Popen([sys.executable,'-B',str(Path(__file__).resolve()),'--worker',str(self.base)],
                                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)

    def invoke(self,frame,crash=False):
        proc=self.launch(frame);out,err=proc.communicate(encoded(frame),timeout=10)
        self.assertEqual(err,b'')
        if crash:
            self.assertEqual(proc.returncode,-signal.SIGKILL);self.assertEqual(out,b'');return None
        self.assertEqual(proc.returncode,0,out);r=json.loads(out)
        self.assertFalse(r['changes_applied']);self.assertFalse(r['physical_probe'])
        return r

    def marker(self,operation): return self.base/f'probe-{operation}.json'

    def held(self,operation,p=None,reason=None,**kwargs):
        r=self.invoke(self.envelope(operation,p,**kwargs));self.assertEqual(r['decision'],'HOLD',r)
        if reason:self.assertEqual(r['reason'],reason)
        self.assertFalse(self.marker(operation).exists())
        return r

    def reserved(self,operation,p,candidate):
        r=self.invoke(self.envelope(operation,p));self.assertEqual((r['decision'],r['candidate']),('RESERVED_FIXTURE',candidate))
        m=json.loads(self.marker(operation).read_bytes());state=json.loads(self.state.read_bytes())
        self.assertEqual(m,dict(operation=operation,candidate=candidate,reservation_sha256=digest(self.state.read_bytes())))
        self.assertIn(operation,state['operations']);self.assertEqual(state['ledger']['attempted'][-1],candidate)

    def test_process_restart_budget_and_global_cooldown(self):
        self.reserved('op_a',request(1000),'first')
        self.held('op_early',request(1899),'cooldown')
        self.reserved('op_b',request(1900),'second')
        self.reserved('op_c',request(2800),'third')
        self.held('op_d',request(3700),'attempt_limit')
        self.held('op_next',request(3699,'main-124'),'cooldown')
        self.reserved('op_next',request(3700,'main-124'),'first')
        self.held('op_old_episode',request(4600,'main-123'),'episode_already_left')
        r=self.invoke(self.envelope('op_a',request(4600,'main-125')));self.assertEqual(r['reason'],'operation_already_reserved')
        self.assertEqual(len(list(self.base.glob('probe-*.json'))),4)

    def test_real_kill_after_reservation_and_after_effect_never_replay(self):
        self.invoke(self.envelope('op_a',request(1000),fault='after_reserve'),crash=True)
        self.assertFalse(self.marker('op_a').exists());self.assertEqual(json.loads(self.state.read_bytes())['ledger']['attempted'],['first'])
        self.held('op_a',request(1000),'operation_already_reserved')
        self.held('op_b',request(1899),'cooldown')
        self.reserved('op_b',request(1900),'second')
        self.invoke(self.envelope('op_c',request(2800),fault='after_effect'),crash=True)
        stamp=self.marker('op_c').read_bytes();saved=self.state.read_bytes()
        r=self.invoke(self.envelope('op_c',request(3700,'main-125')));self.assertEqual(r['reason'],'operation_already_reserved')
        self.assertEqual((self.marker('op_c').read_bytes(),self.state.read_bytes()),(stamp,saved))
        self.assertEqual(len(list(self.base.glob('probe-*.json'))),2)

    def test_lock_and_concurrent_same_input_have_one_durable_reservation(self):
        with self.lock.open('rb') as f:
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            self.held('op_a',reason='lock_busy')
        a=self.envelope('op_a');b=self.envelope('op_b')
        pa=self.launch(a);pb=self.launch(b)
        results=[]
        for proc,frame in ((pa,a),(pb,b)):
            proc.stdin.write(encoded(frame));proc.stdin.close();proc.stdin=None
        for proc in (pa,pb):
            out,err=proc.communicate(timeout=10);self.assertEqual((proc.returncode,err),(0,b''));results.append(json.loads(out))
        self.assertEqual(sorted(r['decision'] for r in results),['HOLD','RESERVED_FIXTURE'])
        self.assertEqual(len(list(self.base.glob('probe-*.json'))),1)
        self.assertEqual(len(json.loads(self.state.read_bytes())['operations']),1)

    def test_untrusted_boot_time_evidence_owner_and_role_never_reserve(self):
        original=self.state.read_bytes()
        stale=request();stale['observations']=[snapshot(1,880),snapshot(2,940),snapshot(3,1000)]
        unknown=request();unknown['observations'][1]['components']['wan']['state']='UNKNOWN'
        wrong=request();wrong['incident']['component']='redmi'
        for p,reason in ((request(1800,boot=INCARNATION),'boot_unconfirmed'),(stale,'stale_or_unbound_sample'),(unknown,'wan_unavailable'),(wrong,'incident_unconfirmed'),({**request(),'owner':'vendor'},'ownership_unconfirmed'),({**request(),'allowed':['third','first','second']},'role_pool_changed')):
            self.held('op_a',p,reason);self.assertEqual(self.state.read_bytes(),original)
        self.reserved('op_a',request(1000),'first')
        self.held('op_b',request(999),'invalid_ledger')
        self.held('op_b',request(9000,boot=INCARNATION),'boot_unconfirmed')
        shifted=request(1899);shifted['now_epoch']+=86400*100
        self.held('op_b',shifted,'cooldown')

    def test_storage_and_foreign_drift_never_initialize_or_probe(self):
        good=self.state.read_bytes();expected=digest(good)
        self.state.write_bytes(good+b' ')
        self.held('op_a',expected=expected,reason='foreign_drift')
        self.assertEqual(self.state.read_bytes(),good+b' ')
        self.state.write_bytes(b'bad-json')
        self.held('op_a',reason='storage_invalid');self.assertEqual(self.state.read_bytes(),b'bad-json')
        self.state.write_bytes(b'x'*16385);self.held('op_a',reason='storage_invalid')
        self.state.unlink();self.held('op_a',expected=expected,reason='storage_invalid');self.assertFalse(self.state.exists())
        other=self.base/'other';other.write_bytes(good);self.state.symlink_to(other)
        self.held('op_a',expected=expected,reason='storage_invalid');self.assertEqual(other.read_bytes(),good)
        self.state.unlink();self.state.write_bytes(good);self.state.chmod(0o600)
        self.held('op_a',reason='storage_unavailable',fault='before_write')
        self.assertEqual(self.state.read_bytes(),good)
        self.marker('op_b').write_bytes(b'existing effect')
        r=self.invoke(self.envelope('op_b'));self.assertEqual(r['reason'],'effect_unconfirmed')
        self.assertEqual(self.marker('op_b').read_bytes(),b'existing effect')
        self.assertIn('op_b',json.loads(self.state.read_bytes())['operations'])


# Worker lives only in this test file. No gateway CLI, service, network or installation entrypoint.
STATE_LIMIT=16384
REQUEST_LIMIT=65536


def strict_json(raw):
    def unique(pairs):
        value={}
        for k,v in pairs:
            if k in value:raise ValueError('duplicate key')
            value[k]=v
        return value
    def constant(_):raise ValueError('nonfinite value')
    return json.loads(raw,object_pairs_hook=unique,parse_constant=constant)


def regular(path):
    fd=os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW|os.O_CLOEXEC)
    st=os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or stat.S_IMODE(st.st_mode)!=0o600 or st.st_uid!=os.getuid() or st.st_nlink!=1:
        os.close(fd);raise ValueError('unsafe file')
    return fd


def read_state(base):
    with os.fdopen(regular(base/'state.json'),'rb') as f:raw=f.read(STATE_LIMIT+1)
    if not raw or len(raw)>STATE_LIMIT:raise ValueError('state size')
    return raw


def write_state(base,updated):
    raw=encoded(updated)
    if len(raw)>STATE_LIMIT:raise OSError('fixture full')
    fd,name=tempfile.mkstemp(prefix='reservation-',dir=base)
    try:
        with os.fdopen(fd,'wb') as f:
            f.write(raw);f.flush();os.fsync(f.fileno())
        os.replace(name,base/'state.json')
        sync_dir(base)
    finally:
        Path(name).unlink(missing_ok=True)
    return raw


def sync_dir(base):
    fd=os.open(base,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:os.fsync(fd)
    finally:os.close(fd)


def pattern(value,regex):return isinstance(value,str) and re.fullmatch(regex,value) is not None


def ordered_ids(values,regex):
    return isinstance(values,list) and len(values)<=16 and all(pattern(v,regex) for v in values) and len(set(values))==len(values)


def valid_state(value):
    anchor=initial()
    if not isinstance(value,dict) or set(value)!=set(anchor):return False
    if any(value[k]!=anchor[k] for k in ('schema_version','mode','role','generation','boot_id','context','active','allowed')):return False
    if type(value['schema_version']) is not int or type(value['generation']) is not int:return False
    ops,episodes,ledger=value['operations'],value['episodes'],value['ledger']
    if not ordered_ids(ops,r'op_[a-z0-9_]{1,32}') or not ordered_ids(episodes,r'main-[0-9]{1,160}'):return False
    if not isinstance(ledger,dict) or set(ledger)!=set(anchor['ledger']):return False
    if not ops:return not episodes and ledger==anchor['ledger']
    if not episodes or ledger.get('episode_id')!=episodes[-1]:return False
    attempted=ledger.get('attempted');last=ledger.get('last_attempt')
    return (type(ledger.get('schema_version')) is int and ledger['schema_version']==1 and
            isinstance(attempted,list) and 1<=len(attempted)<=3 and
            all(isinstance(v,str) and v in ALLOWED for v in attempted) and len(set(attempted))==len(attempted) and
            isinstance(last,dict) and set(last)=={'boot_id','uptime'} and last['boot_id']==BOOT and
            type(last['uptime']) is int and last['uptime']>=0 and len(ops)>=len(attempted) and len(ops)>=len(episodes))


def result(reason,decision='HOLD',candidate=None):
    return dict(decision=decision,reason=reason,candidate=candidate,changes_applied=False,physical_probe=False)


def evaluate(base,frame):
    path=base/'lock'
    try:
        lock=regular(path)
    except (OSError,ValueError):return result('storage_invalid')
    try:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return result('lock_busy')
        try:raw=read_state(base)
        except (OSError,ValueError):return result('storage_invalid')
        if digest(raw)!=frame['expected_state_sha256']:return result('foreign_drift')
        try:state=strict_json(raw)
        except (UnicodeError,ValueError,RecursionError):return result('storage_invalid')
        if not valid_state(state) or encoded(state)!=raw:return result('storage_invalid')
        op=frame['operation'];p=frame['policy']
        if op in state['operations']:return result('operation_already_reserved')
        if len(state['operations'])>=16:return result('storage_unavailable')
        if p.get('boot_id')!=state['boot_id']:return result('boot_unconfirmed')
        if p.get('context')!=state['context'] or p.get('active')!=state['active'] or p.get('allowed')!=state['allowed']:
            return result('role_pool_changed')
        incident=p.get('incident')
        episode=incident.get('incident_id') if isinstance(incident,dict) else None
        if episode in state['episodes'] and episode!=state['ledger']['episode_id']:return result('episode_already_left')
        p={**p,'ledger':state['ledger']}
        try:
            proc=subprocess.run(['ucode',str(INCIDENTS),'/usr/bin/gateway','auto-policy'],input=encoded(p),
                                capture_output=True,timeout=5,check=True)
            decision=strict_json(proc.stdout)
        except (OSError,ValueError,subprocess.SubprocessError):return result('policy_unavailable')
        if not isinstance(decision,dict) or decision.get('changes_applied') is not False:return result('policy_unavailable')
        if decision.get('decision')=='HOLD':return result(decision['reason'])
        candidate=decision.get('candidate');reservation=decision.get('reservation')
        if decision.get('decision')!='PROBE_CANDIDATE' or candidate not in state['allowed'] or not isinstance(reservation,dict):
            return result('policy_unavailable')
        # Only the actual policy decides the candidate, episode budget and cooldown.
        updated={**state,'ledger':reservation,'operations':[*state['operations'],op]}
        if reservation.get('episode_id') not in state['episodes']:
            updated['episodes']=[*state['episodes'],reservation.get('episode_id')]
        if not valid_state(updated):return result('policy_unavailable')
        try:
            if read_state(base)!=raw:return result('foreign_drift')
            if frame['fault']=='before_write':return result('storage_unavailable')
            stored=write_state(base,updated)
            if read_state(base)!=stored:return result('foreign_drift')
        except (OSError,ValueError):return result('storage_unavailable')
        # Actual process death at this boundary consumes a reservation, never a repeated probe.
        if frame['fault']=='after_reserve':os.kill(os.getpid(),signal.SIGKILL)
        try:
            fd=os.open(base/f'probe-{op}.json',os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
            with os.fdopen(fd,'wb') as f:
                f.write(encoded(dict(operation=op,candidate=candidate,reservation_sha256=digest(stored))))
                f.flush();os.fsync(f.fileno())
            sync_dir(base)
        except OSError:return result('effect_unconfirmed')
        if frame['fault']=='after_effect':os.kill(os.getpid(),signal.SIGKILL)
        return result('synthetic_probe_receipt','RESERVED_FIXTURE',candidate)
    finally:os.close(lock)


def worker(path):
    try:
        # Only disposable private fixture directories under /tmp, no production paths.
        info=path.lstat()
        if path.parent!=Path('/tmp') or not path.name.startswith('hg-auto-reserve.') or path.resolve()!=path or not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode)!=0o700 or info.st_uid!=os.getuid():
            raise ValueError('not fixture directory')
        raw=sys.stdin.buffer.read(REQUEST_LIMIT+1)
        if not raw or len(raw)>REQUEST_LIMIT:raise ValueError('request limit')
        frame=strict_json(raw)
        if (not isinstance(frame,dict) or set(frame)!={'mode','role','generation','operation','expected_state_sha256','policy','fault'} or
            frame['mode']!='synthetic' or frame['role']!='MAIN' or type(frame['generation']) is not int or frame['generation']!=7 or
            not pattern(frame['operation'],r'op_[a-z0-9_]{1,32}') or not pattern(frame['expected_state_sha256'],r'[0-9a-f]{64}') or
            not isinstance(frame['policy'],dict) or 'ledger' in frame['policy'] or frame['fault'] not in ('none','before_write','after_reserve','after_effect')):
            raise ValueError('invalid fixture request')
        output=evaluate(path,frame)
    except (OSError,ValueError,RecursionError):output=result('invalid_fixture_request')
    print(json.dumps(output))


if __name__=='__main__':
    if len(sys.argv)==3 and sys.argv[1]=='--worker':worker(Path(sys.argv[2]))
    else:unittest.main()
