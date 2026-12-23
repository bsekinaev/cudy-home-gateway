# CP14B–E: diagnostic evidence and owner acceptance

These diagnostic fields add no new health voting mechanism and change no recovery
policy, REDMI leak verdict or device rules. Existing DNS evidence validation is
intentionally tightened to reject false OK. They perform no new remote probe
and cannot initiate a restart or send a notification.

## DNS (CP14B)

The router's existing A-query mechanism and reason vocabulary are unchanged;
the positive-state rule is intentionally tightened. On rc=0, pinned BusyBox
output must have the configured server headers and at least one valid IPv4 A
record under the exact terminal query name (case-insensitive, optional final
dot). A tested ordered CNAME chain from the requested name is allowed, with at
most 16 aliases and 32 complete terminal Name/Address pairs; cycles, branch,
unrelated owners, misplaced aliases, contradictory/error lines, malformed
addresses, partial records or other unsupported text produce
`UNKNOWN/query_failed`, not OK. A well-formed header with no answer keeps the
existing DOWN/query_failed. Tested authoritative and non-authoritative output,
multi-A, CNAME→A and CNAME chains use the same local query, no extra queries.

`dns.resolution.detail` is separate evidence from that execution: `ANSWER`
only with the validated terminal A record(s); `NXDOMAIN` or `SERVFAIL` only with
the pinned BusyBox rc=1 and exact server header, requested name, and
unambiguous negative line. Other failures including timeout, transport failure,
REFUSED, empty NOERROR and unsupported output keep detail `UNKNOWN` because
a missing answer or process exit does not identify a transport cause.
`NOT_RUN` means the execution did not start.

This concerns dnsmasq's configured local resolver, not network/path proof.
REDMI's existing independent profile-resolver check keeps its prior fields and
allowlisted reasons. It uses the same tightened parser: a formerly false OK on
an unrelated/mixed answer becomes UNKNOWN/query_failed and unverified source.
No change to the profile binding or REDMI leak gate; a local DNS answer is not
proof of no direct v4/v6/DNS leak.
Do not infer a role from a resolver's answer. A future isolated LAN lab must
use unique requests and separately instrumented intended and forbidden
receivers, preserving REDMI block and ordinary LAN/management controls.

## Tailscale (CP14C)

The service/interface/routing fields retain their local meaning. The new
`tailscale.diagnostics.control_self_report` records only the client's
`ONLINE_REPORTED` or `OFFLINE_REPORTED` from successful status output while
the observed service is running before and after the sample. The added
second service check is bounded by the existing timeout contract; a missing
timeout or interrupted/stalled check produces UNKNOWN. Missing, malformed or
failed collection also remains UNKNOWN; even matching bookends cannot
prove uninterrupted service. A backend override is not evidence. DERP and
remote-client access stay UNKNOWN. No netcheck, login, reset or restart is
added. Separate owner-approved lab must observe actual remote-client operation,
state across restart, loss of route and DERP fallback; record recovery, not
just the process running.

## Telegram and practical client cards (CP14D/E)

Keep three distinct receipts: API accepted a message (valid response with
message ID), an authorized poller's command was actually processed, and the
owner's device actually received the intended message (same episode/time).
A queued or SENT record does not establish client receipt. Existing durable
queue, backoff/retry, mute, dedup and restart tests use a fixture API; real
external send or provider testing requires approval.

Owner-only cards, to run separately after baseline and rollback readiness;
record start/end, exact scenario, tested path, pass/fail/UNKNOWN per criterion,
not secrets, endpoints or personal identifiers:

| Card | Evidence required | Do not infer |
|---|---|---|
| Torrent | Authorized peer actually transfers nonzero bytes over intended path | SOCKS listener or handshake is not peer transfer |
| ASATA | Named owner-defined device and allowed UDP protocol; unique positive path witness, REDMI forbidden-path witness negative and instrumented | Exception is not universal UDP bypass |
| Telegram call | Remote device rings; connection/timer starts; both people confirm bidirectional audio | A successful API request or ring is not a call |
| Hunt | Distinguish application launch, login, match join and gameplay; capture exact failing stage/error first | Do not blame UDP or change routing if launch/login failed |
| Tailscale | Approved actual remote client reaches its expected resource before/after an explicitly approved transition | Daemon state, Self.Online or route count is not remote reachability |
| SIGNUM | External observation, coverage status, and owner-received OPEN and RECOVERED for one episode separately | Server acceptance or SMTP acceptance is not mobile receipt |

No real device, external user, live client, production VPS, provider or owner
acceptance is exercised by these offline changes.
