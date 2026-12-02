import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import project


class CompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.busybox = os.environ.get("BUSYBOX", "busybox")
        self.source = os.environ.get("PASSWALL_VENDOR_SOURCE")
        self.fragment = project.FRAGMENT.read_bytes()
        if self.source:
            patched = project.render(Path(self.source).read_bytes())
            self.fragment = patched[patched.index(project.START):patched.index(project.END)]

    def sweep(self, nodes, current="A", primary="A", healthy="", proxy="1", restore="0",
              fail_switch=False):
        # Only builtins and the shell functions below are reachable. Never source
        # vendor utils, run its start loop, open a socket, or launch a service.
        harness = b"""
flag=1
main_node=$PRIMARY
restore_switch=$RESTORE
id=fixture
APP_FILE=fixture_switch
test_proxy() { printf '%s\\n' "$PROXY"; }
get_cache_var() { printf '%s\\n' "$CURRENT"; }
config_n_get() { :; }
test_node() { printf 'probe %s\\n' "$1"; [ "$1" = "$HEALTHY" ]; }
check_process() { :; }
i18n() { :; }
log_i18n() { :; }
fixture_switch() {
    printf 'switch %s\\n' "$3"
    [ "$FAIL_SWITCH" = 0 ]
}
test_auto_switch "$NODES"
"""
        env = dict(PATH="/nonexistent", NODES=nodes, CURRENT=current, PRIMARY=primary,
                   HEALTHY=healthy, PROXY=proxy, RESTORE=restore,
                   FAIL_SWITCH=str(int(fail_switch)), LC_ALL="C")
        exe = shutil.which(self.busybox)
        self.assertIsNotNone(exe, "Set BUSYBOX to a BusyBox binary with ash")
        result = subprocess.run([exe, "ash"], input=self.fragment + harness,
                                env=env, capture_output=True, timeout=4)
        self.assertEqual(result.stderr, b"")
        return result.returncode, result.stdout.decode().splitlines()

    def test_rejects_other_vendor_bytes(self):
        with self.assertRaises(ValueError):
            project.render(b"#!/bin/sh\nexit 0\n")

    def test_boundaries_and_ash_syntax_on_supplied_vendor(self):
        if not self.source:
            self.skipTest("set PASSWALL_VENDOR_SOURCE to test exact vendor bytes")
        original = Path(self.source).read_bytes()
        patched = project.render(original)
        self.assertEqual(hashlib.sha256(original).hexdigest(), project.ORIGINAL_SHA256)
        self.assertEqual(hashlib.sha256(patched).hexdigest(), project.PROJECTED_SHA256)
        self.assertEqual(original.split(project.START, 1)[0], patched.split(project.START, 1)[0])
        self.assertEqual(original.split(project.END, 1)[1], patched.split(project.END, 1)[1])
        subprocess.run([self.busybox, "ash", "-n"], input=patched, check=True, timeout=4)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "projected.sh"
            project.write_projection(Path(self.source), path)
            self.assertEqual(path.read_bytes(), patched)
            with self.assertRaises(FileExistsError):
                project.write_projection(Path(self.source), path)
            self.assertEqual(path.read_bytes(), patched)

    def test_original_start_releases_lock_and_waits_after_failed_sweep(self):
        if not self.source:
            self.skipTest("set PASSWALL_VENDOR_SOURCE to exercise the vendor scheduler")
        projected = project.render(Path(self.source).read_bytes())
        scheduler = projected[projected.index(project.END):].removesuffix(b"start $@\n")
        self.assertTrue(scheduler.rstrip().endswith(b"}"))
        fixture = b"""
flag=0
APP_FILE=forbidden_switch
CONFIG=fixture
LOCK_PATH=.
config_n_get() {
    case "$2" in
        node) printf 'A\\n' ;;
        autoswitch_restore_switch) printf '1\\n' ;;
        *) printf '%s\\n' "$3" ;;
    esac
}
lua_api() { printf 'B C C\\n'; }
wc() { local input; read -r input; set -- $input; printf '%s\\n' "$#"; }
check_process() { :; }
get_cache_var() { printf 'A\\n'; }
test_proxy() { printf '1\\n'; }
test_node() { printf 'probe %s\\n' "$1"; return 1; }
log_i18n() { :; }
touch() { printf 'lock\\n'; }
rm() { printf 'unlock\\n'; }
sleep() { printf 'sleep %s\\n' "$1"; exit 0; }
start fixture
"""
        with tempfile.TemporaryDirectory() as isolated:
            run = subprocess.run([self.busybox, "ash"], input=self.fragment + scheduler + fixture,
                                 env=dict(PATH="/nonexistent", LC_ALL="C"), cwd=isolated,
                                 capture_output=True, timeout=4)
        self.assertEqual(run.stderr, b"")
        self.assertEqual(run.returncode, 0)
        self.assertEqual(run.stdout.splitlines(),
                         [b"lock", b"probe B", b"probe C", b"unlock", b"sleep 30"])

    def test_all_down_visits_each_noncurrent_once_and_stops(self):
        self.assertEqual(self.sweep("A B B C A C"), (1, ["probe B", "probe C"]))

    def test_order_rotates_after_current_and_wraps(self):
        self.assertEqual(self.sweep("A B C D", current="C", healthy="B"),
                         (0, ["probe D", "probe A", "probe B", "switch new_node=B"]))

    def test_current_healthy_and_wan_down_do_not_visit_backups(self):
        self.assertEqual(self.sweep("B C", proxy="0"), (0, []))
        self.assertEqual(self.sweep("B C", proxy="2", restore="1", current="C"), (2, []))

    def test_restore_primary_once_even_when_listed_and_failed(self):
        self.assertEqual(self.sweep("A B C", current="B", restore="1", healthy="C"),
                         (0, ["probe A", "probe C", "switch new_node=C"]))

    def test_restore_primary_from_healthy_backup(self):
        self.assertEqual(self.sweep("A B C", current="B", restore="1", proxy="0", healthy="A"),
                         (0, ["probe A", "switch new_node=A"]))

    def test_single_backup_retains_primary_fallback(self):
        self.assertEqual(self.sweep("B", current="B", healthy="A"),
                         (0, ["probe A", "switch new_node=A"]))

    def test_stop_on_switch_error(self):
        self.assertEqual(self.sweep("B C", healthy="B", fail_switch=True),
                         (1, ["probe B", "switch new_node=B"]))

    def test_invalid_overlong_or_oversized_inputs_skip_candidate_helpers(self):
        for nodes in ["B *", "B ..", "B " + "X" * 65, " ".join("N"+str(i) for i in range(33))]:
            with self.subTest(nodes=nodes):
                self.assertEqual(self.sweep(nodes), (1, []))
        self.assertEqual(self.sweep("B C", current="../invalid"), (1, []))

    def test_missing_runtime_node_and_empty_candidate_set(self):
        self.assertEqual(self.sweep("B", current=""), (1, []))
        self.assertEqual(self.sweep("A A"), (1, []))


if __name__ == "__main__":
    unittest.main()
