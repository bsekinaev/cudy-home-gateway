# CP18b — Minimal fail-closed stable acceptance contract (implemented for review)

**Status:** schema-v2 checker implemented for review; no qualification. The
[release-acceptance.json](../../release-acceptance.json) remains BLOCKED;
no release, tag, change of owner authorization or live operation is implied.

## Gap and non-goals

The pre-v2 [acceptance.py](../../../scripts/release/acceptance.py) checked fourteen exact
keys, a runtime tree and reference syntax. A synthetic all-green schema-v1
record with plausible references could satisfy that former checker without HGREL or
HG-105 evidence. This does not mean the repository currently has such a
record. The objective is to prevent this omission, not replace HGDEPLOY2,
the CI system, the qualification-only archive or the owner acceptance process.
Do not make an offline JSON parser claim to authenticate GitHub or live devices.

## Schema-v2 delta

Retain every original gate name, scope and required PASS semantics. Never
infer new gate PASS from old schema v1. For every supported stable numeric triple, reject v1 with a
specific fail-closed reason (STABLE_ACCEPTANCE_SCHEMA); ordinary development
and qualification-only non-release artifacts keep their existing admission. Stable SemVer build metadata is
refused before archive creation until the protected qualification dialect
explicitly supports it; it cannot be treated as a prerelease.

Keep the old version, runtime_tree and gates fields. Add:

- qualified_source_sha and qualified_source_tree: full 40-hex immutable Git
  objects of the candidate actually qualified. Resolve the objects and its
  src subtree. Require that it is an ancestor of the release-source commit
  and that the only net difference is the regular tracked acceptance JSON
  itself. This avoids a self-referential Git commit hash while forbidding
  changes to runtime, workflow, tests or release tooling after qualification.
  Final-release exact-head CI and owner approval still happen before a tag.
- signum_source_sha: full 40-hex reviewed paired SIGNUM commit; no assumption
  that an older CI pin has the same behavior. The CUDY checker may validate
  identity syntax and consistent receipts but cannot resolve a remote repo.
- qualification_archive_sha256, input_manifest_sha256 and
  installed_receipt_sha256: exact qualification inner archive, authenticated
  input manifest and sanitized installed qualification-source receipt digests.
  The eventual release archive (different commit/possible timestamp) and its
  outer Actions artifact digest are independently recorded, not conflated.
- soak_evidence: strict UTC second timestamps; same installed runtime tree;
  sample cadence of 1–60 seconds; half-open complete time slots with duration
  divisible by cadence and expected count derived from elapsed duration,
  observed=count; zero unresolved gaps and critical violations. Minimum seven
  full days. Separate detection and recovery eligible and measured counts;
  measured count equals eligible; recovery eligibility cannot exceed detection
  eligibility. If an axis has zero eligible incidents, NOT_MEASURED and a null
  maximum are mandatory; otherwise PASS and maximum measured integer seconds
  ≤60 for detection or ≤120 for recovery (eligible working first reserve).
  At least one eligible detection requires the sanitized incident receipt
  digest. A different coverage or sampling rule requires separate approval.
  This enforces consistency, not authenticity or correct incident classification.
- All old and new gate rows use the same exact status/scope/reference,
  receipt_sha256/tested_source_sha/runtime_tree shape. Require these source
  and runtime identities to match the qualified source/runtime. Paired SIGNUM
  rows also name the exact signum_source_sha. Historical products' own tested
  source remains in the current run's external receipt and is not substituted
  for candidate identity. Keep public review/run references within the existing
  reviewed scheme; independently verified external SIGNUM run is linked from
  sanitized receipt.

