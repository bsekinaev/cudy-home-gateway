#!/bin/sh
# CP16 synthetic host-admitted backup -> private x86 guest tree -> reboot.
# No active config, owner backup, real service, network or host mount is restored.
set -u
umask 077
[ "$(uname -m)" = x86_64 ] &&
  [ "$(cat /etc/hg-disposable-vm 2>/dev/null)" = HG_NETWORKLESS_OPENWRT_VM_V1 ] &&
  [ "$(cat /proc/1/comm)" = procd ] || exit 77

F=/opt/hg-vm-lab/cp16
L=/etc/hg-vm-lab/cp16
checks="$L/checks"
complete="$L/complete"
partial="$L/partial"
refuse="$L/refuse"

check() {
    label=$1; shift
    if "$@" > "$L/output" 2>&1; then outcome=PASS; else outcome=FAIL; fi
    printf 'HGVM_CHECK=%s:%s\n' "$label" "$outcome" | tee -a "$checks"
    if [ "$outcome" = FAIL ]; then
        printf 'HGVM_DIAG=%s failed\n' "$label"
        sed -n '1,6p' "$L/output"
    fi
}
empty_private() {
    [ ! -L "$1" ] && [ -d "$1" ] && [ "$(stat -c '%a:%u' "$1")" = 700:0 ] &&
        [ -z "$(ls -A "$1")" ]
}
admitted() {
    local digest
    digest=$(sha256sum "$1") || return 1
    [ "${digest%% *}" = "$(cat "$F/approved.sha256")" ]
}
restore_fixture() {
    # Fixed paths, no arbitrary command line or target; admitted digest only.
    case "$2" in "$complete"|"$partial"|"$refuse") ;; *) return 1;; esac
    empty_private "$2" && admitted "$1" || return 1
    tar -xzko -f "$1" -C "$2"
}
reject_archive() {
    ! restore_fixture "$1" "$refuse" && empty_private "$refuse"
}
check_tree() {
    local root=$1 name mode target actual
    [ ! -L "$root" ] && [ -d "$root" ] && [ "$(stat -c '%a:%u' "$root")" = 700:0 ] || return 1
    (cd "$root" && sha256sum -c "$F/files.sha256") || return 1
    while read -r mode name; do
        [ ! -L "$root/$name" ] && [ "$(stat -c '%a:%u:%g' "$root/$name")" = "$mode:0:0" ] || return 1
    done < "$F/modes.txt"
    while read -r name target; do
        [ -L "$root/$name" ] && [ "$(readlink "$root/$name")" = "$target" ] &&
          [ "$(stat -c '%u:%g' "$root/$name")" = 0:0 ] || return 1
    done < "$F/links.txt"
    # BusyBox find does not follow symlinks by default. Never dereference vtest.
    (cd "$root" && find . -mindepth 1 | sed 's|^./||' | sort) > "$L/actual-tree"
    cmp -s "$L/actual-tree" "$F/tree.txt"
}
worker_ready() {
    local i=0
    while [ ! -s /tmp/hg-cp16-ready ] && [ "$i" -lt 20 ]; do
        sleep 1
        i=$((i+1))
    done
    cmp -s /tmp/hg-cp16-ready "$complete/etc/home-gateway/state/cp16-fixture.json"
}
worker_running() {
    ubus -S call service list '{"name":"cp16-lab-worker"}' |
        ucode -e 'import * as fs from "fs"; let s=json(fs.stdin.read("all")); exit(s?.["cp16-lab-worker"]?.instances?.instance1?.running === true ? 0 : 1);'
}
worker_install() {
    cat > /etc/init.d/cp16-lab-worker <<'SERVICE'
#!/bin/sh /etc/rc.common
START=98
USE_PROCD=1
start_service() {
    [ "$(cat /etc/hg-disposable-vm 2>/dev/null)" = HG_NETWORKLESS_OPENWRT_VM_V1 ] || return 77
    # Never execute restored unknown init links. Only explicitly generated worker
    # after checking actual fixture file digests.
    (cd /etc/hg-vm-lab/cp16/complete && sha256sum -c /opt/hg-vm-lab/cp16/files.sha256) >/dev/null 2>&1 || return 1
    procd_open_instance
    procd_set_param command /bin/sh /etc/hg-vm-lab/cp16/complete/usr/lib/home-gateway/cp16-worker.sh
    procd_close_instance
}
SERVICE
    chmod 700 /etc/init.d/cp16-lab-worker &&
       /etc/init.d/cp16-lab-worker enable &&
       /etc/init.d/cp16-lab-worker start
}
interrupted_partial() {
    # Explicit inter-phase interruption: kill our own shell after one selected
    # fixture member is extracted, before the complete restore was authorized.
    # This is not a mid-write tar/power-loss claim.
    mkfifo "$L/interruption-fifo" || return 1
    (
        admitted "$F/approved.tar.gz" && empty_private "$partial" || exit 1
        tar -xzko -f "$F/approved.tar.gz" -C "$partial" etc/config/network || exit 1
        printf 'partial\n' > "$L/partial-ready"
        read -r unused < "$L/interruption-fifo"
    ) &
    local child=$! i=0 rc=0
    while [ ! -s "$L/partial-ready" ] && [ "$i" -lt 10 ]; do sleep 1; i=$((i+1)); done
    if [ ! -s "$L/partial-ready" ]; then
        kill "$child" 2>/dev/null || true
        wait "$child" 2>/dev/null || true
        return 1
    fi
    kill -KILL "$child" || return 1
    wait "$child" 2>/dev/null || rc=$?
    [ "$rc" -eq 137 ] && [ -f "$partial/etc/config/network" ] &&
      [ ! -e "$partial/usr" ] && ! restore_fixture "$F/approved.tar.gz" "$partial" &&
      sha256sum "$partial/etc/config/network" > "$L/partial.sha256"
}
partial_unchanged() {
    [ -s "$L/partial-ready" ] && [ ! -e "$partial/usr" ] &&
        sha256sum -c "$L/partial.sha256" &&
        ! restore_fixture "$F/approved.tar.gz" "$partial" &&
        sha256sum -c "$L/partial.sha256"
}
unrelated_unchanged() {
    sha256sum -c "$L/unrelated.sha256" && [ ! -e "$L/PUBLIC-ESCAPE" ] &&
      [ ! -e /etc/hg-vm-lab/PUBLIC-ESCAPE ]
}
deny_repeat() {
    ! restore_fixture "$F/approved.tar.gz" "$complete" && check_tree "$complete"
}
new_boot() { [ "$(cat /proc/sys/kernel/random/boot_id)" != "$(cat "$L/boot-id")" ]; }
if [ ! -e "$L/boot-id" ]; then
    mkdir -p /etc/hg-vm-lab && mkdir -m 700 "$L" || exit 77
    mkdir -m 700 "$complete" "$partial" "$refuse" || exit 77
    : > "$checks"
    check native_prerequisites apk --repositories-file /opt/hg-vm-lab/packages/repositories --no-network add coreutils-stat=9.9-r2
    sha256sum /etc/config/network /etc/config/firewall /etc/config/dhcp > "$L/unrelated.sha256"
    check admitted_archive_digest admitted "$F/approved.tar.gz"
    check corrupt_refused_before_extract reject_archive "$F/corrupt.tar.gz"
    check traversal_refused_before_extract reject_archive "$F/traversal.tar.gz"
    check different_archive_refused_before_extract reject_archive "$F/different.tar.gz"
    check interrupted_partial_no_reuse interrupted_partial
    check native_restore_into_empty_root restore_fixture "$F/approved.tar.gz" "$complete"
    check exact_files_modes_links_before_reboot check_tree "$complete"
    check repeated_restore_refused deny_repeat
    check unrelated_configuration_untouched unrelated_unchanged
    check fixture_service_installed worker_install
    check fixture_service_reads_restored_state worker_ready
    check fixture_service_procd_running worker_running
    cat /proc/sys/kernel/random/boot_id > "$L/boot-id"
    sync
    printf 'HGVM_REBOOT=REQUESTED\n'
    reboot -f
    exit 0
fi
check guest_boot_changed new_boot
check exact_files_modes_links_after_reboot check_tree "$complete"
check interrupted_partial_preserved partial_unchanged
check no_overwrite_after_reboot deny_repeat
check unrelated_configuration_after_reboot unrelated_unchanged
check boot_service_reads_restored_state worker_ready
check boot_service_procd_running worker_running
/etc/init.d/cp16-lab-worker stop
total=$(wc -l < "$checks"); failed=$(grep -c ':FAIL$' "$checks" || true)
[ "$failed" -eq 0 ] && status=PASS || status=FAIL
printf 'HGVM_RESULT=%s TOTAL=%s FAILED=%s SCOPE=ISOLATED_X86_NOT_CUDY\n' "$status" "$total" "$failed"
sync
poweroff -f
