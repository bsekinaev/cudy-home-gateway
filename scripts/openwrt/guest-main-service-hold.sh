#!/bin/sh
# Disposable networkless x86 VM. Effects confined to cp09-worker and fixture-passwall2.
set -u
umask 077
[ "$(uname -m)" = x86_64 ] &&
  [ "$(cat /etc/hg-disposable-vm 2>/dev/null)" = HG_NETWORKLESS_OPENWRT_VM_V1 ] &&
  [ "$(cat /proc/1/comm)" = procd ] || exit 77
L=/etc/hg-vm-lab
E=/usr/lib/home-gateway/incidents.uc
mkdir -p "$L" || exit 77
checks="$L/cp09-checks"; : > "$checks"
check() {
    label=$1; shift
    if "$@" >"$L/cp09-check-output" 2>&1; then outcome=PASS; else outcome=FAIL; fi
    printf 'HGVM_CHECK=%s:%s\n' "$label" "$outcome" | tee -a "$checks"
    if [ "$outcome" = FAIL ]; then
        printf 'HGVM_DIAG=%s rc-or-assertion failed\n' "$label"
        sed -n '1,10p' "$L/cp09-check-output"
    fi
}
phase() { ucode -e 'import * as fs from "fs"; print(json(fs.readfile(ARGV[0])).phase)' "$S/main-intent.json"; }
count() { grep -c "^$2$" "$S/$1" || true; }
invoke() { HG_MAIN_FIXTURE_PROCD=1 HG_MAIN_FIXTURE_UPTIME=100 ucode "$E" /usr/bin/gateway "transaction-fixture-$1"; }
check offline_prerequisites apk --repositories-file /opt/hg-vm-lab/packages/repositories --no-network add coreutils-stat=9.9-r2 coreutils-timeout=9.9-r2
cat > "$L/main-passwall-fixture" <<'DRIVER'
#!/bin/sh
[ "$#" = 1 ] && [ "$1" = restart ] && [ "$(cat /etc/hg-disposable-vm)" = HG_NETWORKLESS_OPENWRT_VM_V1 ] || exit 77
s=$(cat /etc/hg-vm-lab/cp09-state)
case "$s" in /tmp/hg-main-fixture.cp09*) ;; *) exit 77;; esac
cat "$s/fixture-passwall2" >> "$s/requests" || exit 1
exec /etc/init.d/cp09-worker restart
DRIVER
cat > /etc/init.d/cp09-worker <<'SERVICE'
#!/bin/sh /etc/rc.common
USE_PROCD=1
start_service() {
    local state
    state=$(cat /etc/hg-vm-lab/cp09-state) || return 1
    procd_open_instance
    procd_set_param command /bin/sh /etc/hg-vm-lab/cp09-worker.sh "$state"
    procd_close_instance
}
stop_service() {
    local state
    state=$(cat /etc/hg-vm-lab/cp09-state) || return 1
    rm -f "$state/fixture-service-hash"
}
SERVICE
cat > "$L/cp09-worker.sh" <<'WORKER'
set -eu
s=$1
case "$s" in /tmp/hg-main-fixture.cp09*) ;; *) exit 77;; esac
value=$(cat "$s/fixture-passwall2")
printf '%s\n' "$value" >> "$s/launches"
printf '%s:%s\n' "$value" "$$" >> "$s/pids"
# Real worker rejection *after* launch, before digest. Not proof of no effect.
if [ "$value" = candidate ] && [ -f "$s/reject-trial" ]; then exit 1; fi
digest=$(sha256sum "$s/fixture-passwall2")
printf '%s\n' "${digest%% *}" > "$s/hash-next"
mv "$s/hash-next" "$s/fixture-service-hash"
exec /bin/sleep 120
WORKER
chmod 700 "$L/main-passwall-fixture" /etc/init.d/cp09-worker "$L/cp09-worker.sh"
wait_file() { i=0; while [ ! -s "$1" ] && [ "$i" -lt 12 ]; do sleep 1; i=$((i+1)); done; [ -s "$1" ]; }
fresh() {
    S="/tmp/hg-main-fixture.cp09$1"
    mkdir -m 700 "$S" || return 1
    export HG_NOTIFICATION_STATE_DIR="$S" HG_MAIN_CONFIG_FILE="$S/fixture-passwall2"
    printf '%s\n' "$S" > "$L/cp09-state"
    printf 'before\n' > "$S/main-intent.passwall2"; printf 'candidate\n' > "$S/main-intent.candidate"
    cp "$S/main-intent.passwall2" "$S/fixture-passwall2"
    before=$(sha256sum "$S/main-intent.passwall2"); before=${before%% *}
    candidate=$(sha256sum "$S/main-intent.candidate"); candidate=${candidate%% *}
    printf '{"schema_version":1,"id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","candidate":"trial","phase":"PREPARED","before_sha256":"%s","candidate_sha256":"%s"}\n' "$before" "$candidate" > "$S/main-intent.json"
    printf 'unchanged-sibling\n' > "$S/sibling"
    : > "$S/requests"; : > "$S/launches"; : > "$S/pids"
    /etc/init.d/cp09-worker start && wait_file "$S/fixture-service-hash" &&
      [ "$(cat "$S/fixture-service-hash")" = "$before" ] && [ "$(count launches before)" -eq 1 ]
}
instrument() {
    # Insert exactly one test-only barrier; original runtime remains untouched.
    case "$1" in
      after-ack) line='    if (!main_snapshot_matches(target, to) || !persist_main_fixture_phase(path, current, finished))' ;;
      before-effect) line='    if (!already_written) {' ;;
      *) return 1;;
    esac
    awk -v needle="$line" '$0 == needle {
      print "    if (fs.writefile(STATE_DIR + \"/cut-ready\", \"1\")) { fs.open(STATE_DIR + \"/cut-fifo\", \"r\"); exit(97); } // CP09_TEST_BARRIER"
    } { print }' "$E" > "$S/cut.uc"
    [ "$(grep -c CP09_TEST_BARRIER "$S/cut.uc")" -eq 1 ] &&
      grep -v CP09_TEST_BARRIER "$S/cut.uc" | cmp -s - "$E" &&
      mkfifo "$S/cut-fifo"
}
start_cut() {
    HG_MAIN_FIXTURE_PROCD=1 HG_MAIN_FIXTURE_UPTIME=100 ucode "$S/cut.uc" /usr/bin/gateway "transaction-fixture-$1" > "$S/first.out" 2>&1 &
    first=$!
    wait_file "$S/cut-ready"
}
kill_cut() {
    [ -s "$S/cut-ready" ] && [ "$(cat /proc/$first/comm)" = ucode ] && kill -KILL "$first" || return 1
    wait "$first" 2>/dev/null; [ "$?" -eq 137 ]
}
snapshot() {
    # Snapshot content and identity: no replacement with the same bytes,
    # no extra journal write, no new worker or sibling mutation.
    for file in main-intent.json fixture-passwall2 sibling requests launches pids fixture-service-hash; do
        if [ -e "$S/$file" ]; then
            stat -c '%i %s %Y' "$S/$file"
            sha256sum "$S/$file"
        else printf 'absent %s\n' "$file"; fi
    done
}
held() {
    op=$1
    reason=$2
    snapshot > "$S/before-hold"
    result=0
    service_env=${3-1}
    if [ "$service_env" = UNSET ]; then
        (unset HG_MAIN_FIXTURE_PROCD; HG_MAIN_FIXTURE_UPTIME=131 ucode "$E" /usr/bin/gateway "transaction-fixture-$op") > "$S/held" 2>&1 || result=$?
    else
        HG_MAIN_FIXTURE_PROCD="$service_env" HG_MAIN_FIXTURE_UPTIME=131 ucode "$E" /usr/bin/gateway "transaction-fixture-$op" > "$S/held" 2>&1 || result=$?
    fi
    snapshot > "$S/after-hold"
    [ "$result" -eq 75 ] &&
      ucode -e 'import * as fs from "fs"; let r=json(fs.readfile(ARGV[0])); exit(r.status=="HOLD" && r.reason==ARGV[1] && r.phase==ARGV[2] ? 0 : 1)' "$S/held" "$reason" "$(phase)" &&
      cmp -s "$S/before-hold" "$S/after-hold"
}
repeated() {
    for mode in watch restore apply verify watch; do held "$mode" SERVICE_UNCONFIRMED || return 1; done
}
after_apply() {
    [ "$(phase)" = APPLYING ] &&
      cmp -s "$S/main-intent.candidate" "$S/fixture-passwall2" &&
      [ "$(cat "$S/fixture-service-hash")" = "$candidate" ] &&
      [ "$(count requests candidate)" -eq 1 ] &&
      [ "$(count launches candidate)" -eq 1 ] &&
      [ "$(count requests before)" -eq 0 ]
}
after_restore() {
    [ "$(phase)" = RESTORING ] &&
      cmp -s "$S/main-intent.passwall2" "$S/fixture-passwall2" &&
      [ "$(cat "$S/fixture-service-hash")" = "$before" ] &&
      [ "$(count requests candidate)" -eq 1 ] && [ "$(count launches candidate)" -eq 1 ] &&
      [ "$(count requests before)" -eq 1 ] && [ "$(count launches before)" -eq 2 ]
}
check setup_apply fresh apply
check instrument_apply instrument after-ack
check acknowledged_apply start_cut apply
check one_apply_effect_before_kill after_apply
check sigkill_apply kill_cut
check apply_pending_after_crash after_apply
check hold_apply_same_and_opposite_paths repeated
check apply_never_reloaded_or_restored after_apply
held_despite_toggle() {
    for selector in 0 UNSET 1 bogus; do held watch SERVICE_UNCONFIRMED "$selector" || return 1; done
}
check durable_true_ignores_environment_toggle held_despite_toggle
# Foreign edit during unresolved operation must stay untouched and receive
# conflict classification, with no second effect or journal rewrite.
printf 'foreign-edit\n' > "$S/fixture-passwall2"
check hold_foreign_edit held watch STOP_CONFIG_CONFLICT
/etc/init.d/cp09-worker stop
check setup_restore fresh restore
check apply_before_restore invoke apply
check instrument_restore instrument after-ack
check acknowledged_restore start_cut restore
check one_restore_effect_before_kill after_restore
check sigkill_restore kill_cut
check restored_pending_after_crash after_restore
check hold_restore_same_and_opposite_paths repeated
check restore_never_reloaded_twice after_restore
# Corrupted/historical unknown mode on an already real interrupted service
# operation must not masquerade as bytes-only even if the caller changes env.
cp "$S/main-intent.json" "$S/known-service-pending"
set_mode() {
    cp "$S/known-service-pending" "$S/main-intent.json" || return 1
    ucode -e 'import * as fs from "fs"; let f=ARGV[0], d=json(fs.readfile(f)); if (ARGV[1]=="ABSENT") delete d.fixture_service; else d.fixture_service=json(ARGV[1]); fs.writefile(f,sprintf("%J",d));' "$S/main-intent.json" "$1"
}
hold_unknown_mode() {
    set_mode "$1" || return 1
    for selector in 0 UNSET 1; do
        for mode in watch restore apply verify; do held "$mode" SERVICE_UNCONFIRMED "$selector" || return 1; done
    done
}
check absent_service_field_never_terminal hold_unknown_mode ABSENT
check explicit_null_service_field_never_terminal hold_unknown_mode null
check string_service_field_never_terminal hold_unknown_mode '"true"'
check numeric_service_field_never_terminal hold_unknown_mode 1
cp "$S/known-service-pending" "$S/main-intent.json"
check unknown_mode_attempts_never_reloaded after_restore
/etc/init.d/cp09-worker stop
# Durable intent exists although this test can externally prove no invocation;
# coordinator cannot distinguish this case from unacknowledged effect.
check setup_before_effect fresh preeffect
check instrument_before_effect instrument before-effect
check cut_before_effect start_cut apply
before_effect() { [ "$(phase)" = APPLYING ] && cmp -s "$S/main-intent.passwall2" "$S/fixture-passwall2" && [ "$(count requests candidate)" -eq 0 ] && [ "$(count launches candidate)" -eq 0 ] && [ "$(count requests before)" -eq 0 ]; }
check no_effect_before_cut before_effect
check sigkill_before_effect kill_cut
check hold_on_ambiguous_intent_without_effect repeated
check no_effect_after_repeated_hold before_effect
/etc/init.d/cp09-worker stop
# Actual worker failure, not a crash, does not prove no effect. The worker did
# start, then rejected the candidate before publishing any loaded digest.
check setup_failure fresh failure
touch "$S/reject-trial"
reject_apply() { result=0; invoke apply || result=$?; [ "$result" -eq 70 ] && [ "$(phase)" = APPLYING ] && [ "$(count requests candidate)" -eq 1 ] && [ "$(count launches candidate)" -eq 1 ] && [ ! -e "$S/fixture-service-hash" ]; }
check reject_trial_after_effect reject_apply
check hold_rejected_trial repeated
check no_auto_restore_after_rejection sh -c '[ "$(grep -c "^before$" "$1/requests" || true)" -eq 0 ] && cmp -s "$1/main-intent.candidate" "$1/fixture-passwall2"' sh "$S"
/etc/init.d/cp09-worker stop
# Uninterrupted fresh invocation, including a distinct restore, stays live.
check setup_normal fresh normal
refusal_before_intent() {
    snapshot > "$S/before-refusal"
    rc=0
    HG_MAIN_FIXTURE_WINDOW=0 invoke apply || rc=$?
    snapshot > "$S/after-refusal"
    [ "$rc" -eq 70 ] && [ "$(phase)" = PREPARED ] &&
      cmp -s "$S/before-refusal" "$S/after-refusal"
}
check invalid_preflight_no_effect_before_intent refusal_before_intent
normal_round_trip() {
    invoke apply && [ "$(phase)" = APPLIED ] && invoke restore &&
      [ "$(phase)" = ROLLED_BACK ] && cmp -s "$S/main-intent.passwall2" "$S/fixture-passwall2" &&
      [ "$(cat "$S/fixture-service-hash")" = "$before" ] &&
      [ "$(count requests candidate)" -eq 1 ] && [ "$(count requests before)" -eq 1 ] &&
      [ "$(count launches candidate)" -eq 1 ] && [ "$(count launches before)" -eq 2 ]
}
check normal_apply_restore normal_round_trip
terminal_repeat() {
    snapshot > "$S/before-terminal"
    invoke watch && invoke watch && invoke restore || return 1
    snapshot > "$S/after-terminal"
    cmp -s "$S/before-terminal" "$S/after-terminal"
}
check terminal_replay_no_effect terminal_repeat
/etc/init.d/cp09-worker stop
# New bytes-only transactions must persist explicit false even in the service VM.
check setup_bytes_only fresh bytesonly
bytes_apply() {
    HG_MAIN_FIXTURE_PROCD=0 HG_MAIN_FIXTURE_UPTIME=100 ucode "$E" /usr/bin/gateway transaction-fixture-apply
}
bytes_mode_bound() {
    ucode -e 'import * as fs from "fs"; let d=json(fs.readfile(ARGV[0])); exit(index(keys(d),"fixture_service")>=0 && d.fixture_service===false && d.phase=="APPLIED" ? 0 : 1)' "$S/main-intent.json" &&
      cmp -s "$S/main-intent.candidate" "$S/fixture-passwall2" &&
      [ ! -s "$S/requests" ] && [ "$(count launches before)" -eq 1 ]
}
check bytes_only_apply bytes_apply
check explicit_false_is_durable bytes_mode_bound
# If explicit false is absent on old APPLIED in the VM, even expiry is
# insufficient proof that bytes-only restore is safe.
cp "$S/main-intent.json" "$S/known-service-pending"
check absent_applied_mode_holds hold_unknown_mode ABSENT
cp "$S/known-service-pending" "$S/main-intent.json"
# Simulate a known bytes-only pending restoration, distinct from an unknown
# service outcome; explicit false is a durable choice not upgraded by env=1.
ucode -e 'import * as fs from "fs"; let f=ARGV[0], d=json(fs.readfile(f)); d.fixture_service=false; d.phase="RESTORING"; fs.writefile(f,sprintf("%J",d));' "$S/main-intent.json"
check bytes_mode_toggle_cannot_enable_service held watch SERVICE_UNCONFIRMED 1
check malformed_selector_holds held watch SERVICE_UNCONFIRMED bogus
bytes_restore() {
    HG_MAIN_FIXTURE_PROCD=0 HG_MAIN_FIXTURE_UPTIME=131 ucode "$E" /usr/bin/gateway transaction-fixture-watch &&
      [ "$(phase)" = ROLLED_BACK ] &&
      cmp -s "$S/main-intent.passwall2" "$S/fixture-passwall2" &&
      [ ! -s "$S/requests" ] && [ "$(count launches before)" -eq 1 ]
}
check explicit_false_preserves_bytes_only_recovery bytes_restore
/etc/init.d/cp09-worker stop
total=$(wc -l < "$checks"); failed=$(grep -c ':FAIL$' "$checks" || true)
[ "$failed" -eq 0 ] && status=PASS || status=FAIL
printf 'HGVM_RESULT=%s TOTAL=%s FAILED=%s SCOPE=ISOLATED_X86_NOT_CUDY\n' "$status" "$total" "$failed"
sync
poweroff -f
