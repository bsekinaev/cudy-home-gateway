"""CP16 static restore rehearsal in a freshly generated private temporary root.

Test-only; does not accept user input, contact a router, execute restored files,
or claim verified runtime compatibility, service boot or production rollback.
"""
import hashlib
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify


# Independently specified expected fixture bytes/modes, not inferred from tar.
FILES = {
    'etc/config/network': (0o600, b'PUBLIC SYNTHETIC network\n'),
    'etc/home-gateway/state/notifications.jsonl': (0o600, b'{"fixture":1}\n'),
    'etc/home-gateway/state/incidents.jsonl': (0o600, b'{"fixture":2}\n'),
    'etc/home-gateway/state/notification-dedup.json': (0o600, b'{"fixture":3}\n'),
    'etc/home-gateway/state/actions.json': (0o600, b'{"fixture":4}\n'),
    'etc/init.d/home-gateway-telegram': (0o755, b'PUBLIC STUB DO NOT EXECUTE\n'),
    'etc/init.d/home-gateway-deploy-recover': (0o755, b'PUBLIC STUB DO NOT EXECUTE\n'),
    'usr/bin/gateway': (0o755, b'PUBLIC STUB DO NOT EXECUTE\n'),
    'root/vless-auto.sh': (0o700, b'PUBLIC STUB DO NOT EXECUTE\n'),
}
# Explicit expected links, independent of verify's allowlist.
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


