# HGREL-002 — Config Integrity Validator (first slice)

Related: #45, #46, #47, #7. Incident 2026-12-01: an update replaced role targets with a placeholder and lost the configured reserve pool.

`gateway config-check` and `gateway config-check --json` observe the audited CUDY layout (MAIN 1082, TORRENT 1081, REDMI ACL, rulenode). The first slice checks only Xray/VLESS configured role targets, including nonempty endpoint and numeric destination port; it does not certify full transport or credential validity. Other protocol families require a future explicit contract. The observed IPv4 reject rule is presence-only evidence, not proof of enforcement, ordering, client identity, IPv6 or DNS leak protection. The result neither certifies current active SOCKS egress nor authorizes mutation. No automatic subscriber guard is enabled here.

Exit codes: 0 OK (all six checks pass), 1 INVALID (integrity violation), 70 UNKNOWN (incomplete observation), 2 usage. JSON contains schema_version=1, state, observation_valid, observation_only=true, changes_applied=false, reason and a fixed check map. Check values are static codes, never raw config/IDs/IPs/URLs. UNKNOWN takes precedence over INVALID if a required check is incomplete; observation_valid=false and the check map preserves other findings if the pre/post package observation was stable. PROFILE_MISSING is used for absent SOCKS sections; global SOCKS disable is detected separately in both profile checks. Pending PassWall2 edits or changed pre/post configuration discard the whole observation. A missing section is reported only when a failed lookup and the package observation agree. This is a bounded double-read, not an atomic snapshot or writer lock; ABA/race detection is not guaranteed. Read-only CLI, no network probes, no service operations, no UCI writes, no automatic recovery.

The exact audited profile IDs are existing repository conventions. The reserve list is limited to eight entries in this slice. Backup eligibility/speed, strict transport identity, arbitrary shunt rules, TORRENT_FALLBACK policy, dynamic client identity and complete firewall verification remain separate work. nft failure returns UNKNOWN, not a missing-rule assertion. The validator uses a fixed 45s process deadline and bounded reads. It is not invoked from Telegram, the incident engine or installer.

Test: `HG_TEST_BUSYBOX=busybox python3 -m unittest discover -s scripts/transactions -p 'test_config_check.py' -v`. The existing transaction CI discovery includes the fixture tests. No production rollout or acceptance implied by a successful host test.

## Optional four-file input gate

Use `gateway config-check --profile cudy-tr3000-policy-v1`, optionally followed
by `--json`, to require a bounded observation of the four configuration files
`network`, `passwall2`, `dhcp` and `firewall`. Each must be a readable,
nonempty regular file (not a symlink) of at most 1 MiB. A missing/unavailable
required input, inconsistent evidence or observed drift yields `UNKNOWN`
(exit 70), not `OK`. The unprofiled commands and their original six checks
remain unchanged.

The four-file gate compares input evidence around the existing checks. It is
not an atomic snapshot, a writer lock, a full parser of those files, or a test of
routing, DNS, IPv6 or actual client traffic. No write, restart, or network probe
is authorized by a successful result. The public JSON reports static outcomes
rather than the file contents, input digests, or private network details.
