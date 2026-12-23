"""Materialize the pinned CP01 lab input set. Atomic output, no fallback on feed drift."""
import argparse
import concurrent.futures
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
RELEASE = 'openwrt-25.12.5-x86-64-generic-'
KERNEL, ROOTFS = RELEASE+'kernel.bin', RELEASE+'ext4-rootfs.img.gz'
KEYDIR = 'openwrt-keyring-2025.12.10~f0670054'
KEYARCH = KEYDIR+'.tar.zst'
REL_URL = 'https://downloads.openwrt.org/releases/25.12.5/targets/x86/64/'
PKG_URL = 'https://downloads.openwrt.org/releases/25.12.5/packages/x86_64/packages/'
APKS = tuple('coreutils'+s+'-9.9-r2.apk' for s in ('','-base64','-stat','-timeout'))
ORIGINS = {**{n:PKG_URL for n in ('packages.adb','packages.adb.asc',*APKS)},
           **{n:REL_URL for n in (KERNEL,ROOTFS,'sha256sums','sha256sums.asc')},
           KEYARCH:'https://sources.openwrt.org/'}
SIGNER='92C561DE55AE6552F3C736B82B0151090606D1D9'
PRIMARY='8A8BC12F46B836C0F9CDB36F1D53D1877742E911'
KEYRING_RECIPE_SHA='a8e0c09678109c576a54ed5101ac83131015533da899c10d9e276c200cf97b1b'


class RefuseRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError('Input origin redirected; review upstream rather than following')


def valid(condition, reason):
    if not condition:
        raise ValueError(reason)


def get_spec():
    spec=json.loads((HERE/'cp01_feed.json').read_text())
    rows=spec['inputs']
    valid(set(rows)==set(ORIGINS),'manifest allowlist')
    valid((spec['release_pgp_signer'],spec['release_pgp_primary'])==(SIGNER,PRIMARY),'manifest signer')
    valid(rows[KEYARCH]['sha256']==KEYRING_RECIPE_SHA,'keyring differs from upstream release recipe')
    for n,r in rows.items():
        valid(r['url']==ORIGINS[n]+n,'origin: '+n)
        valid(type(r['bytes'])==int and 0<r['bytes']<=10_000_000 and re.fullmatch('[a-f0-9]{64}',r['sha256']), 'manifest entry: '+n)
    return spec


def materialize(n,r,src,raw):
    if src is None:
        handle=urllib.request.build_opener(RefuseRedirect()).open(r['url'],timeout=60)
    else:
        f=src/n
        if not f.exists() and n in (KERNEL,ROOTFS):
            f=src/({KERNEL:"kernel.bin",ROOTFS:"rootfs.img.gz"}[n])
        valid(not f.is_symlink() and f.is_file(),'missing/unsafe official archive input: '+n)
        handle=f.open('rb')
    with handle:
        b=handle.read(r['bytes']+1)
    valid(len(b)==r['bytes'] and hashlib.sha256(b).hexdigest()==r['sha256'],'byte identity: '+n)
    (raw/n).write_bytes(b)


def run(args,**kw):
    return subprocess.run(list(map(str,args)),check=True,**kw)


def key_bytes(raw,member):
    return run(['tar','-xOf',raw/KEYARCH,KEYDIR+'/'+member],stdout=subprocess.PIPE).stdout


