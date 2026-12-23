# CP05: staged-only Node Registry (HGREL-004, schema 1)

**Purpose:** decide whether the *already declared* node identities of three role
pools are still uniquely identifiable in a synthetic subscription refresh.
An unchanged node may have a new display name, position or section locator.
An unchanged locator, display name or array position is **never** sufficient.
This model is an offline comparison, not a UCI reader/writer, subscriber,
candidate selector, health check, log ingest service or authority to apply.

## Reproduce

From the checkout, with the CI-pinned ucode interpreter plus its fs module:

```sh
ucode scripts/registry/staged-diff.uc < scripts/registry/fixtures/v1-role-refresh.json
python3 -m unittest discover -s scripts/transactions -p test_registry.py -v
```

The example keeps TORRENT and REDMI and rebinds the synthetic MAIN active
and one reserve. Exit 0 is an exact **fixture identity** match only; it is
not an assertion that any node works. On invalid/unsupported/stale evidence,
exit 70 prints REVIEW and an empty roles list. There is no partial result.
No command line arguments or paths are accepted. To use a nonstandard build
for tests set `HG_TEST_UCODE` (absolute executable) and optionally
`HG_TEST_UCODE_LIB` (ucode -L search path for its own modules).

## Input, strictly synthetic

For the complete input, see the [fixture](../scripts/registry/fixtures/v1-role-refresh.json).
The root has exactly `schema_version: 1`, `mode: "synthetic"`,
`baseline_generation`, `observed_generation` (0..2147483647 integers),
`roles`, and `staged`. Same-generation comparison **assumes the producer
actually bound both samples to that generation**; equal numbers do not prove
an atomic snapshot, absence of ABA, absence of external writers, or ownership.
Unequal numbers return EXTERNAL_DRIFT. No receipt is accepted from a router.

* `roles`: exactly once each MAIN/TORRENT/REDMI (the policy array's order is
  immaterial). A role declares its active and an **ordered** list of 1..8
  reserves: each entry has the old locator and its private identity tuple.
  No shared active, reserve, identity or old locator across role declarations.
  Requiring at least one reserve **per role is a conservative v1 fixture
  policy**, not a claim about a domestic installation. Never borrow another
  role's eligible node, never promote a reserve, never silently prune a missing
  or revoked reserve. Input backup order expresses policy, not source order.
* `staged`: 0..64 candidate rows with `role`, `locator` (1..32 ASCII
  alnum/underscore, case-sensitive), `label` (1..64 ASCII alnum, space,
  hyphen, period or underscore), `state` (eligible/revoked/placeholder)
  and private `identity`. These are unverified fixture assertions, not a
  reachability measurement. Only the exact declared identity is eligible.
* Identity is the exact tuple of source alias, protocol, normalized endpoint,
  integer port, transport, **versioned transport-profile reference**, TLS
  mode, **versioned TLS-profile reference**, and **versioned auth-profile
  reference**. The private equality tuple is not a digest or a public ID.
  Source is an opaque `src_` alias (lowercase alpha initial followed by lowercase
  ASCII alnum/underscore; max 32 including prefix). No display name, locator
  or order is part of the tuple.
* Only `vless`, `raw/grpc/xhttp`, `tls/reality`, ports 1..65535 are
  modeled. For profiles use `tr_<id>_vN`, `tls_<id>_vN`,
  `auth_<id>_vN` with lowercase ASCII alnum id, N=1..9999 without leading
  zero, entire ref <=32 bytes. Profile versions **must rotate** on change to
  transport path/mode, SNI, TLS/Reality parameters or credentials respectively.
  The caller must not encode secret/provider material in references or JSON.
  Undeclared changes behind an unchanged ref are **not detectable**; there is
  no config, key-material or provider adapter here.
* DNS: ASCII LDH labels, 1..63 bytes, not hyphen-bounded, >=2 labels,
  final label alphabetic, 253 bytes after dropping at most one final dot;
  lowercased. IPv4: exactly four canonical decimal octets (0..255), no padding,
  no trailing dot. IPv6, single labels, IDNA/punycode, unusual names and
  other profile types are unsupported and yield REVIEW, not approximate
  equivalence. There is no DNS lookup.
* Wire: stdin up to 65,536 bytes, parser depth <=12, closed typed schema;
  ASCII field/value syntax, no escapes, no duplicate members, no extra data,
  no unmodeled extensions. UTF-8/free-text display labels and production
  subscription formats are intentionally not supported. Number normalization,
  noncanonical numeric encodings and credentials are not silently accepted.
  This is a local, finite fixture stream, not a public network endpoint.

## Decisions and disclosure

Any duplicate staged identity or locator yields AMBIGUOUS. A staged known
placeholder (including examplenode locator, Example/ExampleNode label, the
passwall2.github endpoint or explicit placeholder state) blocks the entire
frame. Names are used only to reject placeholders, never to identify nodes.
Missing/changed identity yields UNMATCHED_RETEST; even if only an auth ref or
transport changed, never infer a replacement by matching other fields.
WRONG_ROLE/INELIGIBLE/NO_RESERVE/INVALID_ROLES/INVALID_INPUT require review.
A missing eligible declared reserve blocks a plan even when another node looks
similar. Only one reason is returned; fix it and rerun.

The pure model returns private, in-memory `bindings[role]={active,backups}`
only on a complete match. The CLI outputs only schema, status, reason and
per-role active KEEP/REBIND plus number of changed backup locators. It never
prints private identity, staged/old locator, endpoint, profile, label or
hash. Do not pipe actual router config or subscription URLs into these tools.
No new runtime module or installed file is introduced. Existing transaction
test discovery exercises the CLI and the private matching assertion.
Actual ownership, alias/version provenance, concurrent writes, backup
eligibility, WAN/REDMI end-to-end behavior and on-device gates remain separate.
