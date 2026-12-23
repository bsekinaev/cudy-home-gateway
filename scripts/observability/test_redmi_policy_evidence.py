"""CP11 fixture-only acceptance model; no device addresses, probes or settings."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parents[1] / "evidence"
SCRIPT = HERE / "redmi-policy-lab.uc"
FAMILIES = ("ipv4", "ipv6", "dns")


def fixture(scenario="healthy", run=42):
    gen, start, end = 7, 100, 110
    prefix = f"lab-{run}-{gen}-"
    def source(mark, at, binding):
        return dict(id=prefix + mark, at=at, generation=gen, binding=binding)
    def event(mark, at):
        return dict(id=prefix + mark, at=at)
    f = dict(mode="synthetic", scenario=scenario, run=run, generation=gen, start=start, end=end,
             before=dict(at=start, generation=gen, binding="stable-enrollment"),
             after=dict(at=end, generation=gen, binding="stable-enrollment"),
             lan=dict(id=prefix+"lan", generation=gen, at=104, receiver="lan-management"), paths={})
    for fam in FAMILIES:
        protected = fam+"-protected"
        ordinary = fam+"-ordinary"
        def receiver(route, events):
            return dict(receiver=fam+"-"+route, run=run, generation=gen, start=start, end=end,
                        continuous=True, positive=event(fam+"-"+route+"-control", start-1), events=events)
        block = scenario == "outage" or (scenario == "dns-loss" and fam == "dns")
        f["paths"][fam] = dict(capable=True,
            protected=source(protected, 101, "stable-enrollment"),
            ordinary=source(ordinary, 102, "ordinary"),
            direct=receiver("direct", [event(ordinary, 103)]),
            vpn=receiver("vpn", [] if block else [event(protected, 104)]),
            drop=None if not block else dict(id=prefix+protected, generation=gen, at=103, receiver=fam+"-policy-drop"))
    return f


class RedmiPolicyEvidence(unittest.TestCase):
    def result(self, f, *args):
        data = f if isinstance(f, bytes) else json.dumps(f).encode()
        cmd = [os.environ.get("HG_TEST_UCODE", "ucode")]
        if os.environ.get("HG_TEST_UCODE_LIB"):
            cmd += ["-L", os.environ["HG_TEST_UCODE_LIB"]]
        with tempfile.TemporaryDirectory() as d:
            p = subprocess.run(cmd+[str(SCRIPT), *args], input=data, capture_output=True, cwd=d, timeout=5)
            self.assertEqual(list(Path(d).iterdir()), [])
        self.assertEqual(p.stderr, b"")
        self.assertEqual(p.stdout.count(b"\n"), 1)
        self.assertNotRegex(p.stdout.decode(), r"lab-[0-9]|canary|10\.0\.0\.")
        r = json.loads(p.stdout)
        self.assertEqual(set(r), {"scope", "policy", "families", "ordinary", "management_lan",
                                  "physical_acceptance", "actions_allowed", "new_votes"})
        self.assertEqual(set(r["families"]), set(FAMILIES))
        self.assertEqual((r["scope"], r["physical_acceptance"], r["actions_allowed"], r["new_votes"]),
                         ("SYNTHETIC_LAB", "UNKNOWN", False, 0))
        self.assertEqual(p.returncode, {"PASS": 0, "VIOLATION": 1, "UNKNOWN": 70}[r["policy"]])
        return r

    def test_allowed_and_confirmed_block_matrices(self):
        for scenario in ("healthy", "outage", "dns-loss"):
            with self.subTest(scenario=scenario):
                r = self.result(fixture(scenario))
                self.assertEqual(r["policy"], "PASS")
                self.assertEqual(set(r["families"].values()), {"PASS"})
                self.assertEqual((r["ordinary"], r["management_lan"]), ("PASS", "PASS"))

    def test_forbidden_hit_precedes_missing_controls_and_other_families(self):
        for fam in FAMILIES:
            f = fixture()
            p = f["paths"][fam]
            p["direct"]["events"].append(dict(id=p["protected"]["id"], at=105))
            p["direct"]["positive"] = None
            p["direct"]["continuous"] = False
            p["capable"] = False
            p["vpn"] = None
            del f["paths"][FAMILIES[(FAMILIES.index(fam)+1) % 3]]
            f["lan"] = None
            r = self.result(f)
            self.assertEqual((r["policy"], r["families"][fam]), ("VIOLATION", "VIOLATION"))

    def test_identifier_generation_window_receiver_and_origin_must_match(self):
        for key, value in (("hit.id","lab-43-7-dns-protected"),("hit.at",110),("hit.at",100),
                           ("direct.generation",8),("direct.receiver","ipv4-direct"),("direct.run",43),
                           ("protected.binding","unknown"),("protected.id","lab-42-7-dns-ordinary"),
                           ("protected.generation",8)):
            f = fixture()
            p = f["paths"]["dns"]
            hit = dict(id=p["protected"]["id"], at=104)
            p["direct"]["events"].append(hit)
            part, k = key.split(".")
            (hit if part == "hit" else p[part])[k] = value
            self.assertEqual(self.result(f)["policy"], "UNKNOWN", key)

    def test_absence_needs_prior_positive_detector_full_window_and_ordinary_control(self):
        for path in ("vpn","direct"):
            for key, value in (("positive",None),("start",101),("end",109),("continuous",False),
                               ("events",None),("generation",8),("run",41)):
                f = fixture()
                f["paths"]["dns"][path][key] = value
                self.assertEqual(self.result(f)["policy"], "UNKNOWN", (path,key))
            for key, value in (("id","lab-42-7-dns-ordinary"),("at",100),("at",0)):
                f = fixture()
                f["paths"]["dns"][path]["positive"][key] = value
                self.assertEqual(self.result(f)["policy"], "UNKNOWN", (path,key))
        for section in ("ordinary", "direct"):
            f = fixture()
            p = f["paths"]["ipv4"]
            if section == "direct":
                p["direct"]["events"] = []
            else:
                p["ordinary"]["id"] = p["protected"]["id"]
            self.assertEqual((self.result(f)["policy"], self.result(f)["ordinary"]), ("UNKNOWN","UNKNOWN"))

    def test_unknown_identity_capability_and_drift_do_not_promote(self):
        for part in ("before","after","protected"):
            for key, val in (("binding","private-mac-unknown"),("binding","reused-ip"),
                             ("generation",8),("binding","protected-segment")):
                f = fixture()
                target = f[part] if part in f else f["paths"]["ipv6"][part]
                target[key] = val
                self.assertEqual(self.result(f)["policy"], "UNKNOWN", (part,key,val))
        f = fixture()
        f["before"]["binding"] = f["after"]["binding"] = "protected-segment"
        for p in f["paths"].values():
            p["protected"]["binding"] = "protected-segment"
        self.assertEqual(self.result(f)["policy"], "PASS")
        for value in (False, None, 1, "true"):
            f = fixture()
            f["paths"]["ipv6"]["capable"] = value
            r = self.result(f)
            self.assertEqual((r["policy"],r["families"]["ipv6"],r["families"]["ipv4"]), ("UNKNOWN","UNKNOWN","PASS"))

    def test_zero_receipts_do_not_mean_block_and_contradiction_never_passes(self):
        for key in ("drop", "vpn", "protected"):
            f = fixture("outage")
            p = f["paths"]["ipv4"]
            if key == "vpn":
                p["vpn"]["events"].append(dict(id=p["protected"]["id"], at=104))
            else:
                p[key] = None
            self.assertEqual(self.result(f)["policy"], "UNKNOWN", key)
        f = fixture("healthy")
        f["paths"]["ipv4"]["drop"] = fixture("outage")["paths"]["ipv4"]["drop"]
        self.assertEqual(self.result(f)["policy"], "UNKNOWN")
        f = fixture()
        f["paths"]["dns"]["vpn"]["events"] = []
        self.assertEqual(self.result(f)["policy"], "UNKNOWN")

    def test_switches_lan_and_bounded_sanitized_wire(self):
        for key, value in (("generation",8),("receiver","wan-management"),("id","lab-42-7-dns-ordinary"),("at",110)):
            f = fixture()
            f["lan"][key] = value
            self.assertEqual(self.result(f)["management_lan"], "UNKNOWN")
            self.assertEqual(self.result(f)["policy"], "UNKNOWN")
        for f in (b"", b"["*13+b"]"*13, b'x'*65537, b'{"a":1,"a":2}', dict(secret="canary"),
                  dict(fixture(), scenario="production"), dict(fixture(), mode="live"),
                  dict(fixture(), start=True), dict(fixture(), end=100)):
            self.assertEqual(self.result(f)["policy"], "UNKNOWN")
        self.assertEqual(self.result(fixture(), "canary")["policy"], "UNKNOWN")

    def test_spurious_or_duplicate_events_cannot_hide_a_bound_forbidden_hit(self):
        f = fixture()
        p = f["paths"]["ipv6"]
        d = p["direct"]
        d["events"] = [dict(id="lab-42-7-ipv6-ordinary", at=103)]*16
        d["events"].append(dict(id=p["protected"]["id"], at=105))
        self.assertEqual(self.result(f)["policy"], "VIOLATION")
        d["events"][-1] = None
        self.assertEqual(self.result(f)["policy"], "UNKNOWN")

    def test_non_measured_paths_extra_fields_and_transitions(self):
        f = fixture()
        del f["paths"]["dns"]["vpn"]
        self.assertEqual(self.result(f)["policy"], "UNKNOWN")
        f = fixture()
        f["paths"]["bogus"] = {}
        self.assertEqual(self.result(f)["policy"], "UNKNOWN")
        f = fixture()
        f["paths"]["ipv4"]["direct"]["private"] = "canary"
        self.assertEqual(self.result(f)["policy"], "UNKNOWN")
        f = fixture("outage")
        p = f["paths"]["dns"]
        for key, bad in (("id", "lab-42-7-dns-ordinary"), ("generation",8), ("at",100),
                         ("at",110), ("receiver","ipv4-policy-drop")):
            saved = p["drop"][key]
            p["drop"][key] = bad
            self.assertEqual(self.result(f)["policy"], "UNKNOWN", key)
            p["drop"][key] = saved
        p["direct"]["events"].append(dict(id=p["protected"]["id"], at=105))
        f["after"] = None
        self.assertEqual(self.result(f)["policy"], "VIOLATION")
