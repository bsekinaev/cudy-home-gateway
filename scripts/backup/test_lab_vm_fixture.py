"""Public CP16 fixture generation, verifier admission and deterministic payload."""
from pathlib import Path
import tempfile
import unittest

import lab_vm_fixture


class LabVmFixtureTests(unittest.TestCase):
    def test_exact_good_fixture_and_three_negative_controls(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            first = root / 'first'
            second = root / 'second'
            first.mkdir(mode=0o700)
            second.mkdir(mode=0o700)
            report = lab_vm_fixture.generate(first)
            self.assertEqual(report, {
                'schema_version': 1, 'good': 'VERIFIED',
                'corrupt': 'INVALID_ARCHIVE', 'traversal': 'INVALID_ARCHIVE_PATH',
                'different': 'CHECKSUM_MISMATCH',
            })
            self.assertEqual(lab_vm_fixture.generate(second), report)
            self.assertEqual(set(p.name for p in first.iterdir()), set(lab_vm_fixture.OUTPUTS))
            for name in lab_vm_fixture.OUTPUTS:
                self.assertEqual((first / name).read_bytes(), (second / name).read_bytes())
                self.assertEqual((first / name).stat().st_mode & 0o777, 0o600)
            self.assertEqual((first / 'approved.sha256').read_text().strip(),
                             lab_vm_fixture.sha((first / 'approved.tar.gz').read_bytes()))

    def test_nonempty_output_is_never_reused(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            marker = root / 'approved.tar.gz'
            marker.write_bytes(b'foreign fixture')
            with self.assertRaises(ValueError):
                lab_vm_fixture.generate(root)
            self.assertEqual(marker.read_bytes(), b'foreign fixture')
            self.assertEqual(list(root.iterdir()), [marker])