def gpg_check(home,keyring,signature,content):
    p=run(['gpg','--batch','--no-options','--no-auto-key-retrieve','--homedir',home,
          '--no-default-keyring','--keyring',keyring,'--status-fd','1','--verify',signature,content],
          stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
    records=[l.split() for l in p.stdout.splitlines() if l.startswith('[GNUPG:] VALIDSIG ')]
    valid(len(records)==1 and records[0][2]==SIGNER and records[0][-1]==PRIMARY,'unexpected signer: '+signature.name)


def verify_metadata(raw,wd,spec):
    home=wd/'gpg';home.mkdir(mode=0o700)
    keyring=home/'release.gpg'
    run(['gpg','--batch','--no-options','--homedir',home,'--dearmor','--output',keyring],
        input=key_bytes(raw,'gpg/0x1D53D1877742E911.asc'))
    for n in ('sha256sums','packages.adb'):
        gpg_check(home,keyring,raw/(n+'.asc'),raw/n)
    pem=wd/'openwrt-25.12.pem';pem.write_bytes(key_bytes(raw,'apk/openwrt-25.12.pem'))
    sig=wd/'openwrt-25.12.pem.gpg';sig.write_bytes(key_bytes(raw,'apk/openwrt-25.12.pem.gpg'))
    gpg_check(home,keyring,sig,pem)
    valid(hashlib.sha256(pem.read_bytes()).hexdigest()==spec['expected_guest_apk_key_sha256'],'release apk key')
    lines=(raw/'sha256sums').read_text().splitlines()
    for n in (KERNEL,ROOTFS):
        entries=[l.split(' *',1)[0] for l in lines if l.endswith(' *'+n)]
        valid(entries==[spec['inputs'][n]['sha256']],'signed image list: '+n)
    return pem


def native(rootfs,raw,wd,pem,hist):
    valid(hist.is_file() and not hist.is_symlink(),'historical fixture')
    img=wd/'rootfs.img';root=wd/'native';root.mkdir()
    with gzip.open(rootfs,'rb') as src, img.open('xb') as dst:
        shutil.copyfileobj(src,dst)
    files=['/usr/bin/apk','/lib/libc.so','/lib/libgcc_s.so.1','/usr/lib/libz.so.1.3.1',
           '/usr/lib/libmbedcrypto.so.3.6.6','/etc/apk/keys/openwrt-25.12.pem',
           '/etc/apk/arch','/etc/apk/world','/lib/apk/db/installed','/lib/apk/db/scripts.tar.gz']
    for n in files:
        dest=root/n[1:];dest.parent.mkdir(exist_ok=True,parents=True)
        run(['debugfs','-R',f'dump {n} dump-file',img],cwd=wd,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        out=wd/'dump-file'; valid(out.is_file() and out.stat().st_size>0,'missing rootfs member: '+n)
        out.rename(dest)
    (root/'lib/libc.so').chmod(0o700)
    (root/'usr/bin/apk').chmod(0o700)
    for target,link in [('libc.so','lib/ld-musl-x86_64.so.1'),
          ('libmbedcrypto.so.3.6.6','usr/lib/libmbedcrypto.so.16'),('libz.so.1.3.1','usr/lib/libz.so.1')]:
        (root/link).symlink_to(target)
    valid((root/'etc/apk/keys/openwrt-25.12.pem').read_bytes()==pem.read_bytes(),'guest key mismatch')
    return run([sys.executable,'-I',HERE/'verify_cp01_native.py','--root',root,'--inputs',raw,
                '--history',hist],stdout=subprocess.PIPE,text=True).stdout


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True,help='new (not existing) directory')
    parser.add_argument('--source',type=Path,help='optional exact upstream files, offline')
    parser.add_argument('--native',action='store_true',help='validate guest APK installation and negative controls (Linux/x86_64, non-root)')
    parser.add_argument('--historical-index',type=Path)
    opt=parser.parse_args();out=opt.output.absolute()
    valid(not out.exists() and not out.is_symlink(),'refusing to overwrite existing output')
    valid(bool(opt.native)==bool(opt.historical_index),'native mode requires historical-index')
    spec=get_spec()
    with tempfile.TemporaryDirectory(prefix='.cp01-',dir=out.parent) as tmp:
        wd=Path(tmp).resolve();raw=wd/'upstream';raw.mkdir()
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda n: materialize(n,spec['inputs'][n],opt.source,raw),ORIGINS))
        pem=verify_metadata(raw,wd,spec)
        log=native(raw/ROOTFS,raw,wd,pem,opt.historical_index.resolve()) if opt.native else None
        stage=wd/'ready';stage.mkdir()
        for filename,dest in [(KERNEL,'kernel.bin'),(ROOTFS,'rootfs.img.gz')]+[(n,n) for n in ('packages.adb',*APKS)]:
            (raw/filename).rename(stage/dest)
        if log is not None:
            valid(log.rstrip().endswith('NATIVE_PROVENANCE_PASS'),'native receipts incomplete')
            (stage/'native-receipt.jsonl').write_text(log.rsplit('\nNATIVE_PROVENANCE_PASS',1)[0]+'\n')
        # Authentication materials travel with the artifact and support offline revalidation.
        for f in ('sha256sums','sha256sums.asc','packages.adb.asc',KEYARCH):
            (raw/f).rename(stage/f)
        shutil.copyfile(HERE/'cp01_feed.json',stage/'cp01_feed.json')
        stage.rename(out)
    print('CP01_AUTHENTICATED_INPUTS_PASS', 'NATIVE_PROVENANCE_PASS' if opt.native else 'NATIVE_NOT_RUN')


if __name__=='__main__':
    main()
