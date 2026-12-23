#!/bin/sh
# Opt-in CP09 red acceptance test. No physical target, network or real PassWall.
set -u
umask 077
[ "$(uname -m)" = x86_64 ] &&
  [ "$(cat /etc/hg-disposable-vm 2>/dev/null)" = HG_NETWORKLESS_OPENWRT_VM_V1 ] &&
  [ "$(cat /proc/1/comm)" = procd ] || exit 77
S=/tmp/hg-main-fixture.cp09
L=/etc/hg-vm-lab
E=/usr/lib/home-gateway/incidents.uc
mkdir -m 700 "$S" || exit 77
mkdir -p "$L" || exit 77
export HG_NOTIFICATION_STATE_DIR="$S" HG_MAIN_CONFIG_FILE="$S/fixture-passwall2"
checks="$S/checks"; : > "$checks"
check() {
    name=$1; shift
    if "$@" >"$S/check-output" 2>&1; then outcome=PASS; else outcome=FAIL; fi
    printf 'HGVM_CHECK=%s:%s\n' "$name" "$outcome" | tee -a "$checks"
}
phase() { ucode -e 'import * as fs from "fs"; print(json(fs.readfile(ARGV[0])).phase)' "$S/main-intent.json"; }
count() { grep -c "^$2$" "$S/$1" || true; }
check offline_prerequisites apk --repositories-file /opt/hg-vm-lab/packages/repositories --no-network add coreutils-timeout=9.9-r2
printf 'before\n' > "$S/main-intent.passwall2"; printf 'candidate\n' > "$S/main-intent.candidate"
cp "$S/main-intent.candidate" "$S/fixture-passwall2"
before=$(sha256sum "$S/main-intent.passwall2"); before=${before%% *}
candidate=$(sha256sum "$S/main-intent.candidate"); candidate=${candidate%% *}
# Seed only this already-applied synthetic operation; real restore/watch below.
printf '{"schema_version":1,"id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","candidate":"trial","phase":"APPLIED","before_sha256":"%s","candidate_sha256":"%s","fixture_service":true}\n' "$before" "$candidate" > "$S/main-intent.json"
cat > "$L/main-passwall-fixture" <<'DRIVER'
#!/bin/sh
[ "$#" = 1 ] && [ "$1" = restart ] && [ "$(cat /etc/hg-disposable-vm)" = HG_NETWORKLESS_OPENWRT_VM_V1 ] || exit 77
s=/tmp/hg-main-fixture.cp09
cat "$s/fixture-passwall2" >> "$s/requests" || exit 1
exec /etc/init.d/cp09-worker restart
DRIVER
cat > /etc/init.d/cp09-worker <<'SERVICE'
#!/bin/sh /etc/rc.common
USE_PROCD=1
start_service() {
    procd_open_instance
    procd_set_param command /bin/sh /etc/hg-vm-lab/cp09-worker.sh
    procd_close_instance
}
stop_service() { rm -f /tmp/hg-main-fixture.cp09/fixture-service-hash; }
SERVICE
cat > "$L/cp09-worker.sh" <<'WORKER'
set -eu
s=/tmp/hg-main-fixture.cp09
# Record each actual procd launch separately from a requested restart.
value=$(cat "$s/fixture-passwall2")
printf '%s\n' "$value" >> "$s/launches"
printf '%s:%s\n' "$value" "$$" >> "$s/pids"
digest=$(sha256sum "$s/fixture-passwall2")
printf '%s\n' "${digest%% *}" > "$s/hash-next"
mv "$s/hash-next" "$s/fixture-service-hash"
exec /bin/sleep 120
WORKER
chmod 700 "$L/main-passwall-fixture" /etc/init.d/cp09-worker "$L/cp09-worker.sh"
: > "$S/requests"; : > "$S/launches"; : > "$S/pids"
wait_file() { i=0; while [ ! -s "$1" ] && [ "$i" -lt 12 ]; do sleep 1; i=$((i+1)); done; [ -s "$1" ]; }
warm() { /etc/init.d/cp09-worker start && wait_file "$S/fixture-service-hash" && [ "$(cat "$S/fixture-service-hash")" = "$candidate" ]; }
check candidate_worker_loaded warm
# Instrument a private guest copy only; a FIFO pauses only its process after the
# runtime accepted the loaded digest and before it can persist the terminal phase.
cp "$E" "$S/original.uc"
awk '/^    if \(!main_snapshot_matches\(target, to\) \|\| !persist_main_fixture_phase\(path, current, finished\)\)/ {
 print "    if (!applying && fs.writefile(STATE_DIR + \"/cut-ready\", \"1\")) { fs.open(STATE_DIR + \"/cut-fifo\", \"r\"); exit(97); } // CP09_TEST_BARRIER"
} { print }' "$E" > "$S/cut.uc"
barrier_matches() {
    [ "$(grep -c CP09_TEST_BARRIER "$S/cut.uc")" -eq 1 ] &&
        grep -v CP09_TEST_BARRIER "$S/cut.uc" | cmp -s - "$E"
}
check one_test_barrier_only barrier_matches
mkfifo "$S/cut-fifo" || exit 77
ucode "$S/cut.uc" /usr/bin/gateway transaction-fixture-restore > "$S/first.out" 2>&1 &
first=$!
check acknowledged_before_cut wait_file "$S/cut-ready"
first_observed() {
    [ "$(phase)" = RESTORING ] && cmp -s "$S/main-intent.passwall2" "$S/fixture-passwall2" &&
    [ "$(cat "$S/fixture-service-hash")" = "$before" ] &&
    [ "$(count requests before)" -eq 1 ] && [ "$(count launches before)" -eq 1 ]
}
check one_restore_request_and_effect_before_cut first_observed
cut_first() {
    [ -s "$S/cut-ready" ] && [ "$(cat /proc/$first/comm)" = ucode ] && kill -KILL "$first" || return 1
    wait "$first" 2>/dev/null; [ "$?" -eq 137 ]
}
check process_interrupted_at_ack cut_first
check pending_intent_after_crash first_observed
# Recovery runs the original, untouched runtime without the instrumentation.
check unmodified_recovery_compared cmp -s "$E" "$S/original.uc"
check recovery_invocation ucode "$E" /usr/bin/gateway transaction-fixture-watch
reconciled() {
    [ "$(phase)" = ROLLED_BACK ] && cmp -s "$S/main-intent.passwall2" "$S/fixture-passwall2" &&
        [ "$(cat "$S/fixture-service-hash")" = "$before" ]
}
check baseline_bytes_and_loaded_hash_restored reconciled
check no_duplicate_restore_request test "$(count requests before)" -eq 1
check no_duplicate_restore_worker test "$(count launches before)" -eq 1
printf 'HGVM_DIAG=confirmed_restore_requests:%s,worker_launches:%s,distinct_workers:%s,phase:%s\n' \
   "$(count requests before)" "$(count launches before)" "$(grep '^before:' "$S/pids" | sort -u | wc -l)" "$(phase)"
/etc/init.d/cp09-worker stop
total=$(wc -l < "$checks"); failed=$(grep -c ':FAIL$' "$checks" || true)
[ "$failed" -eq 0 ] && status=PASS || status=FAIL
printf 'HGVM_RESULT=%s TOTAL=%s FAILED=%s SCOPE=ISOLATED_X86_NOT_CUDY\n' "$status" "$total" "$failed"
sync
poweroff -f
