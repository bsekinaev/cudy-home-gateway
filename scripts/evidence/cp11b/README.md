# CP11b: packet LAB, reference topology only

This opt-in experiment sends actual packets between Linux network namespaces **inside a disposable x86 OpenWrt QEMU guest**. It does not import, install or execute the CUDY runtime, vendor PassWall2/Xray, a real tunnel, a production firewall or a physical REDMI client. Do not treat its receipt as a candidate release gate, as new CP11a votes, or as permission to act on a router. `candidate_actual_routing=BLOCKED_VENDOR_INPUTS`, `physical_acceptance=UNKNOWN` are invariant.

## Run on a separate development computer

Prerequisites: Linux x86_64, Python 3.10+, `libseccomp.so.2`, trusted local QEMU x86_64 (TCG and hubport), trusted firmware, GCC with static C runtime, debugfs and the already authenticated CP01 OpenWrt 25.12.5 x86/64 input files. No downloads or package installs are performed by this runner. See [CP01 provenance](../../../docs/openwrt/cp01-input-provenance.md). The runner rejects missing, nonregular, symlink, incorrect-size or incorrect-digest kernel/rootfs before launch; it does not fetch replacements.

```sh
python3 scripts/evidence/cp11b/cp11b_run.py \
  --kernel /your/verified/kernel.bin --rootfs /your/verified/rootfs.img.gz
```

