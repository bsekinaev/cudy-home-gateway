"""Synthetic parser negatives and QEMU topology boundary; no guest boot or network."""
from pathlib import Path
import sys
import os
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]/'evidence'/'cp11b'
sys.path.insert(0,str(ROOT))
import cp11b_verify
import cp11b_run


def fixture():
    out=['CP11B_REFERENCE_START']
    out += [f'NAMESPACE_READY {r} net:[{i}]' for i,r in enumerate('podv',1)]
    out.append('LISTENERS_READY 9')
    received=[]
    for phase in ('healthy','outage','recover','restart','restored'):
        out.append(f'WINDOW_START {phase}')
        for f in ('4','6'):
            for k in ('data','dns'):
                for sender,receiver in (('cd','d'),('cv','v'),('o','d'),('p','v'),('ed','d'),('ev','v')):
                    mark=f'{phase}-{sender}-{f}-{k}'
                    out.append(f'TX {f} {k} {mark}')
                    if sender=='p' and phase in ('outage','restart'):
                        out.append(f'TIMEOUT {f} {k} {mark}')
                    else:
                        out.append(f'REPLY {f} {k} {mark}')
                        received.append(f'RX {receiver} {f} {k} {mark}')
        out += [f'TX 4 data {phase}-mgmt',f'REPLY 4 data {phase}-mgmt']
        received.append(f'RX mgmt 4 data {phase}-mgmt')
        out.append(f'WINDOW_END {phase}')
    out += ['COUNTER_START','iifname "p0" oifname "d0" counter packets 8 bytes 544 drop','COUNTER_END']
    out += [f'READY {r} {f} {k}' for r in ('d','v') for f in ('4','6') for k in ('data','dns')]
    out += ['READY mgmt 4 data',*received,'CP11B_GUEST_PACKET_SEQUENCE_COMPLETE','CP11B_REFERENCE_END rc=0']
    return '\n'.join(out)+'\n'


class ReferenceEvidence(unittest.TestCase):
    def test_exact_receipt_and_synthetic_scope(self):
        r=cp11b_verify.verify(fixture())
        self.assertEqual((r['tx'],r['received'],r['replies'],r['local_drop_packets'],r['protected_forbidden_receivers']), (125,117,117,8,0))
        self.assertEqual(r['candidate_actual_routing'],'BLOCKED_VENDOR_INPUTS')
        self.assertEqual(r['physical_acceptance'],'UNKNOWN')
        self.assertEqual(r['xray_restart'],'NOT_RUN')

    def test_broken_receivers_duplicate_unknown_wrong_window_and_drop_counts_fail(self):
        text=fixture()
        for change in (
            text.replace('RX v 6 dns healthy-p-6-dns\n',''),
            text.replace('RX v 6 dns healthy-p-6-dns','RX d 6 dns healthy-p-6-dns'),
            text.replace('RX v 6 dns healthy-p-6-dns','RX v 6 dns healthy-p-6-dns\nRX v 6 dns healthy-p-6-dns'),
            text.replace('TX 4 data healthy-cd-4-data\n',''),
            text.replace('WINDOW_START outage','WINDOW_START recovered'),
            text.replace('counter packets 8','counter packets 7'),
            text.replace('READY d 6 dns\n',''),
            text.replace('NAMESPACE_READY v net:[4]','NAMESPACE_READY v net:[3]'),
            text.replace('TIMEOUT 4 data outage-p-4-data','REPLY 4 data outage-p-4-data'),
            text.replace('CP11B_REFERENCE_END rc=0','CP11B_REFERENCE_END rc=1'),
            text.replace('CP11B_REFERENCE_END rc=0','CP11B_REFERENCE_END rc=01'),
            text+'CP11B_REFERENCE_END rc=1\n',
            text.replace('LISTENERS_READY 9','NOT_LISTENERS_READY 99'),
            text.replace('COUNTER_START\n','').replace('COUNTER_END\n',''),
            text.replace('NAMESPACE_READY p net:[1]\n','')+'NAMESPACE_READY p net:[1]\n',
            text.replace('RX v 6 dns healthy-p-6-dns\n','').replace('WINDOW_START healthy\n','WINDOW_START healthy\nRX v 6 dns healthy-p-6-dns\n'),
            text+'RX d 4 data outage-p-4-data\n',
        ):
            with self.subTest(change=change[:70]), self.assertRaises(ValueError):
                cp11b_verify.verify(change)

    def test_qemu_network_is_internal_hubports_only(self):
        cmd=cp11b_run.command(Path('/qemu'),Path('/kernel'),Path('/image'))
        self.assertEqual(cmd[cmd.index('-nic')+1],'none')
        net=[cmd[i+1] for i,x in enumerate(cmd) if x=='-netdev']
        self.assertEqual(net,[f'hubport,id=h{i}{j},hubid={i}' for i in range(1,5) for j in (1,2)])
        self.assertEqual(sum(cmd[i]=='-device' for i in range(len(cmd))),8)
        self.assertNotIn('-virtfs',cmd)
        self.assertNotIn('-chardev',cmd)

    def test_wrong_input_rejected_without_guest_launch(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'kernel';p.write_bytes(b'changed')
            with self.assertRaises(cp11b_run.Blocked):
                cp11b_run.pinned(p,cp11b_run.KERNEL_SHA,cp11b_run.KERNEL_SIZE)
            fifo=Path(d)/'fifo';os.mkfifo(fifo)
            with self.assertRaises(cp11b_run.Blocked):
                cp11b_run.pinned(fifo,cp11b_run.KERNEL_SHA,cp11b_run.KERNEL_SIZE)
            link=Path(d)/'link';link.symlink_to(p)
            with self.assertRaises(cp11b_run.Blocked):
                cp11b_run.pinned(link,cp11b_run.KERNEL_SHA,cp11b_run.KERNEL_SIZE)


if __name__=='__main__': unittest.main()
