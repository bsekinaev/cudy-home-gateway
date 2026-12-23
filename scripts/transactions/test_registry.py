"""Synthetic CP05 model and real stdin/stdout process tests (requires pinned ucode)."""
import copy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[1] / "registry"
UCODE = os.environ.get("HG_TEST_UCODE", "ucode")
LIB = os.environ.get("HG_TEST_UCODE_LIB")
ROLES = ("MAIN", "TORRENT", "REDMI")


def identity(n):
    return dict(source="src_fixture", protocol="vless", endpoint=f"host{n}.canary.test",
                port=443, transport="raw", transport_ref="tr_fixture_v1", tls="tls",
                tls_ref="tls_fixture_v1", auth_ref="auth_canary_v1")


def fixture():
    policies, nodes = [], []
    for i, role in enumerate(ROLES):
        refs = []
        for j in (0, 1):
            n = 2 * i + j
            k = identity(n)
            refs.append(dict(locator=f"node{n}", identity=k))
            nodes.append(dict(role=role, locator=f"node{n}", label="Canary node",
                              state="eligible", identity=copy.deepcopy(k)))
        policies.append(dict(role=role, active=refs[0], backups=refs[1:]))
    return dict(schema_version=1, mode="synthetic", baseline_generation=5,
                observed_generation=5, roles=policies, staged=nodes)


