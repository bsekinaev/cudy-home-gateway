"""CP13b, one disposable all-role configuration file, never a gateway."""
import json
import os
import signal
import unittest

from subscription_fixture import FixtureTransaction


@unittest.skipUnless(os.name == "posix", "private POSIX fixture")
class SubscriptionTransactionFixture(unittest.TestCase):
    def setUp(self):
        self.f = FixtureTransaction()
        self.addCleanup(self.f.close)
        self.stage = self.f.stage()
        self.receipt = self.stage["receipt"]

    def snapshot(self):
        return {p.name: (p.read_bytes(), p.stat().st_ino, p.stat().st_mtime_ns)
                for p in self.f.root.iterdir() if p.is_file()}

    def phase(self):
        return json.loads(self.f.intent.read_bytes())["phase"]

    def interrupted(self, method, point):
        def cut(actual):
            if actual == point:
                os.kill(os.getpid(), signal.SIGKILL)
        pid = os.fork()
        if pid == 0:
            try:
                self.f.cut = cut
                method(self.receipt)
            finally:
                os._exit(99)
        _, status = os.waitpid(pid, 0)
        self.assertTrue(os.WIFSIGNALED(status))
        self.assertEqual(os.WTERMSIG(status), signal.SIGKILL)

    def test_exact_stage_and_one_all_role_commit_then_terminal_replay(self):
        self.assertEqual(self.stage["preview"]["status"], "STAGE_PREVIEW")
        self.assertFalse(self.stage["preview"]["apply_allowed"])
        self.assertFalse(self.f.intent.exists())
        baseline = self.snapshot()
        self.assertEqual(self.f.stage(), self.stage)
        self.assertEqual(self.snapshot(), baseline)
        self.assertEqual(self.f.apply(self.receipt), "APPLIED")
        self.assertEqual(self.phase(), "APPLIED")
        self.assertEqual(self.f.config.read_bytes(), self.f.candidate)
        roles = json.loads(self.f.candidate)["roles"]
        self.assertEqual(roles, {"MAIN": {"active": "relocated0", "backups": ["relocated1"]},
                                 "TORRENT": {"active": "node2", "backups": ["node3"]},
                                 "REDMI": {"active": "node4", "backups": ["node5"]}})
        self.assertEqual(self.f.confirm(self.receipt, self.f.ack()), "COMMITTED")
        terminal = self.snapshot()
        self.assertEqual(self.f.apply(self.receipt), "COMMITTED")
        self.assertEqual(self.f.confirm(self.receipt, self.f.ack()), "COMMITTED")
        self.assertEqual(self.snapshot(), terminal)

    def test_all_authority_fields_and_expiry_are_exact(self):
        baseline = self.snapshot()
        for field in self.receipt:
            with self.subTest(field=field):
                altered = dict(self.receipt, **{field: "different"})
                self.assertEqual(self.f.apply(altered), "HOLD")
                self.assertEqual(self.snapshot(), baseline)
        for kwargs in ({"tick": self.receipt["deadline_tick"]},
                       {"tick": self.receipt["issued_tick"] - 1},
                       {"epoch": "lab_other"}):
            self.assertEqual(self.f.apply(self.receipt, **kwargs), "HOLD")
            self.assertEqual(self.snapshot(), baseline)

    def test_receipt_from_another_fresh_fixture_is_not_authority(self):
        other = FixtureTransaction()
        self.addCleanup(other.close)
        other_receipt = other.stage()["receipt"]
        baseline = self.snapshot()
        self.assertNotEqual(other_receipt["operation_id"], self.receipt["operation_id"])
        self.assertEqual(self.f.apply(other_receipt), "HOLD")
        self.assertEqual(self.snapshot(), baseline)

    def test_cooperating_writer_lock_excludes_apply(self):
        import fcntl
        baseline = self.snapshot()
        with self.f.lock.open("rb") as lock:
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.assertEqual(self.f.apply(self.receipt), "HOLD")
        self.assertEqual(self.snapshot(), baseline)

    def test_ack_requires_all_roles_lan_policy_and_exact_operation_generation(self):
        self.assertEqual(self.f.apply(self.receipt), "APPLIED")
        pending = self.snapshot()
        for field in ("operation_id", "generation", "roles", "lan", "redmi_policy"):
            ack = self.f.ack()
            ack[field] = "UNKNOWN"
            self.assertEqual(self.f.confirm(self.receipt, ack), "HOLD")
            self.assertEqual(self.snapshot(), pending)
        ack = self.f.ack()
        ack["roles"]["REDMI"] = "UNKNOWN"
        self.assertEqual(self.f.confirm(self.receipt, ack), "HOLD")
        ack = self.f.ack()
        ack["redmi_policy"]["dns"] = "UNKNOWN"
        self.assertEqual(self.f.confirm(self.receipt, ack), "HOLD")
        self.assertEqual(self.f.confirm(self.receipt, self.f.ack(),
                         tick=self.receipt["deadline_tick"]), "HOLD")
        self.assertEqual(self.snapshot(), pending)
        self.assertEqual(self.f.confirm(self.receipt, self.f.ack()), "COMMITTED")

    def test_foreign_drift_before_apply_preserved(self):
        self.f.config.write_bytes(b'foreign fixture bytes\n')
        before = self.snapshot()
        self.assertEqual(self.f.apply(self.receipt), "HOLD")
        self.assertEqual(self.snapshot(), before)

    def test_foreign_drift_after_apply_refuses_commit_and_restore(self):
        self.assertEqual(self.f.apply(self.receipt), "APPLIED")
        self.f.config.write_bytes(b'foreign fixture bytes\n')
        before = self.snapshot()
        self.assertEqual(self.f.confirm(self.receipt, self.f.ack()), "HOLD")
        self.assertEqual(self.f.restore(self.receipt), "HOLD")
        self.assertEqual(self.f.apply(self.receipt), "HOLD")
        self.assertEqual(self.snapshot(), before)

    def test_sigkill_after_durable_intent_does_not_repeat(self):
        self.interrupted(self.f.apply, "after_intent")
        self.assertEqual(self.phase(), "APPLYING")
        self.assertEqual(self.f.config.read_bytes(), self.f.before)
        old = self.snapshot()
        self.assertEqual(self.f.apply(self.receipt), "HOLD")
        self.assertEqual(self.f.confirm(self.receipt, self.f.ack()), "HOLD")
        self.assertEqual(self.snapshot(), old)

    def test_sigkill_after_config_replace_no_repeat_then_explicit_restore_bytes(self):
        self.interrupted(self.f.apply, "after_config")
        self.assertEqual(self.phase(), "APPLYING")
        self.assertEqual(self.f.config.read_bytes(), self.f.candidate)
        pending = self.snapshot()
        self.assertEqual(self.f.apply(self.receipt), "HOLD")
        self.assertEqual(self.f.confirm(self.receipt, self.f.ack()), "HOLD")
        self.assertEqual(self.snapshot(), pending)
        self.assertEqual(self.f.restore(self.receipt), "CONFIG_RESTORED_SERVICE_UNCONFIRMED")
        self.assertEqual(self.f.config.read_bytes(), self.f.before)
        self.assertEqual(self.phase(), "CONFIG_RESTORED_SERVICE_UNCONFIRMED")
        terminal = self.snapshot()
        self.assertEqual(self.f.restore(self.receipt), "CONFIG_RESTORED_SERVICE_UNCONFIRMED")
        self.assertEqual(self.f.apply(self.receipt), "CONFIG_RESTORED_SERVICE_UNCONFIRMED")
        self.assertEqual(self.snapshot(), terminal)

    def test_sigkill_during_restore_no_false_terminal_no_repeat(self):
        self.assertEqual(self.f.apply(self.receipt), "APPLIED")
        self.interrupted(self.f.restore, "after_restore_config")
        self.assertEqual(self.f.config.read_bytes(), self.f.before)
        self.assertEqual(self.phase(), "RESTORING")
        pending = self.snapshot()
        self.assertEqual(self.f.restore(self.receipt), "HOLD")
        self.assertEqual(self.f.apply(self.receipt), "HOLD")
        self.assertEqual(self.snapshot(), pending)

    def test_corrupt_intent_refuses_any_retry_or_restore(self):
        self.assertEqual(self.f.apply(self.receipt), "APPLIED")
        self.f.intent.write_bytes(b'{partial')
        pending = self.snapshot()
        self.assertEqual(self.f.apply(self.receipt), "HOLD")
        self.assertEqual(self.f.restore(self.receipt), "HOLD")
        self.assertEqual(self.f.confirm(self.receipt, self.f.ack()), "HOLD")
        self.assertEqual(self.snapshot(), pending)


if __name__ == "__main__":
    unittest.main()
