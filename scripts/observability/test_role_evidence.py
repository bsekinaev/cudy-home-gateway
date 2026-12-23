"""CP07 offline stdin/stdout contract. Every observation and identity is synthetic."""
import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[1] / "evidence"
SCRIPT = HERE / "project-lab.uc"
UCODE = os.environ.get("HG_TEST_UCODE", "ucode")
LIB = os.environ.get("HG_TEST_UCODE_LIB")
FIXTURE = HERE / "fixtures" / "main-https-v4.json"


def fixture():
    return json.loads(FIXTURE.read_bytes())


def fact(f):
    return f["health"]["role_evidence"]["facts"][0]


class RoleEvidence(unittest.TestCase):
    def raw(self, payload, *args):
        with tempfile.TemporaryDirectory() as d:
            cmd = [UCODE] + (["-L", LIB] if LIB else []) + [str(SCRIPT), *args]
            p = subprocess.run(cmd, input=payload, cwd=d, capture_output=True, timeout=5)
            self.assertEqual(list(Path(d).iterdir()), [])
            self.assertEqual(p.stderr, b"")
            self.assertEqual(p.stdout.count(b"\n"), 1)
            report = json.loads(p.stdout)
            self.assertEqual(set(report), {"schema_version", "scope", "profile", "capability",
                                          "reason", "gateway_core", "client_acceptance",
                                          "policy_isolation", "delivery", "new_votes",
                                          "actions_allowed"})
            self.assertEqual(report["schema_version"], 1)
            self.assertEqual(report["scope"], "SYNTHETIC_LAB")
            self.assertEqual(report["profile"], "main-https-v4")
            for key in ("gateway_core", "client_acceptance", "policy_isolation", "delivery"):
                self.assertEqual(report[key], "UNKNOWN", key)
            self.assertEqual(report["new_votes"], 0)
            self.assertIs(report["actions_allowed"], False)
            for sentinel in (b"secret", b"canary", b"socks:", b"lab-sample", b"lab-boot"):
                self.assertNotIn(sentinel, p.stdout.lower())
            return p.returncode, report["capability"], report["reason"]

    def check(self, f, status, reason):
        self.assertEqual(self.raw(json.dumps(f).encode()),
                         ({"UNKNOWN": 70, "FAIL": 1, "PASS": 0}[status], status, reason))

    def test_synthetic_confirmation_and_timeout_only_mean_this_capability(self):
        f = fixture()
        self.check(f, "PASS", "RESPONSE_VALID")
        fact(f).update(result="fail", reason="response_timeout")
        self.check(f, "FAIL", "RESPONSE_TIMEOUT")
        for r, why in [("pass", "response_timeout"), ("unknown", "response_valid"),
                       ("fail", "response_valid"), ("fail", "secret-canary")]:
            fact(f).update(result=r, reason=why)
            self.check(f, "UNKNOWN", "RESULT_UNSUPPORTED")

    def test_legacy_presence_is_not_a_source(self):
        f = fixture()
        del f["health"]["role_evidence"]
        self.check(f, "UNKNOWN", "BLOCK_UNSUPPORTED")
        for v in (None, {}, {"schema_version": 2, "facts": []}, {"schema_version": True, "facts": []}):
            f["health"]["role_evidence"] = v
            self.check(f, "UNKNOWN", "BLOCK_UNSUPPORTED")

    def test_exact_freshness_limits_and_clock_budget(self):
        for now, expected in [(102, True), (221, True), (222, False), (223, False)]:
            f = fixture()
            f["now_uptime_s"] = now
            self.check(f, "PASS" if expected else "UNKNOWN", "RESPONSE_VALID" if expected else "EXPIRED")
        for changes in ({"start_uptime_s": 103}, {"end_uptime_s": 201}, {"start_uptime_s": 66},
                        {"expires_uptime_s": 500}, {"expires_uptime_s": 221},
                        {"end_uptime_s": "102"}, {"start_uptime_s": False}):
            f = fixture()
            fact(f).update(changes)
            self.check(f, "UNKNOWN", "INVALID_TIME")
        f = fixture()
        f["previous"] = None
        fact(f)["start_uptime_s"] = 67  # 35 s is admissible, not 36.
        f["before"]["uptime_s"] = 67
        f["path_receipt"]["start_uptime_s"] = 67
        self.check(f, "PASS", "RESPONSE_VALID")

    def test_role_path_and_family_are_not_inferred(self):
        for changes, reason in [
            (dict(role="wan"), "PROFILE_MISMATCH"), (dict(layer="socket"), "PROFILE_MISMATCH"),
            (dict(capability="dns-response"), "PROFILE_MISMATCH"),
            (dict(path="direct"), "PATH_MISMATCH"), (dict(path="socks:torrent"), "PATH_MISMATCH"),
            (dict(path="unknown"), "PATH_MISMATCH"), (dict(family="ipv6"), "FAMILY_MISMATCH"),
        ]:
            with self.subTest(changes=changes):
                f = fixture()
                fact(f).update(changes)
                self.check(f, "UNKNOWN", reason)

    def test_path_needs_separate_receiver_receipt_for_same_sample(self):
        for changes in [dict(receiver="torrent"), dict(family="ipv6"), dict(intended_hits=0),
                        dict(other_hits=1), dict(intended_hits=True),
                        dict(sample_id="lab-sample-old"), dict(context="lab-other"),
                        dict(boot="lab-other"), dict(worker="lab-other"), dict(seq=1)]:
            for outcome, why in [("pass", "response_valid"), ("fail", "response_timeout")]:
                f = fixture()
                fact(f).update(result=outcome, reason=why)
                f["path_receipt"].update(changes)
                self.check(f, "UNKNOWN", "PATH_UNCONFIRMED")
        f = fixture()
        f["path_receipt"] = None
        self.check(f, "UNKNOWN", "PATH_UNCONFIRMED")

    def test_point_in_time_context_and_origin_identity_must_match(self):
        for section in ("before", "after", "fact"):
            for key, val in [("boot", "lab-other"), ("worker", "lab-other"), ("context", "lab-other"),
                             ("seq", 9), ("sample_id", "lab-sample-other")]:
                f = fixture()
                target = fact(f) if section == "fact" else f[section]
                target[key] = val
                self.check(f, "UNKNOWN", "CONTEXT_MISMATCH")

    def test_cache_duplicate_partial_and_incomparable_ledger_never_promote(self):
        for source in ("cache", "live", "owner", "unknown"):
            f = fixture()
            fact(f)["source"] = source
            self.check(f, "UNKNOWN", "SOURCE_UNSUPPORTED")
        for n in (0, 2, True, "1"):
            f = fixture()
            fact(f)["attempts"] = n
            self.check(f, "UNKNOWN", "NOT_SINGLE_ATTEMPT")
        for k, v in [("sample_id", "lab-sample-7"), ("seq", 7), ("seq", 8), ("seq", 4),
                     ("end_uptime_s", 103), ("end_uptime_s", 101), ("boot", "lab-other"),
                     ("worker", "lab-other"), ("context", "lab-other")]:
            f = fixture()
            f["previous"][k] = v
            self.check(f, "UNKNOWN", "HISTORY_UNCONFIRMED")
        for n in (0, 2, 8):
            f = fixture()
            f["health"]["role_evidence"]["facts"] = [copy.deepcopy(fact(f)) for _ in range(n)]
            self.check(f, "UNKNOWN", "FACT_COUNT")
        f = fixture()
        del fact(f)["expires_uptime_s"]
        self.check(f, "UNKNOWN", "FACT_SHAPE")

    def test_cannot_retimestamp_old_fact_or_reuse_receiver_window(self):
        f = fixture()
        fact(f).update(start_uptime_s=110, end_uptime_s=112, expires_uptime_s=232)
        self.check(f, "UNKNOWN", "OBSERVATION_TIME_MISMATCH")
        f["before"]["uptime_s"], f["after"]["uptime_s"] = 110, 112
        self.check(f, "UNKNOWN", "PATH_UNCONFIRMED")

    def test_original_signum_projection_is_byte_identical_with_additive_block(self):
        from scripts.signum.test_projection import frame

        base = frame()
        expanded = copy.deepcopy(base)
        expanded["health"]["role_evidence"] = fixture()["health"]["role_evidence"]
        cmd = [UCODE] + (["-L", LIB] if LIB else []) + [str(HERE.parent / "signum" / "project-health.uc")]
        results = [subprocess.run(cmd, input=json.dumps(f).encode(), capture_output=True, timeout=5)
                   for f in (base, expanded)]
        for p in results:
            self.assertEqual((p.returncode, p.stderr), (0, b""))
            self.assertEqual(json.loads(p.stdout)["observations"]["main"]["status"], "OK")
        self.assertEqual(results[0].stdout, results[1].stdout)

    def test_bounded_wire_and_sanitized_output(self):
        f = fixture()
        f["health"]["role_evidence"]["facts"][0]["secret"] = "canary"
        self.check(f, "UNKNOWN", "FACT_SHAPE")
        for data in (b"", b"[" * 16 + b"]" * 16, b"x" * 65537, b"{}", b'{"a":1,"a":2}',
                     FIXTURE.read_bytes() + b"{}"):
            self.assertEqual(self.raw(data), (70, "UNKNOWN", "FRAME_INVALID"))
        self.assertEqual(self.raw(FIXTURE.read_bytes(), "secret-canary"),
                         (70, "UNKNOWN", "FRAME_INVALID"))
