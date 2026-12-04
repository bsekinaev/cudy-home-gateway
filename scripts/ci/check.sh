#!/bin/sh
set -eu

ROOT="$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)"
cd "$ROOT"

fail() {
    printf '[FAIL] %s\n' "$*" >&2
    exit 1
}

pass() {
    printf '[PASS] %s\n' "$*"
}

printf 'CUDY Home Gateway вЂ” CI checks\n\n'

# Tracked secret/private deployment files must never enter Git.
tracked_forbidden="$(
    git ls-files |
        grep -E '(^|/)(secrets?|state|cache|local)(/|$)|(^|/)\.env$|\.(key|pem|token|state)$' || true
)"

if [ -n "$tracked_forbidden" ]; then
    printf '%s\n' "$tracked_forbidden" >&2
    fail 'forbidden secret/runtime paths are tracked'
fi
pass 'tracked-file secret policy'

# Catch obvious private-key / Telegram-token material in tracked text files.
secret_hits="$(
    git grep -n -I -E \
        -- '-----BEGIN ([A-Z ]+ )?PRIVATE KEY-----|[0-9]{8,12}:[A-Za-z0-9_-]{30,}' \
        -- . ':!docs/CI_CD.md' 2>/dev/null || true
)"

if [ -n "$secret_hits" ]; then
    printf '%s\n' "$secret_hits" >&2
    fail 'possible secret material found'
fi
pass 'content secret scan'

# Runtime scripts must remain LF-only.
cr="$(printf '\r')"
crlf_hits="$(
    grep -RIl "$cr" src scripts .github 2>/dev/null || true
)"

if [ -n "$crlf_hits" ]; then
    printf '%s\n' "$crlf_hits" >&2
    fail 'CRLF found in runtime/CI files'
fi
pass 'LF line endings'

# Executable deployment entrypoints.
[ -x src/usr/bin/gateway ] || fail 'src/usr/bin/gateway is not executable'
[ -x src/etc/init.d/home-gateway-telegram ] || fail 'Telegram init script is not executable'
[ -x scripts/router-preflight.sh ] || fail 'router-preflight.sh is not executable'
[ -x scripts/ci/check.sh ] || fail 'scripts/ci/check.sh is not executable'
pass 'executable modes'

# BusyBox/POSIX shell syntax.
for file in \
    scripts/deploy/*.sh \
    scripts/deploy/recovery.init \
    scripts/openwrt/*.sh \
    scripts/router-preflight.sh \
    scripts/ci/*.sh \
    src/usr/bin/gateway \
    src/etc/init.d/home-gateway-telegram \
    src/usr/lib/home-gateway/*.sh
do
    busybox ash -n "$file" || fail "BusyBox ash syntax: $file"
done
pass 'shell syntax'

command -v ucode >/dev/null 2>&1 || fail 'ucode is unavailable in CI'

tmp_dir="$(mktemp -d)"
trap 'rm -rf "$tmp_dir"' EXIT INT TERM

for file in src/usr/lib/home-gateway/*.uc; do
    out="$tmp_dir/$(basename "$file").compiled"
    ucode -c -o "$out" "$file" || fail "ucode syntax: $file"
done
pass 'ucode syntax'

# Deterministic state-machine contract that does not require OpenWrt runtime.
ucode \
    src/usr/lib/home-gateway/incidents.uc \
    src/usr/bin/gateway \
    selftest |
    grep -q '^incidents-selftest: PASS$' ||
    fail 'Incident Engine deterministic selftest'
pass 'Incident Engine deterministic selftest'
# Deterministic notification projection contract.
ucode \
    src/usr/lib/home-gateway/notifications.uc \
    src/usr/bin/gateway \
    selftest |
    grep -q '^notifications-selftest: PASS$' ||
    fail 'Notification Engine deterministic selftest'

pass 'Notification Engine deterministic selftest'

HG_TEST_BUSYBOX=busybox python3 -m unittest discover -s scripts/notifications -p 'test_*.py' -v ||
    fail 'Notification delivery/fault-injection contracts'
pass 'Notification delivery/fault-injection contracts'

HG_TEST_BUSYBOX=busybox python3 -m unittest discover -s scripts/observability -p 'test_*.py' -v ||
    fail 'Bounded DNS observation contracts'
pass 'Bounded DNS observation contracts'

HG_TEST_BUSYBOX=busybox python3 -m unittest discover -s scripts/vtest -p 'test_*.py' -v ||
    fail 'vtest inspection/Telegram authorization contracts'
pass 'vtest inspection/Telegram authorization contracts'

python3 -m unittest discover -s scripts/backup -p 'test_*.py' -v ||
    fail 'Private backup offline validation contracts'
pass 'Private backup offline validation contracts'
HG_TEST_BUSYBOX=busybox python3 -m unittest discover -s scripts/transactions -p 'test_*.py' -v ||
    fail 'MAIN transaction read-only planning contracts'
pass 'MAIN transaction read-only planning contracts'

BUSYBOX="$(command -v busybox)" python3 -m unittest discover -s scripts/passwall_compat -p 'test_*.py' -v ||
    fail 'Bounded PassWall2 reserve selection'
pass 'Bounded PassWall2 reserve selection'
python3 -m unittest discover -s scripts/actions -p 'test_*.py' -v ||
    fail 'Safe Actions confirmation/replay/crash contracts'
pass 'Safe Actions confirmation/replay/crash contracts'

python3 -m unittest discover -s scripts/ownership -p 'test_*.py' -v ||
    fail 'Native foreground process ownership contracts'
pass 'Native foreground process ownership contracts'
python3 -m unittest discover -s scripts/openwrt -p 'test_*.py' -v ||
    fail 'Isolated VM report integrity contracts'
pass 'Isolated VM report integrity contracts'

python3 -m unittest discover -s scripts/owner_series -p 'test_*.py' -v ||
    fail 'Owner series archive and bootstrap source boundaries'
pass 'Owner series archive and bootstrap source boundaries'

python3 -m unittest discover -s scripts/signum -p 'test_*.py' -v ||
    fail 'SIGNUM offline projection contracts'
pass 'SIGNUM offline projection contracts'

# Ensure public runtime never contains universal remote shell primitives.
if git grep -n -I -E \
    -- '/exec|gateway[[:space:]]+exec|shell-console|arbitrary[[:space:]]+uci' \
    -- src >/dev/null 2>&1
then
    fail 'forbidden universal remote-control surface found'
fi
pass 'remote-control safety contract'

printf '\nCI_RESULT=PASS\n'
