# CP01: offline inputs for the synthetic OpenWrt x86_64 lab

Dec 23, 2026 capture. This replaces the lab feed, not the gateway payload, firmware version or router configuration. This is not a router, REDMI, PassWall or recovery receipt.

## Why names and old hashes diverge

In the [25.12.5 release directory](https://downloads.openwrt.org/releases/25.12.5/), `packages/` links to the rolling `../packages-25.12/` feed. A versioned URL is not an immutable object. Both digitally authentic indexes specify the four package names at version 9.9-r2, but the original fixture lists 751 / 17565 / 50474 / 18916 bytes; the pinned new index lists 724 / 17537 / 50442 / 18885. The indexed package identities changed as well. The old bytes were not recovered from the checked sources. Do not mix the original index with current APKs, auto-accept changed hashes, remove signature checks or edit historical commits.

## Chain of evidence

1. The [OpenWrt v25.12.5 keyring recipe](https://github.com/openwrt/openwrt/blob/v25.12.5/package/system/openwrt-keyring/Makefile) pins source revision `f0670054fd3aa9616bcd8d0d0357a1a15c65b758` and archive SHA-256 `a8e0c09678109c576a54ed5101ac83131015533da899c10d9e276c200cf97b1b`. [Official source archive](https://sources.openwrt.org/openwrt-keyring-2025.12.10~f0670054.tar.zst).
2. Its OpenWrt Build System primary PGP fingerprint is `8A8BC12F46B836C0F9CDB36F1D53D1877742E911`; signing subkey `92C561DE55AE6552F3C736B82B0151090606D1D9`. Verify exact signers for image checksum list, feed index and APK public key. Both firmware hashes match their entries in the authenticated [target checksum list](https://downloads.openwrt.org/releases/25.12.5/targets/x86/64/sha256sums); unchanged from PR64.
3. [Index](https://downloads.openwrt.org/releases/25.12.5/packages/x86_64/packages/packages.adb) detached signature timestamp 2026-12-23 13:09:59 UTC. It also has an embedded APK index signature accepted by the image's own APK key. Each APK is authenticated **by its identity in this signed index**, not by a stand-alone APK signature. Checked both compressed-byte SHA-256 and actual native package extraction. Manifest `scripts/openwrt/cp01_feed.json` pins exact URLs, byte lengths and byte hashes; index identity hash is a different field. No third-party binaries are committed in this patch.
4. For historical crash scenarios, use the candidate's authenticated environment inputs and the immutable historical harness/payload as two separately recorded identities. This does not reproduce the original upstream package build bit-for-bit. If that distinction matters for a historical result, retain the original result as unverified, not green.

## Run

Linux x86_64, non-root, Python 3 standard library, GnuPG, GNU tar with zstd, and `debugfs` from e2fsprogs. No host package installation, router access, credential, root privilege, networked guest or scripts from APKs are required for native qualification. Use a **new** output directory.

```sh
python3 -B -m unittest discover -s tests -p test_cp01_feed.py -v
python3 scripts/openwrt/prepare_cp01_feed.py --output vm-inputs --native \
  --historical-index scripts/openwrt/fixtures/packages.adb
# For a replay the retained artifact is the only input; no network:
python3 scripts/openwrt/prepare_cp01_feed.py --source vm-inputs --output replay --native \
  --historical-index scripts/openwrt/fixtures/packages.adb
```

Actual native result: four packages installed into a temporary copy of the signed guest's package database by its own apk-tools 3.0.5, with scripts and hooks disabled. Negative checks: damaged APK payload rejected (rc 1, file integrity error); unsigned index rejected (rc 1); individually valid historical index with current APKs rejected on all four (rc 4, ADB integrity error). Stand-alone package verification also correctly has no separate signer. A failure only affects a disposable root; a native failure never publishes the staged inputs. Native package qualification does not replace networkless VM boots with full guest install/alternatives or the exact hosted CI matrix.

CI qualifies the bundle once with `--native`. The two-file public artifact contains
only `SHA256SUMS` and a sanitized `provenance.json` (candidate, manifest digest,
native verdict and native-log digest). No image, APK, keyring or raw log is
uploaded. Each VM worker downloads the receipt by immutable artifact ID from
the same workflow run, checks the manifest digest from the producer job,
authenticates its own copy from the official origins and verifies every input
against the receipt before QEMU. The three-day receipt is not a binary backup;
a rotated upstream file fails closed. For an offline replay use a separately
retained, owner-controlled copy with `--source`, without approving new pins.
A public mirror, corresponding sources, or a new release pin set is a separate
decision. These are lab-only inputs, not a firmware or production release.
