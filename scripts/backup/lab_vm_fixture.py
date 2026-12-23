"""Generate and admit ONLY public synthetic CP16 VM fixtures. Not a restore CLI."""
import argparse
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import tarfile

from verify import BackupError, inventory, verify

WORKER = b"""#!/bin/sh
[ "$(cat /etc/hg-disposable-vm 2>/dev/null)" = HG_NETWORKLESS_OPENWRT_VM_V1 ] || exit 77
[ "$#" = 0 ] || exit 77
cat /etc/hg-vm-lab/cp16/complete/etc/home-gateway/state/cp16-fixture.json > /tmp/hg-cp16-ready || exit 1
exec /bin/sleep 120
"""
FILES = {
    'etc/config/network': (0o600, b'PUBLIC SYNTHETIC NETWORK NOT FOR SYSTEM\n'),
    'etc/home-gateway/state/notifications.jsonl': (0o600, b'{"fixture":1}\n'),
    'etc/home-gateway/state/incidents.jsonl': (0o600, b'{"fixture":2}\n'),
    'etc/home-gateway/state/notification-dedup.json': (0o600, b'{"fixture":3}\n'),
    'etc/home-gateway/state/actions.json': (0o600, b'{"fixture":4}\n'),
    'etc/home-gateway/state/cp16-fixture.json': (0o600, b'{"fixture":"ready"}\n'),
    'etc/init.d/home-gateway-telegram': (0o755, b'PUBLIC STUB DO NOT EXECUTE\n'),
    'etc/init.d/home-gateway-deploy-recover': (0o755, b'PUBLIC STUB DO NOT EXECUTE\n'),
    'usr/bin/gateway': (0o755, b'PUBLIC STUB DO NOT EXECUTE\n'),
    'usr/lib/home-gateway/cp16-worker.sh': (0o755, WORKER),
    'root/vless-auto.sh': (0o700, b'PUBLIC STUB DO NOT EXECUTE\n'),
}
LINKS = {
    'etc/rc.d/S94home-gateway-deploy-recover': '../init.d/home-gateway-deploy-recover',
    'etc/rc.d/K09home-gateway-deploy-recover': '../init.d/home-gateway-deploy-recover',
    'etc/rc.d/S95home-gateway-telegram': '../init.d/home-gateway-telegram',
    'etc/rc.d/K10home-gateway-telegram': '../init.d/home-gateway-telegram',
    'usr/bin/vtest': '/root/vless-auto.sh',
}
EXPECTED = set(FILES) | set(LINKS)
DIRECTORIES = {str(parent) for rel in EXPECTED for parent in Path(rel).parents
               if str(parent) != '.'}
OUTPUTS = (
    'approved.tar.gz', 'approved.sha256', 'corrupt.tar.gz', 'traversal.tar.gz',
    'different.tar.gz', 'inventory.json', 'files.sha256', 'modes.txt',
    'links.txt', 'tree.txt', 'admission.json',
)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def archive(*, alternate=False, traversal=False):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode='w:', format=tarfile.USTAR_FORMAT) as tar:
        for directory in sorted(DIRECTORIES):
            item = tarfile.TarInfo(directory)
            item.type, item.mode = tarfile.DIRTYPE, 0o750
            item.uid, item.gid = 1234, 5678  # restoring original owner is not permitted
            tar.addfile(item)
        for name, (mode, content) in sorted(FILES.items()):
            if alternate and name == 'etc/config/network':
                content = b'OTHER PUBLIC SYNTHETIC NETWORK\n'
            item = tarfile.TarInfo(name)
            item.mode, item.size = mode, len(content)
            item.uid, item.gid = 1234, 5678
            tar.addfile(item, io.BytesIO(content))
        for name, target in sorted(LINKS.items()):
            item = tarfile.TarInfo(name)
            item.type, item.linkname = tarfile.SYMTYPE, target
            item.uid, item.gid = 1234, 5678
            tar.addfile(item)
        if traversal:
            item = tarfile.TarInfo('../PUBLIC-ESCAPE')
            item.size, item.mode = 4, 0o600
            tar.addfile(item, io.BytesIO(b'test'))
    return gzip.compress(out.getvalue(), mtime=0)


def generate(directory):
    if (directory.is_symlink() or not directory.is_dir() or
            stat.S_IMODE(directory.lstat().st_mode) != 0o700 or any(directory.iterdir())):
        raise ValueError('PRIVATE_EMPTY_FIXTURE_DIRECTORY_REQUIRED')

    def write(name, raw):
        fd = os.open(directory / name, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'wb') as file:
            file.write(raw)

    approved = archive()
    corrupt = approved[:-4]  # gzip trailer incomplete, even with its own known hash
    traversal = archive(traversal=True)
    other = archive(alternate=True)
    write('approved.tar.gz', approved)
    write('corrupt.tar.gz', corrupt)
    write('traversal.tar.gz', traversal)
    write('different.tar.gz', other)
    write('inventory.json', json.dumps(sorted(EXPECTED)).encode())
    expected = inventory(directory / 'inventory.json')
    approved_hash = sha(approved)
    report = verify(directory / 'approved.tar.gz', approved_hash, expected)
    if report['status'] != 'VERIFIED' or report['restore_supported'] or report['transaction_consistent']:
        raise ValueError('BACKUP_FIXTURE_NOT_ADMITTED')
    # The different valid archive has the same inventory but must fail with the
    # approved hash. The corrupt/traversal fixtures fail under their own hashes.
    verify(directory / 'different.tar.gz', sha(other), expected)

    def rejected(name, digest, reason):
        try:
            verify(directory / name, digest, expected)
        except BackupError as error:
            if str(error) == reason:
                return reason
        raise ValueError('BACKUP_NEGATIVE_CONTROL_FAILED')

    receipt = dict(schema_version=1, good='VERIFIED',
                   corrupt=rejected('corrupt.tar.gz', sha(corrupt), 'INVALID_ARCHIVE'),
                   traversal=rejected('traversal.tar.gz', sha(traversal), 'INVALID_ARCHIVE_PATH'),
                   different=rejected('different.tar.gz', approved_hash, 'CHECKSUM_MISMATCH'))
    write('approved.sha256', (approved_hash + '\n').encode())
    write('files.sha256', ''.join(f'{sha(content)}  {name}\n' for name, (_, content) in sorted(FILES.items())).encode())
    modes = sorted([(name, mode) for name, (mode, _) in FILES.items()] +
                   [(directory, 0o750) for directory in DIRECTORIES])
    write('modes.txt', ''.join(f'{mode:o} {name}\n' for name, mode in modes).encode())
    write('links.txt', ''.join(f'{name} {target}\n' for name, target in sorted(LINKS.items())).encode())
    write('tree.txt', ''.join(f'{name}\n' for name in sorted(EXPECTED | DIRECTORIES)).encode())
    write('admission.json', (json.dumps(receipt, sort_keys=True) + '\n').encode())
    return receipt


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    generate(parser.parse_args().output)
