"""Contract tests for the CI-only historical runner; no guest success is fabricated."""
import hashlib
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

import run_historical_lab as lab

REPO = Path(__file__).resolve().parents[2]
CASES = {
    'owner-monitor': ('1fc822c3bddc1021a1d641c7d7cce71fab7332b8', 66,
                      '3fb1e67ddf46ecb9062436080ab723a1f82d03b5f19de79e7cdb37d03b4a62ee'),
    'owner-wan': ('a277d07486ae10844aa76f10dac39f60d4b1d1d7', 67,
                  'f8ddec37c6274eed136b98195b820727e30c21d1132eedfd131dba31f5722304'),
}


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args]).strip()


class HistoricalLabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = Path(cls.tmp.name)
        cls.product = cls.root / 'product'
        subprocess.run(['git', 'clone', '-q', '--shared', '--no-checkout', str(REPO),
                        str(cls.product)], check=True)
        cls.candidate = git(REPO, 'rev-parse', 'HEAD').decode()

    def load(self, scenario):
        sha = CASES[scenario][0]
        git(self.product, 'checkout', '-q', '--detach', sha)
        return lab.load_runner(REPO, self.candidate, self.product, scenario, sha)

    def test_exact_profiles_and_unchanged_guest_checks(self):
        for scenario, (sha, count, profile_sha) in CASES.items():
            with self.subTest(scenario=scenario):
                runner, evidence = self.load(scenario)
                source = runner.git('show', sha + ':scripts/openwrt/guest-owner-series.sh')
                guest = runner.series_guest(source, scenario)
                names = re.findall(rb'^\s*check ([a-z0-9_]+) ', guest, re.M)
                self.assertEqual(len(names), count)
                self.assertEqual(len(set(names)), count)
                self.assertEqual(hashlib.sha256(guest).hexdigest(), profile_sha)
                self.assertIn(b'apk --repositories-file /opt/hg-vm-lab/packages/repositories --no-network add', guest)
                self.assertEqual(runner.ROOT, self.product)
                self.assertEqual(evidence['product_commit'], sha)
                self.assertEqual(evidence['input_policy_commit'], self.candidate)
                self.assertFalse(git(self.product, 'status', '--porcelain'))
                with self.assertRaisesRegex(ValueError, 'NO_SINGLE_COMPLETION'):
                    runner.parse_result('', set(names))

    def test_reject_wrong_or_dirty_historical_product(self):
        self.load('owner-monitor')
        with self.assertRaisesRegex(ValueError, 'HISTORICAL_IDENTITY'):
            lab.load_runner(REPO, self.candidate, self.product, 'owner-wan', CASES['owner-monitor'][0])
        with self.assertRaisesRegex(ValueError, 'HISTORICAL_IDENTITY'):
            lab.load_runner(REPO, self.candidate, self.product, 'owner-wan', CASES['owner-wan'][0])
        dirty = self.product / 'untracked.txt'
        dirty.touch()
        try:
            with self.assertRaisesRegex(ValueError, 'SOURCE_DIRTY'):
                lab.load_runner(REPO, self.candidate, self.product, 'owner-monitor', CASES['owner-monitor'][0])
        finally:
            dirty.unlink()

    def test_candidate_pin_source_is_exact_and_data_only(self):
        self.load('owner-monitor')
        with self.assertRaisesRegex(ValueError, 'CANDIDATE_IDENTITY'):
            lab.load_runner(REPO, 'HEAD', self.product, 'owner-monitor', CASES['owner-monitor'][0])
        for invalid in [b'PACKAGE_SHA = {}', b'PACKAGE_SHA = {**{}}',
                        b'PACKAGE_SHA = fake()', b'PACKAGE_SHA = {}; PACKAGE_SHA = {}']:
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, 'PACKAGE_POLICY'):
                lab.package_policy(invalid)

    def test_absent_or_wrong_package_is_not_a_pass(self):
        runner, _ = self.load('owner-wan')
        path = self.root / 'wrong.apk'
        path.write_bytes(b'wrong')
        with self.assertRaisesRegex(ValueError, 'PACKAGE_SHA256'):
            runner.validated_input(path, runner.PACKAGE_SHA['coreutils-9.9-r2.apk'], 'PACKAGE_SHA256')

    def test_new_fixture_policy_binds_to_candidate_not_product(self):
        scenario = 'owner-monitor'
        sha = CASES[scenario][0]
        runner, _ = self.load(scenario)
        new_pins = dict(runner.PACKAGE_SHA)
        new_pins['packages.adb'] = hashlib.sha256(b'isolated policy fixture, not an APK or index').hexdigest()
        with tempfile.TemporaryDirectory() as tmp:
            candidate = Path(tmp)
            git(candidate, 'init', '-q')
            path = candidate / 'scripts/openwrt/run_vm.py'
            path.parent.mkdir(parents=True)
            path.write_text('PACKAGE_SHA = ' + repr(new_pins))
            git(candidate, 'add', '.')
            git(candidate, '-c', 'user.name=CI fixture', '-c', 'user.email=fixture@example.invalid',
                'commit', '-qm', 'Inert test policy; never install')
            ref = git(candidate, 'rev-parse', 'HEAD').decode()
            path.write_text('raise RuntimeError("dirty worktree data must not be used")')
            selected, evidence = lab.load_runner(candidate, ref, self.product, scenario, sha)
            self.assertEqual(selected.PACKAGE_SHA, new_pins)
            self.assertNotEqual(selected.PACKAGE_SHA, runner.PACKAGE_SHA)
            self.assertEqual(evidence['input_policy_commit'], ref)
            self.assertEqual(selected.KERNEL_SHA, runner.KERNEL_SHA)
            self.assertEqual(selected.ROOTFS_SHA, runner.ROOTFS_SHA)


if __name__ == '__main__':
    unittest.main()
