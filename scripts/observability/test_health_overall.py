"""Overall health contract: permutations of real collector inputs, no network probes."""
import itertools
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


LIBDIR = Path(__file__).resolve().parents[2] / "src/usr/lib/home-gateway"
# Most severe first; this ordering applies to the three core roles only.
PRIORITY = ("DOWN", "DEGRADED", "UNKNOWN", "MAINTENANCE", "OK")
COLLECT = r'''
. "$HG_LIBDIR/health.sh"
# read supplies normalized adapter outputs; do not contact any devices.
hg_status_collect() { :; }
while read -r HG_NETWORK_WAN_STATE HG_DNS_STATE HG_VPN_MAIN_STATE \
              HG_TORRENT_STATE HG_REDMI_STATE HG_ASATA_STATE HG_TAILSCALE_STATE; do
    hg_health_collect || exit 2
    printf '%s %s %s\n' "$HG_OBS_VALID" "$HG_HEALTH_OVERALL_STATE" "$HG_HEALTH_ATTENTION_COUNT"
done
'''


class OverallHealthTests(unittest.TestCase):
    def assert_cases(self, cases):
        cases = list(cases)
        busybox = os.environ.get("HG_TEST_BUSYBOX")
        shell = [busybox, "ash"] if busybox else ["sh"]
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(PATH=os.environ["PATH"], LC_ALL="C", HG_LIBDIR=str(LIBDIR),
                       HG_MONITOR_CONFIG_DIR=tmp, HG_MONITOR_GENERATED_DIR=tmp,
                       HG_ACTION_STATE_DIR=tmp)
            proc = subprocess.run(
                [*shell, "-c", COLLECT], env=env, text=True, capture_output=True,
                input="".join(" ".join(states) + "\n" for states, _ in cases),
                timeout=90, check=True,
            )
        rows = proc.stdout.splitlines()
        self.assertEqual(len(rows), len(cases), proc.stderr)
        for (states, expected), row in zip(cases, rows):
            with self.subTest(states=states):
                attention = sum(state in ("DOWN", "DEGRADED", "UNKNOWN") for state in states)
                self.assertEqual(row, f"true {expected} {attention}")

    def test_all_125_core_combinations(self):
        cases = ((core + ("OK",) * 4, min(core, key=PRIORITY.index))
                 for core in itertools.product(PRIORITY, repeat=3))
        self.assert_cases(cases)

    def test_all_service_roles_against_core_states(self):
        cases = []
        for core, role, service in itertools.product(PRIORITY, range(4), PRIORITY):
            services = ["OK"] * 4
            services[role] = service
            # A confirmed service fault affects OK/maintenance only. Missing
            # service evidence is counted but does not erase the core result.
            expected = core
            if core in ("OK", "MAINTENANCE") and service in ("DOWN", "DEGRADED"):
                expected = "DEGRADED"
            cases.append(((core, "OK", "OK", *services), expected))
        self.assert_cases(cases)


if __name__ == "__main__":
    unittest.main()
