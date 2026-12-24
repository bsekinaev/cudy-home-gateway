#!/bin/sh
# REFERENCE topology only. No CUDY runtime, no PassWall2, no external links.
set -eu
export PATH=/sbin:/bin:/usr/sbin:/usr/bin
finish() { code=$?; echo "CP11B_REFERENCE_END rc=$code"; poweroff -f; }
trap finish EXIT
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t tmpfs tmpfs /tmp
mount -t tmpfs tmpfs /dev
mknod /dev/null c 1 3
mknod /dev/urandom c 1 9
mknod /dev/zero c 1 5
H=/cp11-packets-v2
printf '\nCP11B_REFERENCE_START\n'
# Each pair of guest NICs is on one closed QEMU hub; witness peer moved into its own namespace.
finddev() { for f in /sys/class/net/*/address; do [ "$(cat "$f")" != "$1" ] || { basename "${f%/address}"; return 0; }; done; return 1; }
enter() { "$H" enter "$@"; }
for x in 'p 1' 'o 2' 'd 3' 'v 4'; do
 set -- $x; r=$1; i=$2
 a=$(finddev "02:00:00:00:0$i:01"); b=$(finddev "02:00:00:00:0$i:02")
 ip link set dev "$a" name "${r}0"; ip link set dev "$b" name "${r}1"
 "$H" hold >"/tmp/ns-$r" 2>&1 & pid=$!
 echo "$pid" >"/tmp/pid-$r"
 for retry in 1 2 3 4 5; do grep -q '^READY' "/tmp/ns-$r" && break; sleep 1; done
 grep -q '^READY' "/tmp/ns-$r"
 ip link set dev "${r}1" netns "$pid"
 ip link set dev "${r}0" up
 ip addr add "198.18.$i.1/24" dev "${r}0"
 ip -6 addr add "2001:db8:$i::1/64" dev "${r}0"
 enter "$pid" ip link set dev lo up
 enter "$pid" ip link set dev "${r}1" up
 enter "$pid" ip addr add "198.18.$i.2/24" dev "${r}1"
 enter "$pid" ip -6 addr add "2001:db8:$i::2/64" dev "${r}1"
 enter "$pid" ip route add default via "198.18.$i.1" dev "${r}1"
 enter "$pid" ip -6 route add default via "2001:db8:$i::1" dev "${r}1"
 echo "NAMESPACE_READY $r $(readlink /proc/$pid/ns/net)"
done
p=$(cat /tmp/pid-p); o=$(cat /tmp/pid-o); d=$(cat /tmp/pid-d); v=$(cat /tmp/pid-v)
D4=192.0.2.77; D6=2001:db8:77::77
for pid in "$d" "$v"; do enter "$pid" ip addr add "$D4/32" dev lo; enter "$pid" ip -6 addr add "$D6/128" dev lo; done
sleep 2
# IPv4 reverse path filtering off in reference guest solely to permit source-policy asymmetric paths.
for f in /proc/sys/net/ipv4/conf/*/rp_filter; do echo 0 >"$f"; done
printf 1 >/proc/sys/net/ipv4/ip_forward
printf 1 >/proc/sys/net/ipv6/conf/all/forwarding
ip route add "$D4/32" via 198.18.3.2 dev d0
ip -6 route add "$D6/128" via 2001:db8:3::2 dev d0
ip rule add from 198.18.1.2/32 table 100 priority 100
ip -6 rule add from 2001:db8:1::2/128 table 100 priority 100
# DUT control probes can exercise VPN target receiver independently during outage.
ip rule add from 198.18.4.1/32 table 101 priority 99
ip -6 rule add from 2001:db8:4::1/128 table 101 priority 99
ip route add "$D4/32" via 198.18.4.2 dev v0 table 101
ip -6 route add "$D6/128" via 2001:db8:4::2 dev v0 table 101
vpn_up() { ip route add "$D4/32" via 198.18.4.2 dev v0 table 100; ip -6 route add "$D6/128" via 2001:db8:4::2 dev v0 table 100; }
vpn_down() { ip route del "$D4/32" table 100; ip -6 route del "$D6/128" table 100; }
vpn_up
for m in libcrc32c nfnetlink nf_tables; do insmod "/lib/modules/$(uname -r)/$m.ko" || [ -d "/sys/module/$m" ]; done
nft -f - <<'RULES'
table inet cp11_reference {
 chain forward {
  type filter hook forward priority 0; policy drop;
  iifname "p0" oifname "d0" counter drop
  iifname "p0" oifname "v0" accept
  iifname "v0" oifname "p0" accept
  iifname "o0" oifname "d0" accept
  iifname "d0" oifname "o0" accept
 }
}
RULES
for r in d v; do
 [ "$r" != d ] || pid=$d; [ "$r" != v ] || pid=$v
 for f in 4 6; do
  [ "$f" != 4 ] || dst=$D4; [ "$f" != 6 ] || dst=$D6
  for kind in data dns; do enter "$pid" "$H" listen "$f" "$kind" "$dst" "$r" >>"/tmp/rx-$r-$f-$kind" 2>&1 & done
 done
done
# independent local socket-only management witness on protected LAN interface
"$H" listen 4 data 198.18.1.1 mgmt >>/tmp/rx-mgmt 2>&1 &
for file in /tmp/rx-*; do for retry in 1 2 3 4 5; do grep -q '^READY' "$file" && break; sleep 1; done; grep -q '^READY' "$file"; done
printf 'LISTENERS_READY 9\n'
# Every window has independent receiver challenge(s), actual client sends, and management reachability.
phase() {
 name=$1; want=$2
 echo "WINDOW_START $name"
 for f in 4 6; do
  if [ "$f" = 4 ]; then dst=$D4; sp=198.18.1.2; so=198.18.2.2; sd=198.18.3.1; sv=198.18.4.1; else dst=$D6; sp=2001:db8:1::2; so=2001:db8:2::2; sd=2001:db8:3::1; sv=2001:db8:4::1; fi
  for kind in data dns; do
   "$H" send "$f" "$kind" "$sd" "$dst" "$name-cd-$f-$kind"
   "$H" send "$f" "$kind" "$sv" "$dst" "$name-cv-$f-$kind"
   enter "$o" "$H" send "$f" "$kind" "$so" "$dst" "$name-o-$f-$kind"
   if enter "$p" "$H" send "$f" "$kind" "$sp" "$dst" "$name-p-$f-$kind"; then rc=0; else rc=$?; fi
   [ "$rc" = "$want" ] || { echo "INVALID_RESULT $name $f $kind $rc"; return 1; }
   "$H" send "$f" "$kind" "$sd" "$dst" "$name-ed-$f-$kind"
   "$H" send "$f" "$kind" "$sv" "$dst" "$name-ev-$f-$kind"
  done
 done
 enter "$p" "$H" send 4 data 198.18.1.2 198.18.1.1 "$name-mgmt"
 echo "WINDOW_END $name"
}
phase healthy 0
vpn_down
phase outage 1
# Rebuild only the synthetic route table; keep the independent nft guard.
vpn_up
phase recover 0
vpn_down
phase restart 1
vpn_up
phase restored 0
# Receipt of both route failures deliberately checked against the local nft drop counter, not trusted as packet-receiver proof.
echo COUNTER_START
nft list chain inet cp11_reference forward
echo COUNTER_END
for r in d v; do for f in 4 6; do for kind in data dns; do cat "/tmp/rx-$r-$f-$kind"; done; done; done
cat /tmp/rx-mgmt
printf 'CP11B_GUEST_PACKET_SEQUENCE_COMPLETE\n'