class BackupRestoreLab(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='hg-synthetic-restore-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source = self.root / 'source'
        self.target = self.root / 'empty-restore'
        self.archive = self.root / 'synthetic.tar.gz'
        self.inventory = self.root / 'synthetic-inventory.json'
        self.inventory.write_text(json.dumps(sorted(EXPECTED)))
        self.inventory.chmod(0o600)
        self.source.mkdir(mode=0o700)
        self.target.mkdir(mode=0o700)
        for directory in sorted(DIRECTORIES, key=lambda x: (x.count('/'), x)):
            path = self.source / directory
            path.mkdir(mode=0o750)
            path.chmod(0o750)
        for rel, (mode, content) in FILES.items():
            path = self.source / rel
            path.write_bytes(content)
            path.chmod(mode)
        for rel, target in LINKS.items():
            (self.source / rel).symlink_to(target)
        self.command = [os.environ.get('HG_TEST_BUSYBOX', 'busybox'), 'tar']
        # The real native BusyBox archive layout is also exercised.
        subprocess.run(self.command + ['-czf', str(self.archive), '-C', str(self.source),
                                      'etc', 'usr', 'root'], check=True, capture_output=True,
                       timeout=10)
        self.archive.chmod(0o600)
        self.original = self.archive.read_bytes()
        self.digest = hashlib.sha256(self.original).hexdigest()

    def restore_generated(self):
        # This is deliberately a test-only routine with fixed paths inside its
        # own freshly created temp directory, no user-facing restore interface.
        self.assertEqual(self.target.parent, self.root)
        st = self.target.lstat()
        if not stat.S_ISDIR(st.st_mode) or stat.S_IMODE(st.st_mode) != 0o700:
            raise verify.BackupError('UNSAFE_LAB_ROOT')
        if list(self.target.iterdir()):
            raise verify.BackupError('NONEMPTY_LAB_ROOT')
        inventory = verify.inventory(self.inventory)
        self.assertEqual(inventory, EXPECTED)
        report = verify.verify(self.archive, self.digest, inventory)
        self.assertEqual(report['status'], 'VERIFIED')
        self.assertFalse(report['restore_supported'])
        self.assertFalse(report['transaction_consistent'])
        # Feed exact validated-hash bytes via stdin, not a second tar pathname.
        raw = self.archive.read_bytes()
        if hashlib.sha256(raw).hexdigest() != self.digest:
            raise verify.BackupError('CHECKSUM_MISMATCH')
        # no overwrite (-k), no restoration of original user/group (-o).
        subprocess.run(self.command + ['-xzko', '-C', str(self.target), '-f', '-'],
                       input=raw, check=True, capture_output=True, timeout=10)

    def verify_restored_tree(self):
        found = set()
        directories = set()
        pending = [self.target]
        # Never follow a symlink, including the approved absolute vtest link.
        while pending:
            parent = pending.pop()
            for item in parent.iterdir():
                rel = item.relative_to(self.target).as_posix()
                st = item.lstat()
                self.assertEqual(st.st_uid, os.geteuid())
                self.assertEqual(st.st_gid, os.getegid())
                if stat.S_ISDIR(st.st_mode):
                    self.assertEqual(stat.S_IMODE(st.st_mode), 0o750)
                    directories.add(rel)
                    pending.append(item)
                elif stat.S_ISLNK(st.st_mode):
                    self.assertEqual(os.readlink(item), LINKS[rel])
                    found.add(rel)
                else:
                    self.assertTrue(stat.S_ISREG(st.st_mode))
                    expected_mode, expected_content = FILES[rel]
                    self.assertEqual(stat.S_IMODE(st.st_mode), expected_mode)
                    self.assertEqual(item.read_bytes(), expected_content)
                    found.add(rel)
        self.assertEqual(directories, DIRECTORIES)
        self.assertEqual(found, EXPECTED)
        self.assertEqual(stat.S_IMODE(self.target.lstat().st_mode), 0o700)

    def test_native_tar_round_trip_restores_exact_public_fixture(self):
        self.restore_generated()
        self.verify_restored_tree()
        self.assertEqual(self.archive.read_bytes(), self.original)
        for rel, (mode, content) in FILES.items():
            path = self.source / rel
            self.assertEqual(path.read_bytes(), content)
            self.assertEqual(stat.S_IMODE(path.lstat().st_mode), mode)

    def test_preexisting_laboratory_output_never_overwritten(self):
        self.restore_generated()
        marker = self.target / 'etc/config/network'
        marker.write_bytes(b'changed after restore')
        with self.assertRaisesRegex(verify.BackupError, 'NONEMPTY_LAB_ROOT'):
            self.restore_generated()
        self.assertEqual(marker.read_bytes(), b'changed after restore')
        self.assertEqual(self.archive.read_bytes(), self.original)

    def test_corrupt_or_different_archive_refuses_before_extraction(self):
        for changed in (self.original[:-1], b'not gzip', self.original + b'foreign'):
            self.archive.write_bytes(changed)
            with self.assertRaisesRegex(verify.BackupError, 'CHECKSUM_MISMATCH'):
                self.restore_generated()
            self.assertEqual(list(self.target.iterdir()), [])
        # Even a correct digest for an intentionally invalid archive does not
        # prove that it is safe for extraction.
        bad = io.BytesIO()
        with tarfile.open(fileobj=bad, mode='w:gz', format=tarfile.USTAR_FORMAT) as tar:
            info = tarfile.TarInfo('../PUBLIC-ESCAPE')
            info.size = 4
            tar.addfile(info, io.BytesIO(b'data'))
        self.archive.write_bytes(bad.getvalue())
        self.digest = hashlib.sha256(bad.getvalue()).hexdigest()
        with self.assertRaisesRegex(verify.BackupError, 'INVALID_ARCHIVE_PATH'):
            self.restore_generated()
        self.assertEqual(list(self.target.iterdir()), [])
        self.assertFalse((self.root / 'PUBLIC-ESCAPE').exists())

    def test_private_destination_symlink_never_followed(self):
        self.target.rmdir()
        self.target.symlink_to(self.source)
        with self.assertRaisesRegex(verify.BackupError, 'UNSAFE_LAB_ROOT'):
            self.restore_generated()
        for rel, (mode, content) in FILES.items():
            path = self.source / rel
            self.assertEqual(stat.S_IMODE(path.lstat().st_mode), mode)
            self.assertEqual(path.read_bytes(), content)
