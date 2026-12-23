"""CP13b test helper: one fixed synthetic CP12 fixture, no CLI or path input.

Not an executor, service adapter, authenticated owner receipt or production fence.
Every write is inside the fresh TemporaryDirectory owned by this object.
"""
import copy
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import uuid

if os.name == "posix":
    import fcntl

from test_subscription_stage import CLI, SNAPSHOT, frame

FIXTURE_SHA256 = "81344c56bc469f84a0483f6705a994f509aeb12873d3889c1d3d3239b5a5567a"
CAP = 65536
RESTORED = "CONFIG_RESTORED_SERVICE_UNCONFIRMED"
PHASES = {"APPLYING", "APPLIED", "COMMITTED", "RESTORING", RESTORED}


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode() + b"\n"


def digest(data):
    return hashlib.sha256(data).hexdigest()


class FixtureTransaction:
    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory(dir="/tmp", prefix="hg-subscription-fixture.")
        self.root = Path(self.tmp.name)
        self.config = self.root / "fixture-roles.json"
        self.intent = self.root / "fixture-intent.json"
        self.cut = lambda _: None
        self.operation = "fixture_" + uuid.uuid4().hex
        before = {"schema_version": 1, "generation": 5, "policy": "fixture_policy_v1",
                  "roles": {"MAIN": {"active": "node0", "backups": ["node1"]},
                            "TORRENT": {"active": "node2", "backups": ["node3"]},
                            "REDMI": {"active": "node4", "backups": ["node5"]}}}
        after = copy.deepcopy(before)
        after.update(generation=6)
        after["roles"]["MAIN"] = {"active": "relocated0", "backups": ["relocated1"]}
        self.before, self.candidate = encode(before), encode(after)
        self.lock = self.root / "fixture-lock"
        with self.lock.open("xb"):
            pass
        self.lock.chmod(0o600)
        self._atomic(self.config, self.before)
        self.receipt = None

    def close(self):
        self.tmp.cleanup()

    def stage(self):
        if digest(SNAPSHOT.read_bytes()) != FIXTURE_SHA256:
            raise ValueError("fixed fixture changed")
        raw = json.dumps(frame()).encode()
        if len(raw) > CAP:
            raise ValueError("fixed fixture too large")
        command = [os.environ.get("HG_TEST_UCODE", "ucode")]
        if lib := os.environ.get("HG_TEST_UCODE_LIB"):
            command += ["-L", lib]
        proc = subprocess.run(command + ["--", str(CLI)], input=raw, capture_output=True,
                              timeout=5, cwd=self.root)
        expected = {"schema_version": 1, "status": "STAGE_PREVIEW", "reason": "ROLE_MATCH",
                    "roles": [{"role": "MAIN", "active": "REBIND", "backups_changed": 1},
                              {"role": "TORRENT", "active": "KEEP", "backups_changed": 0},
                              {"role": "REDMI", "active": "KEEP", "backups_changed": 0}],
                    "apply_allowed": False}
        if proc.returncode or proc.stderr or json.loads(proc.stdout) != expected:
            raise ValueError("fixed CP12 preview failed")
        self.receipt = {"operation_id": self.operation, "generation": 5,
                        "before": digest(self.before), "candidate": digest(self.candidate),
                        "stage": digest(raw), "operator": "fixture_owner", "policy": "fixture_policy_v1",
                        "epoch": "lab_a", "issued_tick": 159, "deadline_tick": 180}
        return {"preview": expected, "receipt": dict(self.receipt)}

    def ack(self):
        return {"operation_id": self.operation, "generation": 6,
                "roles": {r: "FIXTURE_PASS" for r in ("MAIN", "TORRENT", "REDMI")},
                "lan": "FIXTURE_PASS",
                "redmi_policy": {family: "FIXTURE_PASS" for family in ("ipv4", "ipv6", "dns")}}

    def _owned(self, path):
        info = self.root.lstat()
        return (self.root == Path(self.tmp.name) and self.root.parent == Path("/tmp") and
                self.root.name.startswith("hg-subscription-fixture.") and
                stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and
                stat.S_IMODE(info.st_mode) == 0o700 and path.parent == self.root and
                path.name in ("fixture-roles.json", "fixture-intent.json", "fixture-lock"))

    def _atomic(self, path, raw):
        if not self._owned(path) or path == self.lock or len(raw) > CAP:
            raise ValueError("fixture path or size")
        fd, name = tempfile.mkstemp(prefix=".fixture-next-", dir=self.root)
        try:
            with os.fdopen(fd, "wb") as file:
                if file.write(raw) != len(raw):
                    raise OSError("fixture short write")
                file.flush()
                os.fsync(file.fileno())
            os.replace(name, path)
            directory = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            # Only the name created by this invocation, never an external path.
            if os.path.exists(name):
                os.unlink(name)

    def _read(self, path):
        if not self._owned(path) or path == self.lock:
            raise ValueError("fixture path")
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, "rb") as file:
            st = os.fstat(file.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > CAP:
                raise ValueError("fixture file")
            raw = file.read(CAP + 1)
            if len(raw) > CAP:
                raise ValueError("fixture size")
            return raw

    def _persist(self, phase):
        self._atomic(self.intent, encode({"phase": phase, "receipt": self.receipt}))

    def _phase(self):
        raw = self._read(self.intent)
        if raw is None:
            return None
        value = json.loads(raw)
        if (type(value) is not dict or set(value) != {"phase", "receipt"} or
                encode(value) != raw or encode(value["receipt"]) != encode(self.receipt) or
                value["phase"] not in PHASES):
            raise ValueError("fixture intent")
        return value["phase"]

    def _run(self, kind, receipt, tick, epoch, ack=None):
        try:
            if (self.receipt is None or encode(receipt) != encode(self.receipt) or
                    type(tick) is not int or tick < self.receipt["issued_tick"] or
                    epoch != self.receipt["epoch"]):
                return "HOLD"
            # One cooperating writer lock over this one disposable resource;
            # never a claim about external UCI/LuCI/vendor/kernel writers.
            if not self._owned(self.lock):
                return "HOLD"
            fd = os.open(self.lock, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "r+b") as lock:
                info = os.fstat(lock.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    return "HOLD"
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                phase, observed = self._phase(), self._read(self.config)
                if phase == "COMMITTED":
                    return phase if observed == self.candidate else "HOLD"
                if phase == RESTORED:
                    return phase if observed == self.before else "HOLD"
                if kind in ("apply", "confirm") and tick >= receipt["deadline_tick"]:
                    return "HOLD"
                if kind == "apply":
                    if phase == "APPLIED" and observed == self.candidate:
                        return phase  # a receipt, not another effect
                    if phase is not None or observed != self.before:
                        return "HOLD"
                    self._persist("APPLYING")
                    self.cut("after_intent")
                    if self._read(self.config) != self.before:
                        return "HOLD"
                    self._atomic(self.config, self.candidate)
                    self.cut("after_config")
                    if self._read(self.config) != self.candidate:
                        return "HOLD"
                    self._persist("APPLIED")
                    return "APPLIED"
                if kind == "confirm":
                    if (phase != "APPLIED" or observed != self.candidate or
                            encode(ack) != encode(self.ack())):
                        return "HOLD"
                    self._persist("COMMITTED")
                    return "COMMITTED"
                if kind == "restore":
                    # Expiry prohibits new apply/confirmation; same-epoch explicit
                    # restoration is allowed only from known candidate bytes.
                    if phase not in ("APPLYING", "APPLIED") or observed != self.candidate:
                        return "HOLD"
                    self._persist("RESTORING")
                    self.cut("after_restore_intent")
                    if self._read(self.config) != self.candidate:
                        return "HOLD"
                    self._atomic(self.config, self.before)
                    self.cut("after_restore_config")
                    if self._read(self.config) != self.before:
                        return "HOLD"
                    self._persist(RESTORED)
                    return RESTORED
                return "HOLD"
        except (OSError, ValueError, TypeError):
            # An interrupted or uncertain effect is never automatically retried.
            return "HOLD"

    def apply(self, receipt, tick=160, epoch="lab_a"):
        return self._run("apply", receipt, tick, epoch)

    def restore(self, receipt, tick=160, epoch="lab_a"):
        return self._run("restore", receipt, tick, epoch)

    def confirm(self, receipt, ack, tick=160, epoch="lab_a"):
        return self._run("confirm", receipt, tick, epoch, ack)