| Additional gate (required, no default PASS) | Scope | CP evidence |
|---|---|---|
| writer_baseline | LIVE | CP00/04B and CP08, actual installed source/config context and owners/fences, unknown writers absent or blocked. |
| node_registry_config_integrity | ISOLATED_OPENWRT | CP05/06 real isolated integrity checks, independent role preservation. |
| health_recovery_evidence | ISOLATED_OPENWRT | CP07/09/10 durable fencing, false OK, bounded attempts and independent recovery, including interrupted-restart cases. |
| redmi_fail_closed_lab | ISOLATED_OPENWRT | CP11 IPv4, IPv6 and DNS independently, restart/failure and unaffected sibling roles. |
| redmi_fail_closed_live | LIVE | CP19 approved actual protected client IPv4, IPv6, DNS and no bypass. |
| subscription_lifecycle | ISOLATED_OPENWRT | CP12/13 loss of role/reserve, stage/apply/verify/rollback, foreign drift and unknown acknowledgement. |
| diagnostic_and_retention_limits | ISOLATED_OPENWRT | CP14/15 bounded diagnostics and journal capacity, durable gaps and open episodes. |
| independent_role_recovery_live | LIVE | CP19 separate actual client/service/control plane, practical approved roles and management; config restoration alone insufficient. |
| backup_restore_live | LIVE | CP16/19 separate physical owner-approved restore; not tested archive verification, sysupgrade persistence or config rollback. |
| signum_pair_lab | CROSS_REPO_LAB | CP17 exact paired native TLS, reachability/role/delivery/coverage, replay/auth/restart/capacity. |
| signum_direct_notification_live | LIVE | CP17 approved direct WAN observation with VPN unavailable; actual mobile OPEN and RECOVERED receipt on same episode, no protected-client leak. |

CP16 actual isolated restoration remains the original backup_snapshot_restore
gate; CP01–03 remain original ci_review and migration_boot_recovery gates.
They must be assessed against the updated
[CP18 checklist](../../reports/HGREL_CP18_QUALIFICATION_LEDGER.md).
No original gate is replaced by a weaker aggregate.

The exact additional-key map, receipt shape, unique JSON keys, allowed scopes,
full digest/source syntax and equality checks belong to the machine validator.
Receipt hashes and URLs establish what to review, not proof that the receipt
is authentic. The maintainer must separately retrieve and verify exact run
and private sanitized owner evidence; do not make a network call from
acceptance.py. Unknown/missing scope or malformed/inconsistent evidence, partial PASS,
bad JSON, stale source/tree, missing Git object, contradictory soak counts
or unverifiable source identities fail before archive creation.

## Test-first implementation and review sequence

1. Preserve original test fixtures and all fourteen keys. Add a RED synthetic
   all-green old v1 record; stable build must now fail, while nonstable and
   qualification-only routes retain their previous behavior.
2. Add strict v2 rejection cases: individually omit each old/new gate, change
   one scope, block one row, inject duplicates, use fake commit/tree/digest
   format, mismatched paired SHA, absent sanitized reference or receipt digest.
   No archive created. Add one explicitly synthetic valid v2 record (checker
   behavior only, never repository acceptance evidence).
3. Test real local Git source provenance: absent object; unrelated source;
   mismatch tree; different runtime; altered non-runtime CI/test/tooling;
   acceptance-only followup commit. Check only acceptance-only descendant
   can retain the reviewed source identity. The source commit cannot hash
   itself into its own ledger. Keep exact-head final CI mandatory outside this
   documentary gate.
4. Test soak: six days 23:59:59 rejects, seven complete days succeeds on
   synthetic full evidence; zero expected count, partial coverage, unresolved
   gaps, critical violation, mismatched installed tree, zero events with
   fabricated measured zero, and missing incident/SLO references reject.
5. Apply minimal changes to scripts/release/acceptance.py, the shared Git
   object reader in scripts/release/build.py (no replace refs or grafts), existing
   tests and a still-BLOCKED v2 template. Do not mark any real gate PASS.
   Re-run all release/qualification/owner-series and review affected CI.
   Existing candidate evidence stays outside the release checker until
   separately verified. Commit only to review branch; no tag, main merge,
   delivery, installation or deployment.

**Review stop for further changes:** if schema expansion requires accepting unverified remote
results, inventing availability evidence, or changing the approved incident
SLO/coverage rule, pause and agree an explicit contract before implementation.
