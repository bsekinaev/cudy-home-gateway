# CP13b: POSIX host transaction fixture, not a subscription executor

Run only on synthetic data in the host test suite:

```sh
python3 -m unittest discover -s scripts/transactions -p test_subscription_fixture.py -v
```

The test helper has no CLI, caller-supplied path, provider input, service command or
production entry point. It verifies the byte SHA of the committed CP05 canary
fixture, runs the existing CP12 ucode preview over that exact staged frame and
compares its public role-only result. The two complete synthetic role maps are
fixed expectations for this one fixture; they are not a second registry resolver.
CP12's `apply_allowed:false` remains unchanged. The test-only receipt binds the
fixed frame, both private synthetic file hashes, generation, mock operator,
policy, unique fixture operation, epoch and expiry; it is not authenticated consent.

A new mode-0700 directory under /tmp contains one mode-0600 configuration file
for all three roles, a cooperative lock and an intent file. Replacements use
a fresh same-directory file, fsync, rename and directory fsync. Tests perform
actual self-SIGKILL in forked fixture children after durable intent, after
configuration replacement before APPLIED, and after restoration before terminal
receipt. Repeat calls do not replace the target or reissue effects, and known
foreign bytes are preserved. Synthetic ACKs are exact operation/generation-bound
assertions, not network observations. CONFIG_RESTORED_SERVICE_UNCONFIRMED
records only restored fixture bytes, never recovered service.

Scope is one process-lifetime fixture with one cooperative lock and one fixed
role plan. Pending/unknown and lost trust yield HOLD, not automatic retry;
uncertain restoration likewise remains HOLD. No vendor reload, real LAN/REDMI
traffic, actual independent health proof, full CP12/provider input, authenticated
approval, physical boot/power failure, ENOSPC, real writer fence/ABA, or repeated
production operation is tested. CP04B and networked CP09/11 remain required.
This is not CP13 acceptance or permission to apply on a router.
