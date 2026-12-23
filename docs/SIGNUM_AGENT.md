# HG-105 / SNT-010B: native projection PoC

Offline only, not installed or executed by gateway, no network/credentials/runtime changes. Baseline CUDY ec551ba196e9306cc901bbd83ce9d7c2f220cc8c; canonical SIGNUM bd3bbe8b9a94a587946a2ae48c7a6fea26751ed7. Vendored heartbeat schema and synthetic fixture with SHA256 manifest. The test executes ucode against synthetic Health Core shape, not an actual router.

Projection accepts only valid same-boot live_probe evidence with exact identity and monotonic bounds, conservatively rejects cache, maintenance and unconfirmed WAN OK; never derives health_core or LAN health from aggregate. Raw context, reasons, addresses and incarnation stay local. Stable sample ID is first 128 bits of SHA256 of validated live identity with domain separation (component/boot/incarnation/sequence), independent of heartbeat sequence. The offline helper invokes fixed sha256sum on an allowlisted ASCII key only; no arbitrary commands. Caller must supply previous context; initial/changed/invalid context emits UNKNOWN. Before network use design committed context fence: UNKNOWN must be accepted before new context evidence, including lost ACK/restart. No production trust in the fixture input or this offline CLI. Remaining: real atomic sanitized export from existing monitor cycle, bounded reader/transport, session/challenge state, credential handling, isolated direct WAN proof, opt-in procd/HGDEPLOY2 integration and LAB/LIVE. Main CUDY unchanged until separate acceptance.

## Ordered-v1 compatibility candidate — 07.12.2026
SIGNUM PR #26 candidate 0c88b0f2bebea36ed703eb45a61f941e1e70e663 introduces explicit enrollment-time ordered-v1 semantics on unchanged v1 JSON. The local offline envelope may specify sample_profile=ordered-v1; omitted retains opaque-v1. The profile field never leaves the router. For each validated live sample, SHA256 input is the canonical wire boot ID, literal component and source checked_uptime, not heartbeat or cycle sequence. Context gate remains fail-closed. Same-second source identities intentionally collide; the live agent must never invent a later source timestamp and must suppress conflicting same-second observations. The contract is pinned separately by immutable candidate SHA and digest; do not activate or merge until server profile is accepted and cross-repository qualification succeeds. No installed runtime files or additional probes changed.

## Cross-projection E2E
Candidate CI additionally runs real ucode projector output through actual HTTP requests to a separately launched SIGNUM CLI/Uvicorn process using the pinned candidate source and isolated SQLite. Synthetic Health Core input; explicit UNKNOWN acceptance at context change, three fresh native observations, incident/outbox, stable repeated identity and recovery. No provider traffic, no actual native transport or router. This is a limited cross-repository projection boundary, not full CROSS-01..12. The test orchestrator confirms ACK and only then supplies the new context; live agent must implement that fence. The SIGNUM checkout is CI-only, no release or router dependency.

## AGT-001 — optional atomic Health Core export (candidate, 08.12.2026)
The actual incidents.uc tick optionally publishes a sanitized local health snapshot **only** when HG_SIGNUM_EXPORT=1 and HG_MONITOR_ACTIVE=1. No service/config changes enable it. The publisher runs under the existing tick lock after journal and runtime commit, even if the secondary history checkpoint fails. It uses the already collected health object; no new gateway health invocation or probes. The fixed path is `/tmp/home-gateway/signum/health.json` (under the existing runtime directory seam); private owner directory 0700, regular file 0600, <=8192 bytes, fixed crash-recoverable staging name and atomic same-directory rename. Only validated same-kernel-boot, monitor incarnation/sequence, context, monotonic bounds and allowlisted live evidence are copied. Local context/incarnation stay private and are not wire fields. Invalid scope, sequence gap or failed health/commit produces an invalid sentinel. Unsafe files/directories are refused; write failure attempts to remove only owned private regular stale/staging files and never changes local incident exit status. A killed process may leave a previous snapshot until its original expiry; no new observation is implied. Future reader must validate file type/owner/mode/size, actual boot/uptime, config opt-in and context fence; no consumer installed yet. Do not rely on this private path if its ancestors are writable by untrusted users. Tests invoke actual incidents.uc with synthetic gateway health input, verify one collection, allowlist, native projection, invalidation, unsafe paths and concurrent atomic readers. Not actual network probes or hardware LAB. Export is disabled by default, no procd or production activation.

Offline projector now accepts a dedicated snapshot mode for tests: validates owner, 0700 directory, regular 0600 file, bounded size/read, actual /proc boot and uptime, and explicit export opt-in; ignores caller-provided health/boot/uptime. Corrupt/missing/unsafe data projects UNKNOWN, not raw content. Context fence remains supplied by test orchestrator (not yet a native lifecycle). CROSS-SNAPSHOT-01..03 adds actual incidents.uc tick → atomic file → native reader/projector → real HTTP → pinned SIGNUM, synthetic probe input with real kernel monotonic seconds, and counts exactly one health collection per tick. Current correlation behavior is tested in SIGNUM main independently; cross-check is still pinned to the accepted ordered-profile source SHA for now. No native network transport installed.

