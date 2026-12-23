#!/usr/bin/env python3
"""Run the reference-only packet lab twice in one disposable, isolated x86 guest."""
import argparse
import ctypes as C
import errno
import gzip
import hashlib
import io
import json
from pathlib import Path
import platform
import os
import stat
import selectors
import shutil
import signal
import subprocess
import tempfile
import time

from cp11b_verify import verify

HERE=Path(__file__).resolve().parent
KERNEL_SHA='e440f082d59550072b1421f10d1a83449c6a4cf356eea5bfa9ac1306978d649b'
ROOTFS_SHA='a1cb366a0af03d0f4afbce90aed9b4db35b07140629eabf7ae21c45dc08eeb23'
KERNEL_SIZE=5686272
ROOTFS_SIZE=7527510
IMAGE_LIMIT=256*1024*1024
LOG_LIMIT=1024*1024


class Blocked(ValueError):
    """Prerequisite unavailable; do not claim a packet test ran."""


def sha(data): return hashlib.sha256(data).hexdigest()


def pinned(path,digest,size):
    try:
        fd=os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW|os.O_CLOEXEC)
        with os.fdopen(fd,'rb') as f:
            if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):raise Blocked('INPUT_NOT_REGULAR')
            data=f.read(size+1)
    except OSError:
        raise Blocked('INPUT_UNAVAILABLE') from None
    if len(data)!=size or sha(data)!=digest:
        raise Blocked('INPUT_DIGEST_MISMATCH')
    return data


def tool(name):
    found=shutil.which(str(name))
    if not found: raise Blocked('TOOL_UNAVAILABLE')
    return Path(found).absolute()


def run_tool(cmd,cwd):
    try:
        return subprocess.run([str(x) for x in cmd],cwd=cwd,check=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,timeout=60,
                              preexec_fn=socket_deny,close_fds=True).stdout
    except (OSError,subprocess.SubprocessError):
        raise Blocked('PREPARATION_TOOL_FAILED') from None


def inject(debugfs,image,file,name,workspace):
    # Private hard-coded /tmp workspace and fixed guest paths; no caller command injection.
    run_tool([debugfs,'-w','-R',f'write {file} {name}',image],workspace)
    run_tool([debugfs,'-w','-R',f'set_inode_field {name} mode 0100755',image],workspace)
    readback=workspace/(file.name+'.readback')
    run_tool([debugfs,'-R',f'dump {name} {readback}',image],workspace)
    if not readback.is_file() or readback.read_bytes()!=file.read_bytes():raise Blocked('GUEST_INJECTION_MISMATCH')


def command(qemu,kernel,image,data=None,bios=None):
    cmd=[str(qemu),'-accel','tcg','-m','256','-smp','1','-kernel',str(kernel),
         '-append','root=/dev/vda rootwait rw console=ttyS0,115200n8 init=/bin/sh -- /cp11-reference3.sh',
         '-drive',f'file={image},format=raw,if=virtio','-snapshot','-display','none','-vga','none',
         '-monitor','none','-serial','stdio','-nic','none','-no-user-config']
    if data: cmd+=['-L',str(data)]
    if bios: cmd+=['-bios',str(bios)]
    for i in range(1,5):
        for j in (1,2):
            cmd+=['-netdev',f'hubport,id=h{i}{j},hubid={i}',
                  '-device',f'virtio-net-pci,netdev=h{i}{j},mac=02:00:00:00:0{i}:0{j}']
    return cmd


def socket_deny():
    """Fail closed before exec if host seccomp cannot forbid nonlocal socket creation."""
    lib=C.CDLL('libseccomp.so.2')
    lib.seccomp_init.argtypes=[C.c_uint32];lib.seccomp_init.restype=C.c_void_p
    lib.seccomp_rule_add.argtypes=[C.c_void_p,C.c_uint32,C.c_int,C.c_uint]
    lib.seccomp_syscall_resolve_name.argtypes=[C.c_char_p];lib.seccomp_syscall_resolve_name.restype=C.c_int
    lib.seccomp_load.argtypes=[C.c_void_p];lib.seccomp_release.argtypes=[C.c_void_p]
    class Cmp(C.Structure):
        _fields_=[('arg',C.c_uint),('op',C.c_uint),('datum_a',C.c_uint64),('datum_b',C.c_uint64)]
    ctx=lib.seccomp_init(0x7fff0000)
    if not ctx: raise OSError('seccomp init')
    try:
        nr=lib.seccomp_syscall_resolve_name(b'socket')
        if nr<0: raise OSError('socket syscall unavailable')
        # Allow only AF_UNIX: QEMU hubports do not require host network sockets.
        if lib.seccomp_rule_add(ctx,0x50000|errno.EPERM,nr,1,Cmp(0,1,1,0))!=0:
            raise OSError('seccomp rule unavailable')
        if lib.seccomp_load(ctx)!=0: raise OSError('seccomp unavailable')
    finally: lib.seccomp_release(ctx)


