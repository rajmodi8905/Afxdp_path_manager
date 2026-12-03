import importlib.util
from pathlib import Path
import unittest

P = Path(__file__).resolve().parents[1] / 'zerocopy/audit.py'
S = importlib.util.spec_from_file_location('audit_scaling', P)
A = importlib.util.module_from_spec(S)
S.loader.exec_module(A)


def records(native, onvm):
    sockets = []
    for port in ('port0', 'port1'):
        row = dict(port=port, zero_copy=True, copy_rx_packets=0, copy_tx_packets=0,
                   copy_rx_bytes=0, copy_tx_bytes=0)
        row.update({field: 0 for field in A.SOCKET_ERRORS})
        sockets.append(row)
    stages = [dict(native_nf=i, rx_packets=100, tx_packets=100,
                   benchmark_packets=100, benchmark_hop_failures=0) for i in range(native)]
    stages += [dict(onvm_nf=i, rx_packets=100, tx_packets=100) for i in range(1, onvm + 1)]
    frame = dict(frame_audit=True, frames=65536, free=49152, kernel_fill=16384,
                 tx_inflight=0, unaccounted=0, overcounted=0)
    cross = dict(crosschain_ready=True, mode='o2a', handoff_mechanism='zero-copy',
                 handoff_packets=100, handoff_zero_copy_packets=100,
                 handoff_copy_packets=0, handoff_copy_bytes=0,
                 benchmark_handoff_copy_packets=0, benchmark_handoff_copy_bytes=0,
                 unsupported_mbuf=0, malformed_desc=0, wrong_owner_slice=0, hop_guard_rejects=0,
                 a2o_enqueued=0, a2o_dequeued=0, a2o_depth=0,
                 o2a_depth=0, o2a_enqueued=100, o2a_dequeued=100,
                 benchmark_dpdk_to_afxdp_handoffs=100)
    return sockets + stages + [frame, cross]


class ScalingAudit(unittest.TestCase):
    def test_all_declared_chain_lengths(self):
        for length in range(1, 9):
            errors, _ = A.audit_records(records(length, length), 'zero_copy_ipc_o2a', 100,
                                        native_nfs=length, onvm_nfs=length)
            self.assertEqual(errors, [], (length, errors))

    def test_missing_last_nf_cannot_pass_as_a_shorter_chain(self):
        data = [r for r in records(4, 4) if r.get('onvm_nf') != 4]
        errors, _ = A.audit_records(data, 'zero_copy_ipc_o2a', 100, 4, 4)
        self.assertIn('zero-copy audit: NF identities onvm_nf', errors)

    def test_invalid_stage_counts_are_rejected(self):
        for count in (0, 9):
            with self.assertRaises(ValueError):
                A.audit_records([], 'zero_copy_ipc_o2a', 100, count, 2)
