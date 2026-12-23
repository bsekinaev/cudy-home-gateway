# CP12: offline subscription-refresh preview

**Question answered:** if the declared, already known active node and reserves of every
role are still identifiable in this synthetic refresh, which role would need a new
section locator? Nothing is downloaded, selected, persisted or applied. A matching
preview is not proof of working Internet, independent failure domains or a safe update.

## Run on a development host

Use the repository's pinned ucode and fs module. Feed only finite **synthetic** fixtures
via stdin; never supply a real subscription, URL, credentials or router configuration.
The following example uses the committed CP05 input (it does not read UCI):

```sh
python3 - <<'PY' | ucode -- scripts/subscription/stage-preview.uc
import json
from pathlib import Path

r = json.loads(Path("scripts/registry/fixtures/v1-role-refresh.json").read_text())
q = dict(operation="STAGE_ONLY", source="src_fixture", sequence=4,
         clock_epoch="lab_a", issued_tick=100, baseline_generation=r["baseline_generation"],
         baseline_roles=r["roles"])
print(json.dumps(dict(schema_version=1, mode="synthetic", clock_epoch="lab_a",
                      now_tick=159, last_stage_sequence=3, request=q, registry=r)))
PY
python3 -m unittest discover -s scripts/transactions -p 'test_subscription_stage.py' -v
```

Exit 0: `STAGE_PREVIEW / ROLE_MATCH` with the role-only diff: MAIN rebinds its active
and one reserve; TORRENT and REDMI keep theirs. Exit 70: `REVIEW`, a fixed reason code
and **no partial roles**. Both include `apply_allowed:false`; neither includes profile,
source, endpoint, label, old/new locator, raw input, or a token for another command.
The baseline is never mutated. CP05's transient binding map is discarded.

## What is actually checked

* One closed, version-1 frame on the [CP05 bounded wire](STAGED_NODE_REGISTRY.md):
  65,536 bytes total, including the repeated baseline, depth at most 12 and canonical
  ASCII JSON without duplicate keys/escapes. Supply EOF. The real process test imposes
  a 5-second timeout; this is **not** a timed network reader or a service for open streams.
* A **simulated** stage-only request for one source alias and one baseline. The epoch
  alias matches `lab_[a-z][a-z0-9_]*` (max 32 bytes). Counters are integers
  0..2147483647. Epochs must match and age must be 0..59 fixture seconds; future
  timestamps, exactly 60 or a changed epoch refuse. Request sequence must equal the
  previous observed sequence plus one; wrap/gap/reuse refuse.
* Exact baseline generation **and** complete prior role data (role order, identifiers,
  every reserve and private profile reference) must match the requested baseline.
  Comparison uses the parsed JSON serialization; reordered object members can
  conservatively require review. The compared old and observed generations must also
  agree. A caller-supplied digest is neither accepted nor trusted.
* [The same CP05 resolver](../scripts/registry/model.uc), not a second matcher,
  checks all three roles, the ordered reserves, unique full identities and staged
  eligibility. Missing/ambiguous/wrong-role/placeholder/revoked candidates refuse the
  whole preview; changed labels and locators alone are not new identities. Every staged
  row, even an unused one, must be from the one requested source. A valid unused
  candidate is **not** added to an eligible pool. These eligibility states are from
  the fixture, not from end-to-end observations.

## Boundaries for the next checkpoint

A self-described request, sequence and clock are **not authenticated consent, a durable
replay ledger or ownership evidence**. Two identical frames will produce the same inert
preview; supplying the advanced sequence then refusing the replay tests the comparison
only. A real external writer or ABA change hidden by a producer cannot be detected here.

CP12 is only partially implemented. Trusted private ingestion, bounded download and
parse time, actual source/identity provenance, independent role eligibility evidence
and safe staging retention still need separate verification. **CP13 remains planned**:
this CLI has no apply mode, durable intent, writer, keeper, one-time owner receipt,
lock or rollback. Recovery across interruption and actual role/GW/LAN/REDMI checks
remain separate gates. It is not installed on a router and must not feed an executor.
