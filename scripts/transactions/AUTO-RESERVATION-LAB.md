# CP10b: durable reservation fixture — test only

Base for this check: PR #70 runtime/policy tree `2eecd07836777168b47dc9069e06e38ecf2a4caa` (local exact source `1bdced08e73bd8637f41cc76548937fcc8777864`). The implementation under test is the existing `incidents.uc auto-policy` decision. The worker in [test_auto_reservation_lab.py](test_auto_reservation_lab.py) is **test-only**, not a new scheduler, Gateway mode, installer, router executor or approved recovery writer. All files and effects are fictional, restricted to a private 0700 `/tmp/hg-auto-reserve.*` directory. A `probe-*.json` marker is a file, not a probe. No UCI, network, device, proxy, VPN, configuration or actual service changes occur.

Run the real local subprocess tests using the repository's pinned ucode and normal Linux flock/fsync support:

```sh
python3 -m unittest discover -s scripts/transactions -p 'test_auto_reservation_lab.py' -v
```

The fixture reads a bounded 0600 regular file and existing lock under a cooperative exclusive flock. It compares an expected state digest supplied by the test orchestrator while holding the lock, reuses the actual policy to propose a candidate, then persists a bounded ledger with the consumed operation ID, episode and returned reservation: temporary file → file fsync → atomic rename → parent-directory fsync. It rereads bytes before creating the synthetic effect marker with exclusive creation, fsync and its durable reservation hash. Missing/malformed, unsafe, oversized or changed storage is never reinitialized by the worker. A bounded operation ID/episode history refuses reuse of a consumed reservation or a left episode; it does not evict records. This is a conservative reference implementation for testing, not an authenticated durable provenance scheme. A caller-supplied digest plus cooperative flock cannot prove ownership of every real writer or detect foreign ABA changes. Do not copy this worker into a service.

| Scenario | Fixture evidence and required result |
|---|---|
| Fresh process, same boot and main episode | At most 3 reservations in known pool; distinct candidates; 899 seconds after last reservation HOLD, 900 permits next; fourth attempt HOLD. |
| New episode and replay | Global cooldown persists across new worker/episode; old episode cannot reopen its spent budget; operation ID replay cannot create another marker. No unapproved real policy change. |
| Actual SIGKILL just after durable reservation | State records consumption, marker absent, new process sees it; no repeated/resurrected operation; fresh different candidate remains subject to cooldown. |
| Actual SIGKILL just after synthetic marker fsync | Exactly one existing marker whose bytes remain unchanged on replay; no new marker or state modification from that operation. |
| Concurrent same expected digest or lock contention | Lock busy / drift HOLD, one durable reservation and one marker for two independent subprocesses. No lock stealing. |
| Corrupt/missing/oversized/symlink ledger, stale expected digest, simulated before-write failure, pre-existing effect marker | No new marker; bytes preserved; a reservation consumed before a failed effect is never resurrected. |
| Untrusted conditions | WAN UNKNOWN, exact-expiry 120 s, unknown owner, foreign role/pool, changed boot ID, uptime regression and wall clock jump within global cooldown do not reserve. |

All boot IDs, monotonic ticks, policy role identities, observations and incident transitions are synthetic test inputs. On a changed/unknown boot the fixture **always holds**, even when a supplied uptime is large: it does not claim trusted time continuity. The pure CP10 decision retains its existing lower-bound logic across boot IDs; no production behavior was changed here. A real boot/resume policy needs independently established durable trusted context/clock, not a fixture assertion. No physical reboot, live monitor, storage power-loss persistence, flash behavior, real probe or release acceptance was tested. Actual candidate execution/ownership remains blocked pending authorized prerequisites and real controller/writer-fence behavior. PROBE_CANDIDATE is not APPLIED or RECOVERED.
