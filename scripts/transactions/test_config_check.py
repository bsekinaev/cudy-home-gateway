"""Read-only HGREL-002 CLI contract using fake UCI/nft; never touches a router."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]


class ConfigCheckTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.data = {
            "passwall2.@global[0].enabled": "1",
            "passwall2.@global[0].acl_enable": "1",
            "passwall2.@global[0].socks_enabled": "1",
            "passwall2.@global[0].node": "rulenode",
            "passwall2.rulenode": "nodes",
            "passwall2.rulenode.protocol": "_shunt",
            "passwall2.rulenode.default_node": "socks_P8ART",
            "passwall2.rulenode.PROXY_ALWAYS": "socks_P8ART",
            "passwall2.socks_P8ART": "socks",
            "passwall2.socks_P8ART.enabled": "1",
            "passwall2.socks_P8ART.port": "1082",
            "passwall2.socks_P8ART.node": "private_main",
            "passwall2.socks_P8ART.autoswitch_backup_node": "private_backup",
            "passwall2.socks_hLPwH": "socks",
            "passwall2.socks_hLPwH.enabled": "1",
            "passwall2.socks_hLPwH.port": "1081",
            "passwall2.socks_hLPwH.node": "private_torrent",
            "passwall2.acl_A2dNs": "acl_rule",
            "passwall2.acl_A2dNs.enabled": "1",
            "passwall2.acl_A2dNs.remarks": "Redmi-VPN-ONLY",
            "passwall2.acl_A2dNs.sources": "192.0.2.9 02:00:00:00:00:09",
            "passwall2.acl_A2dNs.node": "private_main",
        }
        for node in ("private_main", "private_backup", "private_torrent"):
            self.data["passwall2." + node] = "nodes"
            self.data["passwall2." + node + ".type"] = "Xray"
            self.data["passwall2." + node + ".protocol"] = "vless"
            self.data["passwall2." + node + ".address"] = "secret.example.invalid"
            self.data["passwall2." + node + ".port"] = "443"
        self.options = {}
        self.rule = 'ip saddr 192.0.2.9 counter packets 0 bytes 0 jump reject_to_wan comment "!fw4: Redmi VPN Kill-Switch"'
        self.stub("uci", r'''import json, os, sys
from pathlib import Path
base=Path(os.environ["HG_CONFIG_TEST_BASE"])
state=json.loads((base/"data").read_text())
data=state["data"]
opt=state["options"]
args=sys.argv[1:]
with (base/"calls").open("a") as f: f.write(json.dumps(["uci"]+args)+"\n")
if args==["-q","changes","passwall2"]:
    print(opt.get("pending",""),end="")
    sys.exit(opt.get("pending_rc",0))
if args==["-q","show","passwall2"]:
    if opt.get("show_fail"): sys.exit(1)
    count=int((base/"count").read_text()) if (base/"count").exists() else 0
    (base/"count").write_text(str(count+1))
    for k,v in sorted(data.items()): print(k+"="+v)
    if count and opt.get("drift"): print("passwall2.extra=changed")
    sys.exit(0)
if len(args)==3 and args[:2]==["-q","get"]:
    if args[2] in data:
        print(data[args[2]])
        sys.exit(0)
    print("raw-private-error",file=sys.stderr)
    sys.exit(1)
sys.exit(99)
''')
        self.stub("nft", r'''import json, os, sys
from pathlib import Path
base=Path(os.environ["HG_CONFIG_TEST_BASE"])
state=json.loads((base/"data").read_text())
args=sys.argv[1:]
with (base/"calls").open("a") as f: f.write(json.dumps(["nft"]+args)+"\n")
if args!=["list","chain","inet","fw4","forward_lan"]: sys.exit(99)
if state["options"].get("nft_fail"):
    print("raw-private-error",file=sys.stderr)
    sys.exit(1)
print("table inet fw4 { chain forward_lan {")
print(state["rule"])
print("} }")
''')
        self.env = dict(os.environ, HG_CONFIG_TEST_BASE=str(self.base),
                        HG_LIBDIR=str(ROOT / "src/usr/lib/home-gateway"),
                        PATH=str(self.bin) + ":" + os.environ["PATH"])

    def stub(self, name, body):
        path = self.bin / name
        path.write_text("#!/usr/bin/env python3\n" + body)
        path.chmod(0o755)

    def run_check(self, *args):
        (self.base / "data").write_text(json.dumps(
            dict(data=self.data, options=self.options, rule=self.rule)))
        for name in ("count", "calls"):
            (self.base / name).unlink(missing_ok=True)
        result = subprocess.run(
            [os.environ.get("HG_TEST_BUSYBOX", "busybox"), "ash",
             str(ROOT / "src/usr/bin/gateway"), "config-check", *args],
            env=self.env, text=True, capture_output=True, timeout=50)
        for secret in ("secret.example", "private_main", "private_backup",
                       "private_torrent", "192.0.2.9", "raw-private-error"):
            self.assertNotIn(secret, result.stdout + result.stderr)
        if (self.base / "calls").exists():
            for line in (self.base / "calls").read_text().splitlines():
                call = json.loads(line)
                if call[0] == "uci":
                    self.assertEqual(call[1], "-q")
                    self.assertIn(call[2], ("get", "show", "changes"))
                else:
                    self.assertEqual(call, ["nft", "list", "chain", "inet", "fw4", "forward_lan"])
        return result

    def check(self, rc, state, key=None, reason=None):
        out = self.run_check("--json")
        self.assertEqual(out.returncode, rc, out.stdout + out.stderr)
        doc = json.loads(out.stdout)
        self.assertEqual(doc["state"], state)
        self.assertTrue(doc["observation_only"])
        self.assertFalse(doc["changes_applied"])
        self.assertEqual(doc["observation_valid"], state != "UNKNOWN")
        if key:
            self.assertEqual(doc["checks"][key], reason)
        elif reason:
            self.assertEqual(doc["reason"], reason)
        return doc

    def test_baseline_and_text(self):
        self.assertEqual(set(self.check(0, "OK")["checks"].values()), {"PASS"})
        self.assertIn("config-check: OK", self.run_check().stdout)
        self.assertEqual(self.run_check("--bogus").returncode, 2)

    def test_placeholder_roles(self):
        for option, check in (
            ("passwall2.socks_P8ART.node", "main_binding"),
            ("passwall2.socks_hLPwH.node", "torrent_binding"),
            ("passwall2.acl_A2dNs.node", "redmi_binding"),
        ):
            with self.subTest(option=option):
                old = self.data[option]
                self.data[option] = "examplenode"
                self.check(1, "INVALID", check, "PLACEHOLDER_NODE")
                self.data[option] = old

    def test_missing_node_and_wrong_type(self):
        self.data["passwall2.acl_A2dNs.node"] = "absent"
        self.check(1, "INVALID", "redmi_binding", "NODE_NOT_FOUND")
        self.data["passwall2.acl_A2dNs.node"] = "rulenode"
        self.data["passwall2.rulenode.type"] = "Xray"
        self.check(1, "INVALID", "redmi_binding", "ROLE_MISMATCH")
        self.data["passwall2.acl_A2dNs.node"] = "private_main"
        self.data["passwall2.private_main"] = "socks"
        self.check(1, "INVALID", "main_binding", "ROLE_MISMATCH")

    def test_reserve_pool(self):
        key = "passwall2.socks_P8ART.autoswitch_backup_node"
        for value, code in (("", "BACKUP_POOL_EMPTY"), ("absent", "NODE_NOT_FOUND"),
                            ("private_main", "BACKUP_DUPLICATE"),
                            ("private_backup private_backup", "BACKUP_DUPLICATE"),
                            ("examplenode", "PLACEHOLDER_NODE")):
            with self.subTest(value=value):
                self.data[key] = value
                self.check(1, "INVALID", "backup_pool", code)
        del self.data[key]
        self.check(1, "INVALID", "backup_pool", "BACKUP_POOL_EMPTY")

    def test_shunt_acl_and_killswitch(self):
        self.data["passwall2.rulenode.PROXY_ALWAYS"] = "_direct"
        self.check(1, "INVALID", "shunt_policy", "SHUNT_INVALID")
        self.data["passwall2.rulenode.PROXY_ALWAYS"] = "socks_P8ART"
        self.data["passwall2.acl_A2dNs.enabled"] = "0"
        self.check(1, "INVALID", "redmi_binding", "ACL_INVALID")
        self.data["passwall2.acl_A2dNs.enabled"] = "1"
        self.rule = self.rule.replace("192.0.2.9 ", "192.0.2.90 ")
        self.check(1, "INVALID", "ipv4_killswitch_presence", "KILLSWITCH_MISSING")

    def test_drift_pending_and_unavailable(self):
        for opt, reason in (({"drift": True}, "CONFIG_DRIFT"),
                            ({"pending": "secret.example.invalid"}, "UNCOMMITTED_CONFIG"),
                            ({"show_fail": True}, "OBSERVATION_INVALID"),
                            ({"pending_rc": 1}, "OBSERVATION_INVALID")):
            self.options = opt
            doc = self.check(70, "UNKNOWN", reason=reason)
            self.assertFalse(doc["observation_valid"])
            self.assertEqual(doc["checks"], {})
        self.options = {"nft_fail": True}
        self.check(70, "UNKNOWN", "ipv4_killswitch_presence", "OBSERVATION_INVALID")

    def test_global_socks_disabled(self):
        self.data["passwall2.@global[0].socks_enabled"] = "0"
        doc = self.check(1, "INVALID", "main_binding", "PROFILE_DISABLED")
        self.assertEqual(doc["checks"]["torrent_binding"], "PROFILE_DISABLED")

    def test_missing_profile_and_binding(self):
        del self.data["passwall2.socks_hLPwH"]
        self.check(1, "INVALID", "torrent_binding", "PROFILE_MISSING")
        self.data["passwall2.socks_hLPwH"] = "socks"
        del self.data["passwall2.socks_P8ART.node"]
        self.check(1, "INVALID", "main_binding", "NODE_NOT_FOUND")

    def test_endpoint_port_and_alias_placeholder(self):
        key = "passwall2.private_main.port"
        for value in ("0", "65536", "invalid", "123456"):
            with self.subTest(value=value):
                self.data[key] = value
                self.check(1, "INVALID", "main_binding", "ROLE_MISMATCH")
        self.data[key] = "443"
        self.data["passwall2.private_main.address"] = "passwall2.github"
        self.data["passwall2.private_main.protocol"] = "socks"
        self.check(1, "INVALID", "main_binding", "PLACEHOLDER_NODE")

    def test_bad_read_is_not_pass(self):
        self.data["passwall2.socks_P8ART.port"] = "1082\nextra"
        self.check(70, "UNKNOWN", "main_binding", "OBSERVATION_INVALID")


if __name__ == "__main__":
    unittest.main()
