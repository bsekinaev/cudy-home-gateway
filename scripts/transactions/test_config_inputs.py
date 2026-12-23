"""Offline regression: an explicitly named configuration scope cannot pass on absent inputs."""
import json
import os
from pathlib import Path
import unittest

import test_config_check as legacy


PROFILE = "cudy-tr3000-policy-v1"
PACKAGES = ("network", "passwall2", "dhcp", "firewall")


class ConfigInputsTests(unittest.TestCase):
    def setUp(self):
        # Use the same CLI harness as the legacy six-check contract.
        self.fixture = legacy.ConfigCheckTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.base / "config"
        self.root.mkdir()
        self.fixture.env["HG_MONITOR_CONFIG_DIR"] = str(self.root)
        # Modern mode pins UCI reads to the same config directory as the file
        # gate; the legacy mode retains the default UCI invocation.
        uci = self.fixture.bin / "uci"
        uci.rename(uci.with_name("uci-backend"))
        self.fixture.stub("uci", r'''import os, sys
from pathlib import Path
args = sys.argv[1:]
if args[:1] == ["-c"]:
    if args[1] != os.environ["HG_MONITOR_CONFIG_DIR"]: sys.exit(98)
    (Path(os.environ["HG_CONFIG_TEST_BASE"]) / "scoped-uci").touch()
    args = args[2:]
backend = str(Path(__file__).with_name("uci-backend"))
os.execv(backend, [backend] + args)
''')
        for package in PACKAGES:
            (self.root / package).write_text("config test 'input_canary_private'\n")

    def check(self, rc, state, reason, profile=PROFILE):
        result = self.fixture.run_check("--profile", profile, "--json")
        self.assertEqual(result.returncode, rc, result.stdout + result.stderr)
        self.assertNotIn("input_canary_private", result.stdout + result.stderr)
        doc = json.loads(result.stdout)
        self.assertEqual((doc["state"], doc["reason"]), (state, reason))
        self.assertFalse(doc["changes_applied"])
        self.assertTrue(doc["observation_only"])
        self.assertEqual(doc["observation_valid"], state != "UNKNOWN")
        return doc

    def test_explicit_profile_retains_six_checks_without_generated_files(self):
        doc = self.check(0, "OK", "CHECKS_PASSED")
        self.assertTrue((self.fixture.base / "scoped-uci").is_file())
        self.assertEqual(len(doc["checks"]), 6)
        self.assertEqual(set(doc["checks"].values()), {"PASS"})

    def test_each_required_missing_is_unknown_before_any_probe(self):
        for package in PACKAGES:
            with self.subTest(package=package):
                file = self.root / package
                saved = file.read_bytes()
                file.unlink()
                doc = self.check(70, "UNKNOWN", "REQUIRED_INPUT_MISSING")
                self.assertEqual(doc["checks"], {})
                self.assertFalse((self.fixture.base / "calls").exists())
                file.write_bytes(saved)

    def test_unknown_profile_never_falls_back_to_default(self):
        for profile in ("unrecognised", ""):
            with self.subTest(profile=profile):
                self.check(70, "UNKNOWN", "UNSUPPORTED_PROFILE", profile=profile)
                self.assertFalse((self.fixture.base / "calls").exists())

    def test_rejects_stable_symlink_and_non_regular_file(self):
        package = self.root / "dhcp"
        package.unlink()
        package.symlink_to(self.root / "network")
        self.check(70, "UNKNOWN", "REQUIRED_INPUT_UNAVAILABLE")
        package.unlink()
        package.mkdir()
        self.check(70, "UNKNOWN", "REQUIRED_INPUT_UNAVAILABLE")

    def test_rejects_empty_oversized_and_unavailable_source_directory(self):
        package = self.root / "dhcp"
        package.write_bytes(b"")
        self.check(70, "UNKNOWN", "REQUIRED_INPUT_UNAVAILABLE")
        with package.open("wb") as stream:
            stream.truncate((1 << 20) + 1)
        self.check(70, "UNKNOWN", "REQUIRED_INPUT_UNAVAILABLE")
        self.fixture.env["HG_MONITOR_CONFIG_DIR"] = str(self.root / "not-a-directory")
        self.check(70, "UNKNOWN", "REQUIRED_INPUT_UNAVAILABLE")

    def test_explicit_scope_preserves_invalid_uci_outcome(self):
        self.fixture.data["passwall2.socks_P8ART.node"] = "examplenode"
        doc = self.check(1, "INVALID", "INTEGRITY_VIOLATION")
        self.assertEqual(doc["checks"]["main_binding"], "PLACEHOLDER_NODE")

    def test_usage_and_human_output(self):
        for args in (("--profile",), ("--profile", PROFILE, "--bad"), ("--json", "extra")):
            with self.subTest(args=args):
                self.assertEqual(self.fixture.run_check(*args).returncode, 2)
        (self.root / "firewall").unlink()
        out = self.fixture.run_check("--profile", PROFILE)
        self.assertEqual(out.returncode, 70)
        self.assertEqual(out.stdout.strip(), "config-check: UNKNOWN (REQUIRED_INPUT_MISSING)")

    def test_exact_limit_is_accepted_and_each_input_read_is_capped(self):
        with (self.root / "dhcp").open("wb") as stream:
            stream.truncate(1 << 20)
        head = self.fixture.bin / "head"
        head.write_text("""#!/bin/sh
case "$(readlink /proc/self/fd/0)" in
    "$HG_MONITOR_CONFIG_DIR"/*)
        [ "$#" = 2 ] && [ "$1" = -c ] && [ "$2" = 1048577 ] || exit 98
        printf 'bounded\\n' >> "$HG_CONFIG_TEST_BASE/input-reads";;
esac
exec busybox head "$@"
""")
        head.chmod(0o755)
        self.check(0, "OK", "CHECKS_PASSED")
        trace = self.fixture.base / "input-reads"
        self.assertTrue(trace.is_file(), "configuration inputs were not read through the cap")
        self.assertEqual(trace.read_text().splitlines(), ["bounded"] * (2 * len(PACKAGES)))

    def test_size_changed_across_checksum_is_unavailable(self):
        # Simulate concurrent growth during the per-file read, without
        # maintaining two independent 1 MiB artifacts on disk.
        stat = self.fixture.bin / "stat"
        stat.write_text("""#!/bin/sh
if [ "$3" = "$HG_MONITOR_CONFIG_DIR/network" ]; then
    marker="$HG_CONFIG_TEST_BASE/stat-once"
    if [ -e "$marker" ]; then printf '10\\n'; exit 0; fi
    : > "$marker"
fi
exec busybox stat "$@"
""")
        stat.chmod(0o755)
        self.check(70, "UNKNOWN", "REQUIRED_INPUT_UNAVAILABLE")

    def test_post_stat_failure_is_not_masked_by_matching_output(self):
        stat = self.fixture.bin / "stat"
        stat.write_text("""#!/bin/sh
if [ "$3" = "$HG_MONITOR_CONFIG_DIR/network" ]; then
    marker="$HG_CONFIG_TEST_BASE/stat-once"
    if [ -e "$marker" ] && [ ! -e "$marker.failed" ]; then
        : > "$marker.failed"; busybox stat "$@"; exit 1
    fi
    : > "$marker"
fi
exec busybox stat "$@"
""")
        stat.chmod(0o755)
        self.check(70, "UNKNOWN", "REQUIRED_INPUT_UNAVAILABLE")

    def test_effective_user_cannot_read_required_input(self):
        file = self.root / "firewall"
        file.chmod(0)
        try:
            if os.access(file, os.R_OK, effective_ids=True):
                self.skipTest("effective user bypasses mode-000 permission")
            self.check(70, "UNKNOWN", "REQUIRED_INPUT_UNAVAILABLE")
        finally:
            file.chmod(0o600)

    def test_file_reader_error_is_unknown(self):
        self.fixture.stub("sha256sum", "import sys; sys.exit(1)")
        self.check(70, "UNKNOWN", "REQUIRED_INPUT_UNAVAILABLE")

    def test_change_during_existing_role_checks_discards_result(self):
        nft = self.fixture.bin / "nft"
        nft.write_text(nft.read_text() + "\n(Path(os.environ['HG_MONITOR_CONFIG_DIR']) / 'firewall').write_text('changed')\n")
        doc = self.check(70, "UNKNOWN", "CONFIG_DRIFT")
        self.assertEqual(doc["checks"], {})

    def test_default_does_not_assert_file_input_completeness(self):
        for package in PACKAGES:
            (self.root / package).unlink()
        doc = self.fixture.check(0, "OK")
        self.assertEqual(len(doc["checks"]), 6)


if __name__ == "__main__":
    unittest.main()
