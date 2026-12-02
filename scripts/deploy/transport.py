"""Convert a verified release into the bounded, fixed-path router protocol."""
import argparse
import base64
import hashlib
import io
import ipaddress
from pathlib import Path
import subprocess
import sys
import tarfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'release'))
from verify import verify

PATHS = ['etc/init.d/home-gateway-telegram', 'usr/bin/gateway', 'usr/bin/home-gateway-ci-smoke'] + [
    'usr/lib/home-gateway/' + n for n in (
        'actions.uc', 'asata.sh', 'common.sh', 'dns.sh', 'doctor.sh', 'health.sh', 'incidents.uc',
        'network.sh','notifications.uc', 'redmi.sh', 'selftest.sh', 'status.sh', 'tailscale.sh',
        'telegram-poller.uc', 'telegram.sh', 'torrent.sh', 'vpn.sh')]
MAX_WIRE_FILE = 262144


def encode(archive, commit, digest):
    # Freeze bytes so the file cannot change between verification and encoding.
    import tempfile
    with Path(archive).open('rb') as source:
        raw = source.read(8 * 1024 * 1024 + 1)
    if len(raw) > 8 * 1024 * 1024:
        raise ValueError('Archive too large')
    with tempfile.TemporaryDirectory() as tmp:
        frozen = Path(tmp) / 'release.tar.gz'
        frozen.write_bytes(raw)
        manifest, _ = verify(frozen, commit, digest)
    with tarfile.open(fileobj=io.BytesIO(raw), mode='r:gz') as tar:
        files = {}
        for record in manifest['files']:
            member = tar.getmember('payload/' + record['path'])
            files[record['path']] = (member.mode, tar.extractfile(member).read())
    return encode_files(commit, files)


def encode_files(commit, files):
    """Serialize already authenticated bytes using the installed receiver's inventory."""
    if files.keys() != set(PATHS):
        raise ValueError('Runtime inventory changed; update the trusted receiver first')
    lines = [f'HGDEPLOY2 {commit}\n'.encode()]
    for path in PATHS:
        mode, data = files[path]
        if mode != (0o755 if path in PATHS[:3] else 0o644) or len(data) > MAX_WIRE_FILE:
            raise ValueError('Unsupported file mode/size: ' + path)
        lines.append(f'{mode:04o} {len(data)} {hashlib.sha256(data).hexdigest()}\n'.encode())
        lines.append(base64.b64encode(data) + b'\n')
    request = b''.join(lines) + b'END\n'
    if len(request) > 1048576:
        raise ValueError('Request too large')
    return request


def send_request(operation, request, commit, key, known_hosts, host='100.84.35.92', port=2223):
    ipaddress.ip_address(host)
    if not 1 <= port <= 65535:
        raise ValueError('Invalid port')
    command = operation
    if operation in ('plan', 'apply'):
        command += ' ' + commit + ' ' + hashlib.sha256(request).hexdigest()
    elif operation not in ('status', 'recover', 'rollback'):
        raise ValueError('Invalid deployment operation')
    ssh = ['ssh', '-T', '-p', str(port), '-i', str(key),
           '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'PasswordAuthentication=no',
           '-o', 'StrictHostKeyChecking=yes', '-o', 'UserKnownHostsFile=' + str(known_hosts),
           '-o', 'ConnectTimeout=15', '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=4',
           'root@' + host, command]
    result = subprocess.run(ssh, input=request, timeout=900)
    return result.returncode


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('operation', choices=['plan', 'apply', 'status', 'recover', 'rollback'])
    p.add_argument('--archive', type=Path)
    p.add_argument('--commit')
    p.add_argument('--sha256')
    p.add_argument('--host', default='100.84.35.92')
    p.add_argument('--port', type=int, default=2223)
    p.add_argument('--key', type=Path, required=True)
    p.add_argument('--known-hosts', type=Path, required=True)
    args = p.parse_args()
    request = b''
    if args.operation in ('plan', 'apply'):
        if not all((args.archive, args.commit, args.sha256)):
            p.error('archive, commit and sha256 are required')
        request = encode(args.archive, args.commit, args.sha256)
    return send_request(args.operation, request, args.commit, args.key, args.known_hosts, args.host, args.port)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.TimeoutExpired) as e:
        sys.exit(f'Deployment transport failed: {e}')