def boot(cmd,workspace):
    """No inherited host sockets, no external backend, bounded serial output and duration."""
    try:
        child=subprocess.Popen(cmd,cwd=workspace,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT,start_new_session=True,close_fds=True,preexec_fn=socket_deny)
    except (OSError,subprocess.SubprocessError):
        raise Blocked('QEMU_OR_HOST_ISOLATION_UNAVAILABLE') from None
    raw=bytearray(); deadline=time.monotonic()+110
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(child.stdout,selectors.EVENT_READ)
            while time.monotonic()<deadline:
                if not selector.select(0.25):continue
                data=child.stdout.read1(65536)
                if not data:break
                raw.extend(data)
                if len(raw)>LOG_LIMIT:raise ValueError('REFERENCE_SERIAL_LIMIT')
            else:raise ValueError('REFERENCE_GUEST_TIMEOUT')
        if child.wait(timeout=2)!=0:raise ValueError('REFERENCE_QEMU_EXIT')
    finally:
        if child.poll() is None:
            os.killpg(child.pid,signal.SIGKILL);child.wait(timeout=5)
        child.stdout.close()
    return bytes(raw)


def execute(args):
    if platform.system()!='Linux' or platform.machine()!='x86_64':raise Blocked('HOST_REQUIRES_LINUX_X86_64')
    kernel_bytes=pinned(args.kernel,KERNEL_SHA,KERNEL_SIZE)
    root_bytes=pinned(args.rootfs,ROOTFS_SHA,ROOTFS_SIZE)
    qemu,cc,debugfs=(tool(x) for x in (args.qemu,args.cc,args.debugfs))
    with tempfile.TemporaryDirectory(prefix='hg-cp11-reference-',dir='/tmp') as tmp:
        workspace=Path(tmp);kernel=workspace/'kernel.bin';kernel.write_bytes(kernel_bytes)
        image=workspace/'guest.img';total=0
        with gzip.GzipFile(fileobj=io.BytesIO(root_bytes)) as source,image.open('wb') as dest:
            while data:=source.read(1024*1024):
                total+=len(data)
                if total>IMAGE_LIMIT:raise Blocked('ROOTFS_LIMIT')
                dest.write(data)
        c=workspace/'packet-lab.c';c.write_bytes((HERE/'packet-lab.c').read_bytes())
        reference=workspace/'reference.sh';reference.write_bytes((HERE/'reference.sh').read_bytes())
        binary=workspace/'packet-lab'
        run_tool([cc,'-O2','-Wall','-Wextra','-Werror','-static',c,'-o',binary],workspace)
        inject(debugfs,image,binary,'/cp11-packets-v2',workspace)
        inject(debugfs,image,reference,'/cp11-reference3.sh',workspace)
        cmd=command(qemu,kernel,image,args.qemu_data,args.bios)
        logs=[]; receipts=[];image_sha=sha(image.read_bytes())
        for _ in range(2):
            raw=boot(cmd,workspace);logs.append(sha(raw))
            receipts.append(verify(raw.decode('utf-8','replace').replace('\r','')))
            if sha(image.read_bytes())!=image_sha:raise ValueError('REFERENCE_BASE_IMAGE_CHANGED')
        if receipts[0]!=receipts[1]:raise ValueError('REFERENCE_COLD_REPEAT_MISMATCH')
        return {**receipts[0], 'cold_repeat':'PASS','boot_serial_sha256':logs,
                'input_sha256':{'kernel':KERNEL_SHA,'rootfs':ROOTFS_SHA},
                'reference_sha256':{'script':sha(reference.read_bytes()),'source':sha(c.read_bytes()),
                                    'helper':sha(binary.read_bytes()),'private_image':image_sha},
                'entry_sha256':{'qemu':sha(qemu.read_bytes()),'cc':sha(cc.read_bytes()),'debugfs':sha(debugfs.read_bytes()),
                                'runner':sha(Path(__file__).read_bytes()),'verifier':sha((HERE/'cp11b_verify.py').read_bytes())}}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--kernel',type=Path,required=True);p.add_argument('--rootfs',type=Path,required=True)
    p.add_argument('--qemu',default='qemu-system-x86_64');p.add_argument('--cc',default='gcc');p.add_argument('--debugfs',default='debugfs')
    p.add_argument('--qemu-data',type=Path);p.add_argument('--bios',type=Path)
    args=p.parse_args()
    try:
        print(json.dumps(execute(args),sort_keys=True));return 0
    except Blocked as e:
        print(json.dumps(dict(scope='REFERENCE_QEMU_GUEST_NETWORK_NAMESPACES_NOT_CUDY',verdict='BLOCKED',reason=str(e),physical_acceptance='UNKNOWN')));return 70
    except (ValueError,OSError,subprocess.SubprocessError):
        print(json.dumps(dict(scope='REFERENCE_QEMU_GUEST_NETWORK_NAMESPACES_NOT_CUDY',verdict='FAIL',reason='PACKET_LAB_NOT_QUALIFIED',physical_acceptance='UNKNOWN')));return 1


if __name__=='__main__':raise SystemExit(main())
