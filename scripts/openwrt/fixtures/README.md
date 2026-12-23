# Historical OpenWrt package index (negative control)

`packages.adb` in this directory is the original, unchanged signed index used by
the earlier OpenWrt 25.12.5 x86_64 LAB. Its SHA-256 is
`d0fe864ac61705f34e401099719ea3cf37625912eb3d54260a7cbcdcc8ae9126`.
The historical index authenticates successfully under the release APK key, but it
does **not** authenticate the current four-package set. The native CP01
preflight pairs it with the current APKs **only to verify rejection**. It is not
an input to the current guest install. Do not copy it into `vm-inputs`, update
it in place, or mix separately downloaded packages and index generations.

For the accepted set use [the pinned CP01 manifest](../cp01_feed.json) and
[the signed input preparation and replay instructions](../../../docs/openwrt/cp01-input-provenance.md).
The producer authenticates the matching index, the release signing key, the
image checksums and the package installation before any VM starts. The public
CI artifact contains only two text receipts, not OpenWrt images or packages.
Each worker fetches and checks the same exact upstream bytes; if upstream
rotates the files, CI stops before QEMU rather than accepting new pins.

Original index URL (contents may rotate):
https://downloads.openwrt.org/releases/25.12.5/packages/x86_64/packages/packages.adb
