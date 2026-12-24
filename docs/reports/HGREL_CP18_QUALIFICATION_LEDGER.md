# HGREL — CP18 qualification ledger (working checklist, no release authorization)

**Decision: NO-GO for production and stable v1.0.0.** This is a separate
engineering checklist, not a release manifest, installation receipt, or owner
approval. It must not be used to set
[`release-acceptance.json`](../release-acceptance.json) to PASS.

## Immutable candidates and evidence boundaries

Snapshot 24.12.2026. Main is
`04b3d23bb5e793d93d390f4d55fb476d1c1dc7ff`; no deployment or merge.

| Candidate | Exact head | Scope at cutoff |
|---|---|---|
| [#66](https://github.com/bsekinaev/cudy-home-gateway/pull/66) | `1e3fdc34848076ac58fd3008a8f1dc27a8554220` | [Hosted run 51449471913](https://github.com/bsekinaev/cudy-home-gateway/actions/runs/51449471913): 16 of 19 jobs success, three owner VM jobs running at cutoff. Earlier local control 604 passed, 30 skipped. The candidate must not inherit releases or installed status from a historical tested SHA. |
| [#67](https://github.com/bsekinaev/cudy-home-gateway/pull/67) | `47879cdd73838a166f7e4649da93d377292a2789` | Stacked offline M2 review; team reported 68/68 targeted. Not an independent LIVE acceptance. |
| [#68](https://github.com/bsekinaev/cudy-home-gateway/pull/68) | `769cd843315a2a2da10c78bbc0c28ff6fb531a31` | Stacked CP07–10 review; team reported 76/76 transaction and 34/34 observation regressions. Hosted full qualification must be checked on the actual integrated final candidate. |
| [#69](https://github.com/bsekinaev/cudy-home-gateway/pull/69) | `f928b921f4bfad8f8db0d52a7cf76ef2af546fc2` | CP11a/12a/13 offline slices, 83/83 transaction and 43/43 selected observation checks independently executed; no actual routing or importer. |
| [#70](https://github.com/bsekinaev/cudy-home-gateway/pull/70) | `9e62c2fbd5a8f2ac53f0924be0b8abf85a668681` | Five independently reviewed CP14A/15/16A/17/18 slices. Stable checker now requires schema v2 with 25 BLOCKED actual rows; no stable/live decision. |

Reference tree for this checklist (before this documentation change):
`d41f0384279e2a7ba7cc29cbac09135e4b6b9366`, runtime subtree
`dd95dc876e4ef2cb3d581a7a8bf873089728d96f`.
No final candidate/installer digest is assigned. Privately validated snapshots,
synthetic policy models and historical VM reports do not identify installed
configuration, physical device, real network or service connectivity.

## Existing stable release gate — retain all fourteen rows

The machine checker is [acceptance.py](../../scripts/release/acceptance.py).
All 14 original and 11 additional rows in the selected source remain BLOCKED. The following column gives
the remaining proof, not a new verdict.

| Existing gate key | Scope | Remaining proof on exact candidate |
|---|---|---|
| `ci_review` | CI | Final candidate, required workflow/run/attempt/jobs, full CI and independent review, no inherited green status. |
| `migration_boot_recovery` | ISOLATED_OPENWRT | All applicable target reboot/crash scenarios, original historical product SHAs, current input manifest, no weakening. |
| `vtest_ownership_limits` | ISOLATED_OPENWRT | CP14A actual audited helper, bounded VM work, owned resources only, fresh evidence, no automatic routing writes. |
| `main_transactions_rollback` | ISOLATED_OPENWRT | CP09 and CP13 real guest crash/fencing/restore including runtime/LAN evidence, not merely restored fixture bytes. |
| `backup_snapshot_restore` | ISOLATED_OPENWRT | CP16 proof of complete inventory, isolated clean restoration and reboot verification, not only archive integrity. |
| `asata_writer_coordination` | ISOLATED_OPENWRT | CP08/09 protected-role isolation, cooperating writer discipline and negative external drift tests. |
| `installed_runtime_smoke` | LIVE | Owner-approved exact candidate installation and independent verified runtime/client receipt. |
| `telegram_delivery` | LIVE | CP14D actual approved receipt, not accepted API request. |
| `safe_actions` | LIVE | Separate approval and owner-reviewed confirmed bounded actions; no fault injection on healthy home router. |
| `sysupgrade_persistence` | LIVE | Separately approved maintenance; private verified backup, restore path, independent fallback, actual persistence evidence. |
| `lan_recovery` | LIVE | Independent LAN access established before authorized action and retained afterwards. |
| `reboot_restore` | LIVE | Separately approved reboot and repair proofs (configuration, runtime, client and management, not conflated). |
| `soak` | LIVE | Seven complete days CP20, exact unchanged installed runtime, coverage and incident/SLO ledger. |
| `owner_release_approval` | OWNER | Explicit decision after all old and additional HGREL/HG-105 gates, not inferred from permission for draft PRs. |

**Machine-gate gap addressed at the documentary level:** the schema-v2 checker
retains the fourteen original rows and requires eleven additional HGREL gates,
including the paired SIGNUM evidence, physical backup restoration and HG-105.
The blocked template has no actual receipts. A source/tree/hash or syntactically
valid reference does not authenticate a successful external run or owner receipt.
The [v2 contract](../superpowers/specs/2026-12-24-release-acceptance-v2-minimum.md)
requires separate review and verification of all evidence; no stable artifact
or live qualification is authorized here.

## Additional mandatory CP gates (do not equate implementations with closure)

| Card | Evidence currently available | Closure still requires |
|---|---|---|
| CP00 | Offline triage and status map; installed state unknown | Scoped owner read-only observation, date/time and source; no guessed incident cause. |
| CP01 | Signed matched feed replay; preflight success in #66 | Exact full final native/hosted receipt; if upstream rotates, stop; use strictly verified retained owner copy, not new pins. |
| CP02 | #66 isolated signed Ubuntu preparation and networkless smoke succeeded | Exact final versioned runner receipt; keep unsigned negative control. |
| CP03 | #66 16/19 interim; three owner jobs pending | Final 5 smoke flows and 14 crash legs with exact candidate/historical identities and input manifest. |
| CP04A | [Offline capability/writer map](../hgrel-offline-baseline-20261224.md) | Reconcile against current source after integration. |
| CP04B | BLOCKED, no live authorization | Approved read-only current physical baseline; record role/owner facts, missing evidence remains UNKNOWN. |
| CP05 | Staged registry model; synthetic only | Exact final regression, approved owner role membership imported privately before live use. |
| CP06 | Scoped validator; legacy scope unchanged | Actual reconciled config/ownership and independent effective-policy proof; config availability alone insufficient. |
| CP07 | Read-only evidence envelope and negative scope/freshness checks | No cross-role inference, freshness/context at exact final head; independent direct/MAIN/TORRENT/REDMI/live evidence. |
| CP08 | Reviewed coordinator ADR offline | Identify all real writers and fencing scope; foreign/unknown writer must block. |
| CP09 | Synthetic decision and transaction fixtures; two fresh networkless guest runs reproduced duplicate restart after ACK; fixture HOLD v2 subsequently verified 47/47 and baseline 86/86 in guest; no operation-ID-backed actual service acknowledgement | Actual guest durable-intent/crash/reboot matrix; never certify recovery from rollback hash. |
| CP10 | Pure HOLD/PROBE policy plus test-only durable reservation/kill/replay model (3 per episode, >=900s min cadence), no autoswitch | Actual bounded durable attempt reservation, cooldown across restart, independent role evidence; no restart storm. |
| CP11 | CP11a synthetic interpreter; CP11b real reference topology 125 sent, 117 received/replied, 8 blocked and zero forbidden receipts in two cold runs; candidate actual vendor route BLOCKED | Independent REDMI IPv4, IPv6 and DNS fail-closed lab, then separately approved real client receipts; existing non-REDMI traffic protected. |
| CP12 | CP12a stage-only model in #69, no downloader or authority | Private stage-only subscription model, loss of role/reserve/identity/drift rejected, memory/time bounds, no live subscription. |
| CP13 | Proposed ADR plus CP13b test-only durable temp artifact, SIGKILL and replay/refusal checks; no native importer | Approved coordinator design + durable isolated apply/verify/rollback test; no production writes. |
| CP14A–E | CP14A header-only refusal 60/60; CP14B–E local typed DNS and bounded Tailscale report tests, including wrong/mixed positives now UNKNOWN; external clients/DERP/delivery not qualified | Separate actual helper/runtime/client and delivery evidence; no real probe/send without approval; no network status by inference. |
| CP15 | Host journal cap/replay 8/8 and synthetic uptime retention 31/31; daily wall-clock anomaly (32 UTC buckets) and cross-boot overlap (120s counted over two 60s intervals) remain unqualified; actual flash/power-loss NOT_RUN | Bounded journal/queue, partial-write/reboot/capacity cases, open episode/fences retained, flash budget and visible coverage gaps. |
| CP16 | Host synthetic archive/empty destination suite 70/70; disposable OpenWrt native restore and two boots 20/20; coherent owner capture/physical sysupgrade not qualified | Private coherent capture and isolated actual restore; successful verify/list/backup not restoration. |
| CP17 | Exact pinned paired SIGNUM head `d29c3d4ea6fe090e3e0627b3fadcb67a3452344c`; native HTTP/TLS and synthetic retention reports | Exact pair rerun TLS/auth/ACK loss/replay/capacity/restart; separate approved direct WAN/VPS/iPhone real OPEN and RECOVERED receipts. |
| CP18 | Checklist prepared only, no final qualification | Final source/tree/runtime/digests, review and all required ledger links; preserve existing 14 gates and additional HGREL/HG-105. |
| CP19 | BLOCKED, no live authorization | Separate approved actual physical acceptance per scope (see gate sequence below). |
| CP20 | NOT_RUN | Seven complete days exact accepted runtime; gaps visible, no false OK or leak, no changed functional candidate; owner release approval. |

## Independent integration replay (interim, not release evidence)

- CP09 v2: local committed source `67a4d6513700d61ee6efc6b35c0e79e01851616f`, tree `863592b122caa5dd417a7798245521a06fe1bc9f`. Actual networkless `main-service-hold` 47/47 and baseline 86/86, zero guest NICs/host shares. Receipt SHA-256 `ce91b9e92ea1e35804a8d253846a06cd8e7c78c6c5463fc1bc2cae3a7040d4f6` and `fab227a8f28f8deb8f2e18e8852e8d722062d62061f87041b7b3d155ffef6596` respectively.
- CP16b: local committed source `65b638bca52cb7bc461b62cb7b9efa15c122b9cf`, tree `dd021101ca3cb4c2f0c52f05d6ad50c908a9819b`, actual guest restore and supervised cold boot 20/20, zero guest NICs/host shares. Receipt SHA-256 `8ecbfa74fd0d213dbf23bc064d8def8b73cdb4e693541db607122487d002a74d`.
- CP11b: independent replay of the exact reviewed reference runner produced two matching cold-run normalized receipts: 125 transmissions, 117 actual receiver marks and replies, eight local nft drops, zero forbidden receivers or external backends. Receipt SHA-256 `ad07ebaace2bee0df51edcba5bf21767003d6410fd502ba9afbc4a5bc0be701a`. This is a reference topology, not actual CUDY routing.

These are interim local checkouts, not published candidate SHA identities or authentication of external evidence. Re-run the final exact combined Git tree and independent live gates; no inherited PASS.

## QA and authorization sequence

1. Assemble independently reviewed branches in dependency order; lock the final
   source SHA, full tree, runtime subtree, paired SIGNUM SHA, guest input
   manifest, installer digest and per-file manifest. Regenerate evidence if
   any changes. Verify exact hosted run IDs, job/attempt, candidate/scenario
   SHA and artifact digests (outer Actions digest is not the inner archive hash).
2. Run full host regressions, original and new negative controls, Windows owner
   suite, isolated actual OpenWrt VM qualification and cross-repository TLS
   fixtures. List skips, blockers, unsupported scope, and follow-up. No
   historical result is evidence for a new tree. No stable tag.
3. **CP04B / owner approval A:** ask for a read-only physical baseline at an
   agreed time. Review actual identities/config generation, relevant writer
   inventory, private config/backup completeness, free disk/flash, power,
   independent owner-present LAN Ethernet/management access and known-good
   rollback anchor. Do not copy secrets into public evidence.
4. **CP19 / owner approval B onward:** ask separately for each concrete
   disruptive operation at its actual date/window and expected impact:
   installation, controlled service/config change, rollback, restore, reboot or
   upgrade. Explicit candidate, rollback package, private backup/hash/inventory,
   timeout and abort condition, independent LAN owner access and operator
   presence are prerequisites. Do not deliberately introduce failures on the
   household network. A read-only acknowledgement is not approval for writes.
5. For each authorized real scenario, record three different questions:
   were configuration bytes correct, did the service/runtime actually recover,
   and did the intended client operation succeed? A protected role must not
   bypass policy; separately verify IPv4, IPv6 and DNS; management remains
   accessible. Practical clients and delivery are separate receipts. SIGNUM VPS
   health and actual mobile delivery require their own permission and checks.
6. **CP20:** start only after all CP19 critical checks pass and owner accepts
   the exact installed runtime. Seven complete days: UTC start/end, coverage
   numerator/denominator and gaps, incidents and first eligible reserve,
   detection ≤60s and recovery ≤120s where the first working reserve is
   accessible; no event = NOT_MEASURED. Critical leak, false OK, lost management
   or history mismatch freezes release. Functional change resets the clock.
7. Only then request independent explicit release permission. Stable release
   remains NO-GO under current branch/CI-only authorization.

## Evidence-record template

Use one receipt per scenario, not one verdict for a system. Retain:

`card_id, requirement_ids, workflow_sha, candidate_sha, tested_source_sha,
tree, runtime_tree, input_manifest_sha256, run_id, attempt, job, environment,
case_id, expected, actual, status, reason, started_utc, ended_utc, scope,
evidence_ref, reviewer, next_action`.

Scopes: OFFLINE, HOST, ISOLATED_OPENWRT, SYNTHETIC_TLS, LIVE, OWNER.
Statuses: IMPLEMENTED (code only), PASS (executed invariant), FAIL, BLOCKED
(not executed due to prerequisite), NOT_RUN, UNKNOWN (inadequate observation).
No raw addresses, config bodies, tokens, private subscription, backup entries
or credentials in public evidence.