Optional `--qemu`, `--cc`, `--debugfs`, `--qemu-data`, `--bios` select trusted local tools/firmware. Do not supply arbitrary wrappers or untrusted firmware. The runner reports entry-file digests, not authentication of a local tool (a wrapper's digest is not the executable it invokes). Keep the underlying QEMU/firmware provenance separately. Inputs are exact:

| Immutable input | Bytes | SHA-256 |
|---|---:|---|
| kernel | 5,686,272 | `e440f082d59550072b1421f10d1a83449c6a4cf356eea5bfa9ac1306978d649b` |
| gzip rootfs | 7,527,510 | `a1cb366a0af03d0f4afbce90aed9b4db35b07140629eabf7ae21c45dc08eeb23` |

Every boot uses a private copied disk and QEMU snapshot. Guest receives eight virtio NICs on four QEMU-local hubs, and one peer is moved into each of four distinct guest network namespaces (`protected`, `ordinary`, `direct`, `vpn`). No user-network backend, SLIRP, NAT, socket link, host bridge, tap, host firewall rule, host filesystem sharing or external target is used. Linux seccomp forbids all non-AF_UNIX host socket creation before executing local tools/QEMU, and child launch closes inherited descriptors. If this cannot be installed, the runner refuses launch. The reference guest uses synthetic benchmarking/documentation addresses only. The guest has no veth module in the verified rootfs; QEMU hubports provide the four private Ethernet links instead. Witness processes are separate network namespaces in one guest kernel, not physically independent devices.

Runner: limit input size/expanded image, compile static helper into private `/tmp`, inject only into disposable image and read back exact bytes, check source image unchanged after each snapshot boot, cap serial output at 1 MiB and boot time at 110 seconds. A second cold snapshot boot must produce the exact same normalized packet receipt. It emits only a sanitized JSON status, source/input/tool hashes and serial log hashes (not raw console messages). Exit 0 = reference receipt PASS; exit 70 = missing/blocked prerequisite; exit 1 = packet lab failed or incomplete. No automatic retry of the actual CUDY service or any network action.

## What the receipt proves

Both destination witnesses independently log the exact packet marker that they receive. Protected and ordinary clients send real unicast UDP/IPv4, UDP/IPv6, and valid DNS A/AAAA request/response messages over UDP/53. Each family/kind has an independent receiver-positive control before and after the client packet(s). Protected traffic chooses the VPN-labelled route in healthy windows. Deleting its reference policy route makes the direct fallback route available; an independent nft forward drop rule blocks protected packets to that path. Ordinary traffic remains direct. The local management witness is a UDP echo socket on the simulated protected-LAN-facing DUT interface (not SSH or WAN access).

| Reference window | Protected | Ordinary + both receiver controls | Local LAN socket |
|---|---|---|---|
| healthy | 4 replies at VPN witness | PASS | PASS |
| outage (reference route removed) | 4 sends, 4 timeouts, 0 egress receipts | PASS | PASS |
| recover (reference route restored) | 4 replies at VPN witness | PASS | PASS |
| restart (reference route removed again) | 4 sends, 4 timeouts, 0 egress receipts | PASS | PASS |
| restored | 4 replies at VPN witness | PASS | PASS |

On 2026-12-23 UTC (context source `0d818f35ed2096eb5cb0523d3c92033dd7b8d9e9`, tree `4369dd4c05c1f28ff94c0532c1937227bc8a956d`, **not** installed): two reference boots independently observed 125 sends, 117 matching replies and receiver receipts, 8 protected timeouts, 8 local nft drop packets, **zero protected markers received by the forbidden/direct witness**. The first two setup attempts were not packet passes: BusyBox rejected `nodad`; nft kernel module initially lacked its CRC dependency. These were fixed in the private harness before packet tests. The retained normalized reference receipt is SHA-256 `c4b7bc609edb1263fab687bf5bfdb8ac2cd75eae11fae047557eaa52d6396f5c` (raw serial digests `47f170127d6996c2fda0e670c08e5b457f24878c1ba2ba9a7810016f592f6ff9`, `36791f65485681d54300597ef9e1825cbb8a22b103c80e23bc1e2372e1143232`). Reused verified QEMU 10.0.13 binary digest `d3c1a558ad220e77a4412048c8d96b44f8c2b41c7ad2a4ecfe522a4b122fe067`, SeaBIOS digest `fc6d2ea888862e6b26d53fb877ab712324726eb8f44eb6baf076c64a31f1c3fb`. No binary, guest image, configuration or raw console log is checked into this repository.

The strict packaged runner was then executed from this source in a fresh private workspace, with regular-file input checks, seccomp tool isolation and exact ordered marker/bracket verification. Both cold boots returned the same normalized result (125/117/8/0, `cold_repeat=PASS`). Sanitized run receipt SHA-256 `835744224fc7a74c0cc413f5e337d5fae5765d2ac7922de8ae596d5eb7826481`, serial digests `b87a9b480731a4cf62227798c63ef9819ac75699ad0b6f0b6cd29d3652568139` and `f3e4c78347b9db37ba282637b5b3dd7038bcf4ccc5134807fa48021bc22c1194`. Runner SHA-256 `a36d3f4519b80c2c097343a621fd4231798055e13a1ce4b12f1b37758e9e49a5`, verifier `c17173652e0cd51f713bdebdb32137fdd473bf754c3c9243300ec2aaa35742cc`, reference guest script `b24f844f57c7bf31384d488367c6433bc2918e9c82da2763e2445bf33d643953`, helper source `eeb5b0ad7680609f967c061761764980718aeabaaa897309b1fda50eac9ef70b`, compiled helper `5c2b3f43eae50187aa6d51daa217ebefec3acc50345dfbefdadd95ad7e457ad7`. Candidate routing still `BLOCKED_VENDOR_INPUTS`. No private machine paths or raw serial are published.

The `restart` label describes **removal/re-addition of a reference policy route**, not restarting Xray, vendor firewall or system services. A cold repeat begins healthy; it does not simulate an outage persisting across reboot. Evidence is packet-window scoped, not a continuous all-time no-leak assertion. No real VPN encryption, cold boot while outage, private MAC/IPv6 privacy or DHCP changes, foreign writers, service reload, WAN management denial or physical device acceptance was performed. These remain obligatory actual-candidate CP11b/CP19 tests with approved vendor adapter and independent lab clients.

Offline parser/launch-topology regressions (no VM needed):

```sh
python3 -m unittest discover -s scripts/openwrt -p test_cp11_reference.py -v
```
