"""Power-loss tail recovery keeps the delivery journal usable."""
import json, os, subprocess, unittest
import test_monitor_history as fixtures
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
class JournalTailTests(unittest.TestCase):
 def setUp(self):
  self.f=fixtures.MonitorHistoryTests('test_three_unique_failures_two_unique_successes_and_unknown')
  self.f.setUp(); self.addCleanup(self.f.doCleanups)
 def sync(self):
  return subprocess.run(['ucode',str(ROOT/'src/usr/lib/home-gateway/notifications.uc'),str(self.f.gateway),'sync'],env=self.f.env,capture_output=True,text=True,timeout=5)
 def test_partial_power_loss_tail_is_removed_before_next_tick(self):
  for t in (10,20,30): self.f.tick(t)
  path=self.f.base/'state/incidents.jsonl'; complete=path.read_bytes()
  with path.open('ab') as f: f.write(b'{"schema_version":1,"event":"RECOV')
  self.f.tick(40,'UNKNOWN')
  self.assertEqual(path.read_bytes(),complete)
  self.assertEqual(self.sync().returncode,0)
  self.assertEqual(self.f.status()['active_count'],1)
  self.assertTrue(self.f.summary()['truncated'])
 def test_complete_record_missing_only_newline_is_preserved(self):
  for t in (10,20,30): self.f.tick(t)
  path=self.f.base/'state/incidents.jsonl'; complete=path.read_bytes()
  path.write_bytes(complete.rstrip(b'\n')); self.f.tick(40,'UNKNOWN')
  self.assertEqual(path.read_bytes(),complete)
  self.assertEqual(self.sync().returncode,0)
 def test_interior_corruption_is_not_silently_deleted(self):
  for t in (10,20,30): self.f.tick(t)
  path=self.f.base/'state/incidents.jsonl'
  content=b'broken interior\n'+path.read_bytes(); path.write_bytes(content)
  self.f.tick(40,'UNKNOWN')
  self.assertEqual(path.read_bytes(),content)
  self.assertNotEqual(self.sync().returncode,0)
 def test_append_preflights_batch_without_losing_open_or_pending(self):
  for t in (10,20,30): self.f.tick(t)
  path=self.f.base/'state/incidents.jsonl'
  self.assertEqual(self.sync().returncode,0)
  queue=self.f.base/'state/notifications.jsonl'
  pending=queue.read_bytes()
  # A legal, readable journal just below the shared 2 MiB limit. Existing
  # whitespace is deliberately removable by compaction, not a malformed row.
  records=path.read_bytes()
  content=records+b' '*(2097152-64-len(records)-1)+b'\n'
  path.write_bytes(content)
  self.f.tick(40,'OK') # one vote, no transition even near capacity
  runtime=self.f.base/'runtime/incidents.runtime.json'
  before_runtime=runtime.read_bytes()
  original=self.f.call
  self.f.call=lambda *args,**kw: original(*args,ok=False)
  try:
   result=self.f.tick(50,'OK') # would append RECOVERED beyond the cap
  finally:
   self.f.call=original
  self.assertEqual(result.returncode,70,result.stderr)
  self.assertEqual(path.read_bytes(),content)
  self.assertEqual(runtime.read_bytes(),before_runtime)
  self.assertEqual(queue.read_bytes(),pending)
  self.assertEqual(self.f.status()['active_count'],1)
  self.assertEqual(self.sync().returncode,0)
  self.assertEqual(queue.read_bytes(),pending)
  # Compaction remains possible and retains the pending OPEN; fresh
  # observations after the visibly failed tick can complete recovery.
  compact=subprocess.run(['ucode',str(ROOT/'src/usr/lib/home-gateway/notifications.uc'),str(self.f.gateway),'compact'],env=self.f.env,capture_output=True,text=True,timeout=10)
  self.assertEqual(compact.returncode,0,compact.stderr)
  self.assertLess(path.stat().st_size,2097152)
  self.assertEqual(self.f.status()['active_count'],1)
  retained=json.loads(queue.read_text())
  self.assertEqual(retained['notification_id'],json.loads(pending)['notification_id'])
  self.assertEqual(retained['status'],'PENDING')
  self.f.tick(60,'OK')
  self.f.tick(70,'OK')
  self.assertEqual(self.f.status()['active_count'],0)
  self.assertEqual(self.sync().returncode,0)
 def test_complete_tail_at_capacity_cannot_add_delimiter(self):
  for t in (10,20,30): self.f.tick(t)
  path=self.f.base/'state/incidents.jsonl'
  complete=path.read_bytes().rstrip(b'\n')
  content=b' '*(2097152-len(complete)-1)+b'\n'+complete
  path.write_bytes(content)
  original=self.f.call
  self.f.call=lambda *args,**kw: original(*args,ok=False)
  try:
   result=self.f.tick(40,'UNKNOWN')
  finally:
   self.f.call=original
  self.assertEqual(result.returncode,70,result.stderr)
  self.assertEqual(path.read_bytes(),content)
 def test_late_old_recovery_does_not_close_new_episode(self):
  for t in (10,20,30): self.f.tick(t)
  for t in (40,50): self.f.tick(t,'OK')
  path=self.f.base/'state/incidents.jsonl'
  old_recovery=path.read_bytes().splitlines()[-1]
  self.assertEqual(json.loads(old_recovery)['event'],'RECOVERED')
  for t in (60,70,80): self.f.tick(t)
  new_id=self.f.status()['active']['main']['incident_id']
  self.assertNotEqual(json.loads(old_recovery)['incident_id'],new_id)
  with path.open('ab') as out: out.write(old_recovery+b'\n')
  self.assertEqual(self.f.status()['active']['main']['incident_id'],new_id)
  self.assertEqual(self.sync().returncode,0)
  queue=self.f.base/'state/notifications.jsonl'
  pending=[json.loads(line) for line in queue.read_text().splitlines()]
  current=[item for item in pending if item['incident_id']==new_id]
  self.assertEqual([(item['event'],item['status']) for item in current],[('OPEN','PENDING')])
 def test_replayed_closed_open_does_not_resurrect_or_replace_new_episode(self):
  for t in (10,20,30): self.f.tick(t)
  path=self.f.base/'state/incidents.jsonl'
  old_open=path.read_bytes().splitlines()[0]
  for t in (40,50): self.f.tick(t,'OK')
  old_recovery=path.read_bytes().splitlines()[-1]
  self.assertEqual(self.f.status()['active_count'],0)
  self.assertEqual(self.sync().returncode,0)
  queue=self.f.base/'state/notifications.jsonl'
  before=queue.read_bytes()
  with path.open('ab') as out: out.write(old_open+b'\n')
  self.assertEqual(self.f.status()['active_count'],0)
  self.assertEqual(self.sync().returncode,0)
  self.assertEqual(queue.read_bytes(),before)
  for t in (60,70,80): self.f.tick(t)
  new_id=self.f.status()['active']['main']['incident_id']
  self.assertNotEqual(new_id,json.loads(old_open)['incident_id'])
  with path.open('ab') as out: out.write(old_open+b'\n')
  self.assertEqual(self.f.status()['active']['main']['incident_id'],new_id)
  with path.open('ab') as out: out.write(old_recovery+b'\n'+old_recovery+b'\n')
  self.assertEqual(self.f.status()['active']['main']['incident_id'],new_id)
  self.assertEqual(self.sync().returncode,0)
  compact=subprocess.run(['ucode',str(ROOT/'src/usr/lib/home-gateway/notifications.uc'),str(self.f.gateway),'compact'],env=self.f.env,capture_output=True,text=True,timeout=10)
  self.assertEqual(compact.returncode,0,compact.stderr)
  # Reconstruct from retained journal only; no in-memory state/tombstone file.
  (self.f.base/'runtime/incidents.runtime.json').unlink()
  self.assertEqual(self.f.status()['active']['main']['incident_id'],new_id)
  items=[json.loads(line) for line in queue.read_text().splitlines()]
  current=[item for item in items if item['incident_id']==new_id]
  self.assertEqual([(item['event'],item['status']) for item in current],[('OPEN','PENDING')])
  old=[item for item in items if item['incident_id']==json.loads(old_open)['incident_id']]
  self.assertEqual(sorted((item['event'],item['status']) for item in old),
                   [('OPEN','COALESCED'),('RECOVERED','PENDING')])
 def test_retained_recovery_precedes_old_open_and_prevents_replay(self):
  for t in (10,20,30): self.f.tick(t)
  path=self.f.base/'state/incidents.jsonl'
  old_open=path.read_bytes().splitlines()[0]
  for t in (40,50): self.f.tick(t,'OK')
  old_recovery=path.read_bytes().splitlines()[-1]
  # Retention/replay may leave the terminal record ahead of a duplicate OPEN.
  # A retained terminal event is sufficient to suppress this same ID.
  path.write_bytes(old_recovery+b'\n'+old_recovery+b'\n'+old_open+b'\n')
  (self.f.base/'runtime/incidents.runtime.json').unlink()
  self.assertEqual(self.f.status()['active_count'],0)
  self.assertEqual(self.sync().returncode,0)
  queue=self.f.base/'state/notifications.jsonl'
  items=[json.loads(line) for line in queue.read_text().splitlines()]
  self.assertEqual(sorted((item['event'],item['status']) for item in items),
                   [('OPEN','COALESCED'),('RECOVERED','PENDING')])
if __name__=='__main__': unittest.main()
