"""Offline conformance proof with the apk binary & trust anchor of the verified guest.
Provide extracted root and candidate/historical input directories. Never modifies either.
Run as an ordinary user in a writable temporary directory. Uses no scripts or network.
"""
import argparse, hashlib, json, os, shutil, struct, subprocess, zlib
from pathlib import Path
from tempfile import TemporaryDirectory

pkgs=("coreutils","coreutils-base64","coreutils-stat","coreutils-timeout")
v='9.9-r2'
filenames=[p+'-'+v+'.apk' for p in pkgs]


def apk(root,subroot,args):
    cmd=[str(root/'lib/ld-musl-x86_64.so.1'),'--library-path',f'{root}/lib:{root}/usr/lib',str(root/'usr/bin/apk'),'-p',str(subroot),'--no-network','--repositories-file','/dev/null']+list(args)
    return subprocess.run(cmd,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)


def ck(name,p,expected_rc,required_lines,error_lines=()):
    """The specific intended rejection must occur; any unrelated error fails this proof."""
    lines=p.stdout.splitlines()
    errors=[line for line in lines if line.startswith('ERROR:')]
    ok=(p.returncode==expected_rc
        and all(lines.count(line)==1 for line in required_lines)
        and sorted(errors)==sorted(error_lines))
    print(json.dumps({'test':name,'rc':p.returncode,'pass':ok,
                      'excerpt':[line for line in lines if line in required_lines or line in errors]}))
    if not ok: raise RuntimeError(f'{name}: rc={p.returncode}, expected={expected_rc}: {p.stdout[-3000:]}')


def expect_tampered_payload(p):
    error='ERROR: coreutils-base64-9.9-r2: file integrity error'
    ck('tampered-payload',p,1,[error],[error])


def expect_bad_index(p,path):
    ck('unsigned-index-refused',p,1,[f'{path}: UNTRUSTED signature'])


def expect_index_mismatch(p):
    errors=[f'ERROR: {name}-{v}: ADB integrity error' for name in pkgs]
    ck('valid-old-index-with-current-payload-refused',p,4,errors,errors)


def temp_world(root,path):
    (path/'etc/apk').mkdir(parents=True)
    for name in ('world','arch'):shutil.copyfile(root/'etc/apk'/name,path/'etc/apk'/name)
    shutil.copytree(root/'etc/apk/keys',path/'etc/apk/keys')
    shutil.copytree(root/'lib/apk/db',path/'lib/apk/db')
def install(root,path,repo):
    temp_world(root,path)
    return apk(root,path,['-X',str(repo/'packages.adb'),'add','--no-scripts','--no-commit-hooks'] + [p+'='+v for p in pkgs])
def snapshot(feed,path):
    path.mkdir()
    for f in filenames+['packages.adb']:shutil.copyfile(feed/f,path/f)
def verified_index(root,path):
    return apk(root,root,['verify',str(path)])
def run(root,feed,hist):
  p=apk(root,root,['--version']);ck('native-apk-version',p,0,['apk-tools 3.0.5, compiled for x86_64.'])
  ck('current-index-native-trust',verified_index(root,feed/'packages.adb'),0,[f'{feed}/packages.adb: OK'])
  ck('old-index-native-trust',verified_index(root,hist),0,[f'{hist}: OK'])
  # OpenWrt payloads are not individually signed. Trust is conveyed by exact index identity.
  ck('loose-apk-has-no-standalone-trust',apk(root,root,['verify',str(feed/filenames[1])]),1,[f'{feed/filenames[1]}: UNTRUSTED signature'])
  for label,idx in [('current',feed/'packages.adb'),('historical',hist)]:
    result=apk(root,root,['adbdump','--format','json',str(idx)])
    if result.returncode:raise RuntimeError('adbdump')
    entries=json.loads(result.stdout)['packages']; selected=[{k:p[k] for k in ('name','version','arch','file-size','hashes')} for p in entries if p['name'] in pkgs]
    assert len(selected)==4 and all(e['version']==v and e['arch']=='x86_64' for e in selected)
    print(json.dumps({'index':label,'rows':selected}))
  with TemporaryDirectory() as d:
    t=Path(d)
    p=install(root,t/'new-world',feed);ck('native-offline-install',p,0,[f'({i}/4) Installing {n} ({v})' for i,n in enumerate(pkgs,1)])
    for n in ('base64','stat','timeout'):
       f=t/'new-world/usr/libexec'/(n+'-coreutils')
       assert f.is_file() and f.stat().st_size>10000,n
    # Damage a payload DATA block but preserve *valid* compressed framing for the parser.
    broken=t/'broken';snapshot(feed,broken);f=broken/filenames[1];b=zlib.decompress(f.read_bytes()[4:],-15);b=bytearray(b);off=8;changed=False
    while off<len(b):
      h=struct.unpack_from('<I',b,off)[0];n=h & 0x3fffffff;assert n>=4
      if h>>30==2 and n>512:
        b[off+n-41]^=1;changed=True;break
      off+=(n+7)&~7
    assert changed
    c=zlib.compressobj(9,zlib.DEFLATED,-15);f.write_bytes(b'ADBd'+c.compress(b)+c.flush())
    expect_tampered_payload(install(root,t/'broken-world',broken))
    unsigned=t/'unsigned';snapshot(feed,unsigned);f=unsigned/'packages.adb';b=zlib.decompress(f.read_bytes()[4:],-15);h=struct.unpack_from('<I',b,8)[0];assert h>>30==0;op=8+((h+7)&~7);h=struct.unpack_from('<I',b,op)[0];assert h>>30==1 and op+(((h&0x3fffffff)+7)&~7)==len(b)
    # Keep a structurally valid index body and remove only its trailing signature for the negative.
    f.write_bytes(b[:op])
    expect_bad_index(verified_index(root,f),f)
    mismatch=t/'mismatch';snapshot(feed,mismatch);shutil.copyfile(hist,mismatch/'packages.adb')
    expect_index_mismatch(install(root,t/'mismatch-world',mismatch))
    p=apk(root,root,['adbdump','--format','json',str(feed/'packages.adb')]);objs=json.loads(p.stdout)['packages']
    assert all(next(j['file-size'] for j in objs if j['name']==n)==(feed/f).stat().st_size for n,f in zip(pkgs,filenames))
  print('NATIVE_PROVENANCE_PASS')
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--root",type=Path,required=True)
    ap.add_argument("--inputs",type=Path,required=True)
    ap.add_argument("--history",type=Path,required=True)
    opt=ap.parse_args()
    root,feed,hist=opt.root.resolve(),opt.inputs.resolve(),opt.history.resolve()
    if os.geteuid()==0: raise SystemExit("use a non-root account")
    if hashlib.sha256(hist.read_bytes()).hexdigest() != 'd0fe864ac61705f34e401099719ea3cf37625912eb3d54260a7cbcdcc8ae9126':
        raise SystemExit("wrong historical index")
    run(root,feed,hist)


if __name__=='__main__':main()
