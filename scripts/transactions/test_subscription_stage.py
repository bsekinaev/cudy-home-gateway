"""CP12: real ucode process, synthetic input only, no UCI or subscription fetch."""
import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]
CLI = SCRIPTS / "subscription" / "stage-preview.uc"
SNAPSHOT = SCRIPTS / "registry" / "fixtures" / "v1-role-refresh.json"


def frame():
    registry = json.loads(SNAPSHOT.read_text())
    return {
        "schema_version": 1, "mode": "synthetic", "clock_epoch": "lab_a",
        "now_tick": 159, "last_stage_sequence": 3,
        "request": {
            "operation": "STAGE_ONLY", "source": "src_fixture",
            "sequence": 4, "clock_epoch": "lab_a", "issued_tick": 100,
            "baseline_generation": registry["baseline_generation"],
            "baseline_roles": copy.deepcopy(registry["roles"]),
        },
        "registry": registry,
    }


class StagePreview(unittest.TestCase):
    def invoke(self, data, args=()):
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        command = [os.environ.get("HG_TEST_UCODE", "ucode")]
        if lib := os.environ.get("HG_TEST_UCODE_LIB"):
            command += ["-L", lib]
        with tempfile.TemporaryDirectory() as d:
            proc = subprocess.run(command + ["--", str(CLI), *args], input=raw,
                                  capture_output=True, timeout=5, cwd=d)
            self.assertEqual(list(Path(d).iterdir()), [])
        self.assertEqual(proc.stderr, b"")
        self.assertEqual(proc.stdout.count(b"\n"), 1)
        return proc.returncode, json.loads(proc.stdout)

    def rejected(self, frame, reason, args=()):
        self.assertEqual(self.invoke(frame, args), (70, dict(
            schema_version=1, status="REVIEW", reason=reason,
            roles=[], apply_allowed=False)))

    def test_exact_role_only_preview_never_authorizes_apply(self):
        f = frame()
        roles = [dict(role="MAIN", active="REBIND", backups_changed=1),
                 dict(role="TORRENT", active="KEEP", backups_changed=0),
                 dict(role="REDMI", active="KEEP", backups_changed=0)]
        self.assertEqual(self.invoke(f), (0, dict(schema_version=1, status="STAGE_PREVIEW",
                                                   reason="ROLE_MATCH", roles=roles,
                                                   apply_allowed=False)))
        f["registry"]["staged"].reverse()
        for row in f["registry"]["staged"]:
            row["label"] = "PRIVATE CANARY"
        self.assertEqual(self.invoke(f)[1]["roles"], roles)

    def test_invalid_operation_mode_shape_or_extra_args_do_not_stage(self):
        for change in (lambda f: f["request"].update(operation="APPLY"),
                       lambda f: f.update(mode="live"),
                       lambda f: f["request"].update(approved=True),
                       lambda f: f.update(last_stage_sequence=True),
                       lambda f: f["request"].update(sequence="4"),
                       lambda f: f.update(clock_epoch=""),
                       lambda f: f.update(registry=None)):
            f = frame()
            change(f)
            self.rejected(f, "INVALID_REQUEST")
        self.rejected(frame(), "INVALID_REQUEST", ["--apply"])

    def test_age_epoch_and_sequence_boundaries(self):
        for key, value, reason in [
            ("now_tick", 160, "STALE_REQUEST"), ("now_tick", 99, "STALE_REQUEST"),
            ("clock_epoch", "lab_b", "STALE_REQUEST"),
            ("last_stage_sequence", 4, "SEQUENCE_CONFLICT"),
            ("last_stage_sequence", 5, "SEQUENCE_CONFLICT"),
            ("last_stage_sequence", 1, "SEQUENCE_CONFLICT"),
        ]:
            with self.subTest(key=key, value=value):
                f = frame()
                f[key] = value
                self.rejected(f, reason)
        f = frame()
        f["now_tick"] = 100
        self.assertEqual(self.invoke(f)[0], 0)

    def test_different_baseline_at_same_generation_is_not_the_requested_snapshot(self):
        f = frame()
        f["registry"]["roles"][1]["active"]["locator"] = "private_prior"
        self.rejected(f, "BASELINE_CHANGED")
        f = frame()
        f["request"]["baseline_generation"] += 1
        self.rejected(f, "BASELINE_CHANGED")
        f = frame()
        f["registry"]["observed_generation"] += 1
        self.rejected(f, "EXTERNAL_DRIFT")

    def test_usable_looking_partial_or_wrong_pool_is_never_returned(self):
        cases = [
            (lambda r: r["staged"].clear(), "UNMATCHED_RETEST"),
            (lambda r: r["staged"].pop(0), "UNMATCHED_RETEST"),
            (lambda r: r["staged"].pop(-2), "UNMATCHED_RETEST"),
            (lambda r: r["staged"].pop(-1), "UNMATCHED_RETEST"),
            (lambda r: r["staged"][-1].update(state="revoked"), "INELIGIBLE"),
            (lambda r: r["staged"][-1].update(role="REDMI"), "WRONG_ROLE"),
            (lambda r: r["staged"][-1].update(locator="ExampleNode"), "PLACEHOLDER"),
            (lambda r: r["staged"].append(copy.deepcopy(r["staged"][0])), "AMBIGUOUS"),
        ]
        for change, reason in cases:
            with self.subTest(reason=reason):
                f = frame()
                change(f["registry"])
                self.rejected(f, reason)

    def test_out_of_scope_source_even_on_an_otherwise_unused_staged_row(self):
        f = frame()
        f["request"]["source"] = "src_other"
        self.rejected(f, "SOURCE_MISMATCH")
        f = frame()
        extra = copy.deepcopy(f["registry"]["staged"][0])
        extra["identity"]["source"] = "src_other"
        extra["locator"] = "unused_private"
        f["registry"]["staged"].append(extra)
        self.rejected(f, "SOURCE_MISMATCH")

    def test_bounded_wire_refuses_empty_oversize_malformed_duplicate_and_raw_fields(self):
        for data in (b"", b" ", b'{"a":', b"[" * 13 + b"]" * 13,
                     b" " * 65537, b'{"schema_version":1,"schema_version":1}'):
            self.rejected(data, "INVALID_REQUEST")
        f = frame()
        f["registry"]["staged"][0]["raw_secret"] = "PRIVATE"
        self.rejected(f, "INVALID_INPUT")
