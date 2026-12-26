"""Guard false zero-copy claims and mismatched four-hop IPC workloads."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/'bench/zerocopy'))
from audit import SOCKET_ERRORS,audit_records

def records():
    rows=[]
    for port in ('port0','port1'):
        rows.append(dict(port=port,zero_copy=True,copy_rx_packets=0,copy_tx_packets=0,
            copy_rx_bytes=0,copy_tx_bytes=0,**dict.fromkeys(SOCKET_ERRORS,0)))
    for name,ids in (('native_nf',(0,1)),('onvm_nf',(1,2))):
        for i in ids:rows.append({name:i,'rx_packets':15,'tx_packets':10,'benchmark_packets':10,'benchmark_hop_failures':0})
    rows.append(dict(frame_audit=True,frames=65536,free=49152,kernel_fill=16384,tx_inflight=0,unaccounted=0,overcounted=0))
    rows.append(dict(crosschain_ready=True,mode='o2a',handoff_mechanism='zero-copy',
        handoff_copy_packets=0,handoff_copy_bytes=0,benchmark_handoff_copy_packets=0,
        benchmark_handoff_copy_bytes=0,unsupported_mbuf=0,malformed_desc=0,wrong_owner_slice=0,
        hop_guard_rejects=0,a2o_enqueued=0,a2o_dequeued=0,a2o_depth=0,o2a_enqueued=12,o2a_dequeued=12,
        o2a_depth=0,benchmark_dpdk_to_afxdp_handoffs=12,handoff_zero_copy_packets=12,handoff_packets=12))
    return rows

class ZeroCopyBenchmarkTests(unittest.TestCase):
    def test_dut_loss_is_valid_when_all_delivered_packets_have_four_stages(self):
        self.assertEqual(audit_records(records(),'zero_copy_ipc_o2a',10)[0],[])

    def test_pass_rule_readback_lines_are_not_socket_records(self):
        rows=records()+[dict(xdp_pass_rules=True,port=p,count=1,rules=['tcp:5201'],readback_verified=True) for p in ('port0','port1')]
        self.assertEqual(audit_records(rows,'zero_copy_ipc_o2a',10)[0],[])

    def test_zero_copy_counters_do_not_hide_frame_leak(self):
        rows=records();rows[-2]['unaccounted']=1
        self.assertIn('zero-copy audit: shutdown frame conservation failed',audit_records(rows,'zero_copy_ipc_o2a',10)[0])

    def test_wrong_route_and_missing_stage_cannot_pass(self):
        rows=records();rows[-1]['mode']='bidir';rows=[r for r in rows if r.get('native_nf')!=0]
        errors=audit_records(rows,'zero_copy_ipc_o2a',10)[0]
        self.assertIn('zero-copy audit: IPC mode',errors)
        self.assertIn('zero-copy audit: NF identities native_nf',errors)

    def test_handoff_count_must_cover_final_delivery(self):
        rows=records();rows[-1]['benchmark_dpdk_to_afxdp_handoffs']=9
        self.assertTrue(audit_records(rows,'zero_copy_ipc_o2a',10)[0])

    def test_final_snapshot_backlog_is_bounded_by_measured_ring_depth(self):
        # E5 1518 B: the last periodic snapshot predates 5 packets still queued at an ONVM NF.
        rows=records();rows[-1]['benchmark_dpdk_to_afxdp_handoffs']=7
        for r in rows:
            if r.get('onvm_nf')==1:r.update(tx_packets=7,rx_ring_depth=3)
        errors,evidence=audit_records(rows,'zero_copy_ipc_o2a',10)
        self.assertEqual(errors,[])
        self.assertEqual(evidence['final_snapshot_onvm_backlog'],dict(queued=3,allowance=3+64))

    def test_shortfall_without_queued_backlog_still_fails(self):
        rows=records();rows[-1]['benchmark_dpdk_to_afxdp_handoffs']=7
        for r in rows:
            if r.get('onvm_nf')==1:r.update(rx_ring_depth=0,tx_ring_depth=0)
        self.assertIn('zero-copy audit: controlled IPC handoffs do not cover delivered packets',
                      audit_records(rows,'zero_copy_ipc_o2a',10)[0])

    def test_shortfall_beyond_backlog_allowance_fails(self):
        rows=records();rows[-1]['benchmark_dpdk_to_afxdp_handoffs']=12
        for r in rows:
            if r.get('onvm_nf')==1:r.update(rx_ring_depth=1)
        self.assertIn('zero-copy audit: controlled IPC handoffs do not cover delivered packets',
                      audit_records(rows,'zero_copy_ipc_o2a',200)[0])

    def test_unsupported_shapes_and_payload_copies_reject_point(self):
        rows=records();rows[0]['copy_tx_bytes']=60;rows[-1]['unsupported_mbuf']=1
        self.assertEqual(len(audit_records(rows,'zero_copy_ipc_o2a',10)[0]),2)

    @patch.dict("os.environ", {"BENCH_CROSSING_COPY": "1"})
    def test_ipv4_udp_copy_coverage_uses_total_handoffs(self):
        rows = records()
        cross = rows[-1]
        cross.update(handoff_mechanism="copy", handoff_zero_copy_packets=0,
                     handoff_copy_packets=12, dpdk_to_afxdp_handoffs=12,
                     benchmark_dpdk_to_afxdp_handoffs=0)
        self.assertEqual(audit_records(rows, "e5_throughput_o2a", 10)[0], [])
        cross["handoff_copy_packets"] = 11
        self.assertIn("zero-copy audit: copying-crossing coverage",
                      audit_records(rows, "e5_throughput_o2a", 10)[0])

    def test_native_ring_allocator_does_not_claim_a_pinned_pool(self):
        rows=[r for r in records() if not r.get('frame_audit')]
        errors,evidence=audit_records(rows,'combined_manager_native_only',10)
        self.assertEqual(errors,[])
        self.assertIn('not applicable',evidence['allocator'])

if __name__=='__main__':unittest.main()