class Registry(unittest.TestCase):
    def run_raw(self, b, test_private=False):
        with tempfile.TemporaryDirectory() as d:
            command = [UCODE] + (["-L", LIB] if LIB else [])
            proc = subprocess.run(command + [str(HERE / (
                "assert-private.uc" if test_private else "staged-diff.uc"))], input=b,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=d, timeout=5)
            self.assertEqual(list(Path(d).iterdir()), [])
            self.assertEqual(proc.stderr, b"")
            self.assertEqual(proc.stdout.count(b"\n"), 1)
            for marker in (b"canary", b"fixture", b"node0", b"relocated", b"src_", b"auth_"):
                self.assertNotIn(marker, proc.stdout.lower())
            return proc.returncode, json.loads(proc.stdout)

    def invoke(self, f, harness=False):
        return self.run_raw(json.dumps(f).encode(), harness)

    def rejects(self, f, reason):
        rc, public = self.invoke(f)
        self.assertNotEqual(rc, 0)
        self.assertEqual(public, dict(schema_version=1, status="REVIEW", reason=reason, roles=[]))

    def test_equal_keys_and_renamed_labels_do_not_depend_on_order(self):
        f = fixture()
        rc, baseline = self.invoke(f)
        expected = [dict(role=r, active="KEEP", backups_changed=0) for r in ROLES]
        self.assertEqual((rc, baseline), (0, dict(schema_version=1, status="MATCH",
                                                   reason="EXACT", roles=expected)))
        f["staged"].reverse()
        f["roles"].reverse()
        for row in f["staged"]:
            row["label"] = "New name"
            row["identity"]["endpoint"] = row["identity"]["endpoint"].upper() + "."
        self.assertEqual(self.invoke(f), (rc, baseline))

    def test_relocation_has_private_mapping_and_only_a_role_diff_is_public(self):
        f = fixture()
        f["staged"][0]["locator"] = "relocated0"
        f["staged"][1]["locator"] = "relocated1"
        rc, public = self.invoke(f)
        self.assertEqual(rc, 0)
        self.assertEqual(public["roles"][0], dict(role="MAIN", active="REBIND", backups_changed=1))
        self.assertEqual(self.invoke(f, True), (0, dict(assertion="PASS")))

    def test_published_synthetic_fixture_handles_real_cli_input(self):
        blob = (HERE / "fixtures" / "v1-role-refresh.json").read_bytes()
        rc, public = self.run_raw(blob)
        self.assertEqual((rc, public["status"], public["roles"][0]),
                         (0, "MATCH", dict(role="MAIN", active="REBIND", backups_changed=1)))
        self.assertEqual(self.run_raw(blob, True), (0, dict(assertion="PASS")))

    def test_none_of_the_identity_components_can_be_ignored(self):
        for field, replacement in dict(source="src_second", endpoint="other.canary.test", port=444,
                                      transport="grpc", transport_ref="tr_fixture_v2",
                                      tls_ref="tls_fixture_v2", auth_ref="auth_canary_v2").items():
            with self.subTest(field=field):
                f = fixture()
                f["staged"][0]["identity"][field] = replacement
                self.rejects(f, "UNMATCHED_RETEST")

    def test_ipv4_and_reality_supported_only_as_exact_private_identities(self):
        for endpoint, tls in [("192.0.2.4", "tls"), ("host.canary.test", "reality")]:
            f = fixture()
            for item in (f["roles"][0]["active"], f["staged"][0]):
                item["identity"].update(endpoint=endpoint, tls=tls)
            self.assertEqual(self.invoke(f)[0], 0)
        f["staged"][0]["identity"]["tls"] = "tls"
        self.rejects(f, "UNMATCHED_RETEST")
        for host in ("192.0.2.4.", "0192.0.2.4", "192.0.2.444", "2001:db8::1"):
            f = fixture()
            f["staged"][0]["identity"]["endpoint"] = host
            self.rejects(f, "INVALID_INPUT")

    def test_missing_revoked_wrong_pool_placeholder_and_no_reserve(self):
        for mut, reason in [
            (lambda f: f["staged"].pop(0), "UNMATCHED_RETEST"),
            (lambda f: f["staged"][0].update(state="revoked"), "INELIGIBLE"),
            (lambda f: f["staged"][0].update(role="TORRENT"), "WRONG_ROLE"),
            (lambda f: f["staged"][0].update(locator="ExampleNode"), "PLACEHOLDER"),
            (lambda f: f["staged"][0].update(label="Example"), "PLACEHOLDER"),
            (lambda f: f["staged"][0].update(state="placeholder"), "PLACEHOLDER"),
            (lambda f: f["staged"][0]["identity"].update(endpoint="passwall2.github."), "PLACEHOLDER"),
            (lambda f: f["roles"][1].update(backups=[]), "NO_RESERVE"),
            (lambda f: f["staged"].pop(1), "UNMATCHED_RETEST"),
            (lambda f: f["staged"][1].update(role="REDMI"), "WRONG_ROLE"),
            (lambda f: f.update(observed_generation=6), "EXTERNAL_DRIFT"),
        ]:
            with self.subTest(reason=reason):
                f = fixture()
                mut(f)
                self.rejects(f, reason)

    def test_ambiguity_and_duplicate_role_declarations_fail_closed(self):
        for mut, reason in [
            (lambda f: f["staged"].append(dict(f["staged"][0], locator="other")), "AMBIGUOUS"),
            (lambda f: f["staged"][1].update(locator="node0"), "AMBIGUOUS"),
            (lambda f: f["roles"][1].update(role="MAIN"), "INVALID_ROLES"),
            (lambda f: f["roles"][0].update(backups=[f["roles"][0]["active"]]), "INVALID_ROLES"),
            (lambda f: f["roles"][1].update(active=f["roles"][0]["active"]), "INVALID_ROLES"),
        ]:
            f = fixture()
            mut(f)
            self.rejects(f, reason)

    def test_bounds_strict_types_unknown_fields_and_protocol(self):
        for mut in [
            lambda f: f.update(schema_version=True), lambda f: f.update(mode="live"),
            lambda f: f.update(observed_generation="5"), lambda f: f.update(roles=None),
            lambda f: f["staged"][0].update(uuid="CANARY-RAW"),
            lambda f: f["staged"][0]["identity"].update(port="443"),
            lambda f: f["staged"][0]["identity"].update(protocol="unknown"),
            lambda f: f["staged"][0]["identity"].update(endpoint="bad..test"),
            lambda f: f["staged"][0]["identity"].update(endpoint="01.2.3.4"),
            lambda f: f["staged"][0]["identity"].update(auth_ref="raw-secret"),
            lambda f: f.update(staged=f["staged"] * 11),
        ]:
            f = fixture()
            mut(f)
            self.rejects(f, "INVALID_INPUT")

    def test_malformed_duplicate_members_trailing_data_and_overlong_frames(self):
        valid = json.dumps(fixture()).encode()
        duplicate = valid.replace(b'"mode":', b'"mode":"live","mode":', 1)
        for src in [b"{}", b"null", b"{bad", valid+b"junk", valid+b"\x00", duplicate,
                    valid+b" " * 65537, b"[" * 90 + b"]" * 90]:
            rc, report = self.run_raw(src)
            self.assertNotEqual(rc, 0)
            self.assertEqual(report, dict(schema_version=1, status="REVIEW",
                                           reason="INVALID_INPUT", roles=[]))


if __name__ == "__main__":
    unittest.main()
