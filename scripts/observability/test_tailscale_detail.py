"""Local Tailscale self-report only, synthetic commands; no remote clients."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
BUSYBOX = os.environ.get('HG_TEST_BUSYBOX', 'busybox')


class TailscaleLocalEvidence(unittest.TestCase):
    def test_self_report_reset_failures_and_transition(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            script = base / 'service'
            script.write_text("""#!/bin/sh
case "$1" in
    running)
        case "$TEST_TS_PHASE" in
            down) exit 1 ;;
            restart)
                if [ -e "$TEST_TS_COUNT" ]; then exit 1; fi
                : > "$TEST_TS_COUNT"
                ;;
            stall)
                if [ -e "$TEST_TS_COUNT" ]; then trap '' TERM; sleep 20; fi
                : > "$TEST_TS_COUNT"
                ;;
        esac
        ;;
esac
exit 0
""")
            script.chmod(0o700)
            source = ROOT / 'src/usr/lib/home-gateway/tailscale.sh'
            command = f'''
. {shlex.quote(str(source))}
HG_TAILSCALE_BIN=tailscale_fixture
HG_TAILSCALE_INIT_SCRIPT={shlex.quote(str(script))}
export TEST_TS_COUNT={shlex.quote(str(base/'seen'))}
tailscale_fixture() {{
    case "$1" in
        version) printf 'fixture\\n';;
        status)
            case "$TEST_TS_PHASE" in
                bad) return 1;;
                malformed) printf 'broken';;
                offline) printf 'offline';;
                *) printf 'online';;
            esac ;;
    esac
}}
jsonfilter() {{
    content="$(cat "$2")"
    case "$content:$4" in
        online:@.BackendState|offline:@.BackendState) printf 'Running';;
        online:@.Self.Online) printf 'true';;
        offline:@.Self.Online) printf 'false';;
    esac
}}
ip() {{ return 1; }}
timeout() {{
    if [ "$TEST_TS_PHASE" = missing_timeout ]; then return 127; fi
    command timeout "$@"
}}
for TEST_TS_PHASE in online offline malformed bad down restart missing_timeout stall; do
    rm -f "$TEST_TS_COUNT"
    export TEST_TS_PHASE
    HG_TAILSCALE_BACKEND_OVERRIDE=Running
    hg_tailscale_collect
    printf '%s|%s\\n' "$TEST_TS_PHASE" "$HG_TAILSCALE_CONTROL_REPORT"
done
'''
            p = subprocess.run([BUSYBOX, 'ash', '-c', command], capture_output=True,
                               text=True, timeout=5)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(p.stdout.splitlines(), [
                'online|ONLINE_REPORTED', 'offline|OFFLINE_REPORTED',
                'malformed|UNKNOWN', 'bad|UNKNOWN', 'down|UNKNOWN', 'restart|UNKNOWN',
                'missing_timeout|UNKNOWN', 'stall|UNKNOWN',
            ])
