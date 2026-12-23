"""A configured binding can be absent, unreadable, or outside a stable snapshot."""
import unittest

import test_config_inputs


class ConfigMissingBindingTests(unittest.TestCase):
    def setUp(self):
        self.profile = test_config_inputs.ConfigInputsTests()
        self.profile.setUp()
        self.addCleanup(self.profile.doCleanups)
        self.fixture = self.profile.fixture
        self.section = "passwall2.acl_A2dNs"
        self.binding = self.section + ".node"

    def test_scoped_binding_confirmed_absent_is_invalid(self):
        del self.fixture.data[self.binding]
        report = self.profile.check(1, "INVALID", "INTEGRITY_VIOLATION")
        self.assertEqual(report["checks"]["redmi_binding"], "NODE_NOT_FOUND")
        self.assertTrue(all(v == "PASS" for k, v in report["checks"].items() if k != "redmi_binding"))

    def fail_read(self, rc):
        # Only the selected GET fails; SHOW and all other calls still go to
        # the same local transaction fixture and keep their original result.
        backend = self.fixture.bin / "uci-backend"
        backend.rename(self.fixture.bin / "uci-source")
        self.fixture.stub("uci-backend", f'''import os, sys
from pathlib import Path
if sys.argv[1:] == ["-q", "get", {self.binding!r}]: sys.exit({rc})
source = str(Path(__file__).with_name("uci-source"))
os.execv(source, [source] + sys.argv[1:])
''')

    def test_failed_get_but_key_in_snapshot_stays_unknown(self):
        self.fail_read(1)
        report = self.profile.check(70, "UNKNOWN", "INCOMPLETE_CHECKS")
        self.assertEqual(report["checks"]["redmi_binding"], "OBSERVATION_INVALID")

    def test_unavailable_read_is_not_a_proved_absence(self):
        del self.fixture.data[self.binding]
        self.fail_read(2)
        report = self.profile.check(70, "UNKNOWN", "INCOMPLETE_CHECKS")
        self.assertEqual(report["checks"]["redmi_binding"], "OBSERVATION_INVALID")

    def test_absence_outside_a_stable_profile_is_not_a_binding_verdict(self):
        del self.fixture.data[self.binding]
        for options,reason in (({"pending": "fixture_edit"}, "UNCOMMITTED_CONFIG"),
                               ({"drift": True}, "CONFIG_DRIFT")):
            with self.subTest(reason=reason):
                self.fixture.options = options
                self.assertEqual(self.profile.check(70, "UNKNOWN", reason)["checks"], {})
        self.fixture.options = {}
        self.fixture.check(70, "UNKNOWN", "redmi_binding", "OBSERVATION_INVALID")
        for key in list(self.fixture.data):
            if key == self.section or key.startswith(self.section + "."):
                del self.fixture.data[key]
        report = self.profile.check(70, "UNKNOWN", "INCOMPLETE_CHECKS")
        self.assertEqual(report["checks"]["redmi_binding"], "OBSERVATION_INVALID")