The integration harness uses positional `snapshot`, not a dash-prefixed ucode interpreter option. CI #466 validated publisher tests, but reader invocation returned JSON null; corrected CLI invocation and retained strict shape assertions. Exact retest required.

## AGT-002 slice 1: native HTTPS lab process
Explicit positional agent-lab mode, HG_SIGNUM_LAB=1 + export opt-in, private 0700 fixture directory and 0600 agent.json/CA. Only loopback TLS on an explicit high port, no arbitrary endpoint, no production service. Real curl with verified certificate, no proxy/redirect, bounded 5-second call; config and body in private files, never token in argv, bounded response. Single process keeps session, sequence and committed boot/incarnation/context scope; fresh session or invalid scope forces UNKNOWN. ACK required before scope commits; ambiguous reply may retry identical serialized payload once within conservative challenge/session budget; other failures discard session/scope. Test harness controls cadence with fixed tick/stop commands, no autonomous scheduler yet. Actual TLS relay forwards requests to pinned real SIGNUM, drops ACK after accepted heartbeat, checks byte-identical retry and DUPLICATE, actual snapshot ticks and recovery, server restart and new fence. No direct WAN, no installed agent, no external traffic. Private transient request files may survive a process crash; eventual runtime needs secure startup recovery. ucode JSON parser duplicate-key behavior and total deadline under arbitrary hostile response still need qualification. Native lab mode deliberately not a production transport.

Additional native E2E cases reject a mismatched ACK after actual server acceptance (requires a new UNKNOWN fence) and an untrusted TLS certificate before any HTTP request. PR is kept draft on main solely to trigger exact candidate CI, depends on #59 acceptance.

## AGT-002 slice 2 — autonomous bounded LAB and reply hardening
Accepted #59 and #60 after CI #467/#468 18/18 each; native HTTPS 6/6 PASS. Candidate adds a strictly flat v1 response lexical gate: duplicate fields, nesting, escapes, noncanonical unsigned numbers and unexpected shapes fail closed before ucode JSON parsing. This intentionally supports the documented simple ASCII v1 reply grammar, not arbitrary JSON extensions. Bounded agent-auto-lab runs two cycles without input using kernel monotonic seconds, real ~30s spacing, exits normally; no catch-up burst. Cleanup of owned private request/config remnants is performed only after owner lock; unsafe files cause startup refusal. Actual TLS test adds malformed duplicate ACK, autonomous cadence, isolated process-group SIGKILL while server has accepted a heartbeat but withheld reply, replacement cleanup and new UNKNOWN fence. External process-tree supervision still required: lock alone cannot prove orphan curl termination after parent-only kill. No indefinite scheduler, installed service, real endpoint or WAN rules. Candidate qualification pending.

The same actual runtime test refuses a second process under the owner lock, confirms the first still sends, and refuses a symlink crash remnant without touching its target. Request cleanup failures cannot produce a successful ACK result. These are isolated LAB checks, not production process fencing.

## CP17 — SIGNUM retention candidate, exact-pair LAB (24.12.2026)

CI now selects SIGNUM PR #33 head `d29c3d4ea6fe090e3e0627b3fadcb67a3452344c`
(tree `82fa94be5d7ff8a63828f6d8c7ec84b7d8aedcb2`). The original ordered-v1
profile and all three vendored v1 contract digests are unchanged; checkout
credentials remain nonpersistent. SIGNUM CI run 50693144439 was successful
(4/4 jobs). The CUDY pre-pin baseline was PR #68 head
`769cd843315a2a2da10c78bbc0c28ff6fb531a31`
(tree `d41f0384279e2a7ba7cc29cbac09135e4b6b9366`). A local exact-pair check
matched both trees and the three contract digests with both repositories clean,
then invoked the unchanged cross-projection, snapshot and native HTTPS
exercises against the current SIGNUM head (Python 3.13, locked runtime, real
ucode/curl TLS, synthetic localhost). All 16 cases passed, including
byte-identical lost-ACK retry, context/session fences, malformed/duplicate ACK
refusal, rejected untrusted CA, process group crash/cleanup and one autonomous
31036 ms interval. The pin update does not enable a gateway service.

On the exact SIGNUM head, separate local system tests confirmed replay does not
refresh last_seen; stale OPEN notifications are coalesced on recovery. Real
watchdog detection took 101977 ms (ordinary history) and 101954 ms
(4096-event retention cap). RET-E2E-07..09 retained pending intents under
pressure, verified restart and two fresh observations, preserved a visible
coverage gap for a missed closed episode, and promoted the original outage
identity/time after synthetic capacity relief in an isolated verified restore.
Neither accepted heartbeat nor accepted outbox event is end-device delivery.
There is no exactly-once or guaranteed notification claim.

CUDY owns component observations; SIGNUM owns external heartbeat reachability
and its separate delivery/coverage status. A LOST reachability observation does
not identify the cause of the outage. These lab receipts do not qualify the
physical gateway, direct WAN egress with VPN unavailable, protected client
policy, production VPS, real SMTP delivery or iPhone receipt; HG-105 remains
open. A future owner-approved live acceptance must check those boundaries
separately. No new runtime files, credentials, deployment or installation.
