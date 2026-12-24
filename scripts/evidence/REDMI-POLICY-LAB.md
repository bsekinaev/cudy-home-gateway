# CP11a: evidence contract, not device acceptance

`redmi-policy-lab.uc` reads one synthetic frame on stdin. It is not installed,
does not read Health Core, nft or device configuration and cannot take action.
Its PASS is about one supplied fixture and one window, not the gateway, REDMI
phone, release readiness or a measured absence of leaks. There is no replay
ledger: replay of a fixture gives the same result and no new vote.

From the repository root with the project's pinned ucode and fs module:

```sh
python3 -B -c 'from scripts.observability.test_redmi_policy_evidence import fixture; import json; print(json.dumps(fixture()))' | ucode scripts/evidence/redmi-policy-lab.uc
python3 -B -m unittest -v scripts.observability.test_redmi_policy_evidence
```

All inputs are fictitious. Three finite profiles: healthy (all three paths use
VPN), outage (all explicitly blocked), dns-loss (only DNS is blocked). Each
case binds a run and policy generation to the half-open interval [start,end)
in integer fixture ticks, at most 120 ticks. An independent lab must choose a
new run ID. Sender IDs encode role and family; receiver IDs pin route and family.
The binding must be a known stable enrollment or a protected segment, consistent
before and after. Neither an IP nor an arbitrary changed private MAC proves it.

For each family, a synthetic sender receipt is joined with the independent
receiving event on marker, time and generation. A fresh positive challenge on
each receiver (at start − 1) and continuous coverage for the whole interval are
required before a missing marker means anything. Ordinary-client traffic must
reach the direct receiver; a separate LAN-management receipt is required.
Under an outage, explicit local drop is required as well as absence from both
receivers. Missing, mismatched, partial or contradictory evidence means UNKNOWN,
not successful fail-closed. A trustworthy protected marker observed at the
forbidden receiver after it was sent takes precedence over missing controls or
incomplete evidence elsewhere. The report never copies input IDs or endpoints.
Exit 0 = fixture PASS, 1 = VIOLATION, 70 = UNKNOWN. Stop on either nonzero result.

**Next, not tested here:** isolated network with separate protected and
ordinary senders, independently instrumented VPN/direct/DNS receivers and
real management-reachability tests, including no management access from WAN.
Measure each family during healthy/one-or-all reserve loss, throughout Xray
and firewall restarts, full cold boot under outage, DHCP rebind/IPv6 privacy
and address reuse, DNS change or failure, foreign changes, and ASATA exception
isolation. If clocks/generations cannot be joined across a reboot, keep the
gap UNKNOWN. No fixture is a substitute for that lab or owner-approved tests
on the real phone. No network, production updates or recovery actions here.

A separate [CP11b reference packet laboratory](cp11b/README.md) runs actual
synthetic IPv4/IPv6/DNS packets on isolated QEMU-local segments. Its proof is
only for that reference routing/filter topology. Candidate vendor routing,
real restart/reboot failure and physical REDMI acceptance remain blocked.
