"""Guard publication against collector errors and corrupt measurement evidence."""
import importlib.util
from pathlib import Path
import unittest

SOURCE=Path(__file__).resolve().parents[1]/"paper/measure_point.py"
SPEC=importlib.util.spec_from_file_location("paper_measure_point",SOURCE)
MODULE=importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class PaperPointTests(unittest.TestCase):
    def setUp(self):
        self.result={key:0 for key in MODULE.GENERATOR_ERRORS}
        self.result.update(duration_seconds=30.0,offered_packets=10000,
                           received_packets=10000,latency_samples=3)
        self.samples=[1.0,2.0,3.0]

    def test_clean_evidence_is_accepted(self):
        self.assertEqual(MODULE.generator_errors(self.result,30,self.samples),[])

    def test_two_native_stages_require_two_real_instances_and_packet_coverage(self):
        records=[dict(native_only_audit=True,passed=True,native_nf_instances=2)]
        records += [dict(native_nf=n,rx_packets=100,tx_packets=95,benchmark_packets=100,
                         benchmark_hop_failures=0,drops=5) for n in (0,1)]
        self.assertEqual(MODULE.audit_native_stages(records,2,90)[0],[])
        self.assertTrue(MODULE.audit_native_stages(records[:-1],2,90)[0])
        self.assertTrue(MODULE.audit_native_stages(records,2,96)[0])
        records[-1]['benchmark_hop_failures']=1
        self.assertTrue(MODULE.audit_native_stages(records,2,90)[0])

    def test_collector_loss_is_not_misreported_as_dut_loss(self):
        self.result["generator_rx_missed"]=1
        self.assertIn("generator_rx_missed",MODULE.generator_errors(self.result,30,self.samples))

    def test_missing_counter_and_reordering_fail(self):
        for field in MODULE.GENERATOR_ERRORS:
            with self.subTest(field=field):
                broken=dict(self.result)
                broken.pop(field)
                self.assertIn(field,MODULE.generator_errors(broken,30,self.samples))
                broken[field]=1
                self.assertIn(field,MODULE.generator_errors(broken,30,self.samples))

    def test_invalid_counts_timing_and_raw_samples_fail(self):
        for change in (dict(received_packets=10001),dict(offered_packets=0),
                       dict(duration_seconds=29),dict(duration_seconds=float('nan')),
                       dict(latency_samples=4)):
            with self.subTest(change=change):
                self.assertTrue(MODULE.generator_errors({**self.result,**change},30,self.samples))
        self.assertTrue(MODULE.generator_errors(self.result,30,[1,float('inf'),3]))

    def test_measured_loss_remains_explicit_without_hiding_corruption(self):
        self.result["received_packets"]=9990
        self.assertEqual(MODULE.generator_errors(self.result,30,self.samples),[])
        self.result["wrong_hop_count"]=1
        self.assertIn("wrong_hop_count",MODULE.generator_errors(self.result,30,self.samples))

    def test_excluded_ipc_architecture_has_no_runner(self):
        self.assertNotIn("direct_internal_handoff",MODULE.VARIANTS)

    def test_perf_ack_accepts_terminated_protocol_messages_only(self):
        for message in (b"ack\n",b"ack\n\0",b"ack\0"):
            self.assertTrue(MODULE.perf_acknowledged(message))
        for message in (b"",b"error\n",b"acknowledged\n"):
            self.assertFalse(MODULE.perf_acknowledged(message))

    def test_received_identity_bitmap_detects_loss_and_counter_fabrication(self):
        result={"warmup_offered_packets":3,"offered_packets":5,
                "warmup_received_packets":3,"received_packets":4}
        self.assertEqual(MODULE.audit_sequence_bitmap(bytes([0b11110111]),result),[])
        self.assertTrue(MODULE.audit_sequence_bitmap(bytes([0b11111111]),result))
        self.assertTrue(MODULE.audit_sequence_bitmap(b"",result))
        result={"warmup_offered_packets":1,"offered_packets":2,
                "warmup_received_packets":1,"received_packets":2}
        self.assertTrue(MODULE.audit_sequence_bitmap(bytes([0b10000111]),result))


if __name__=="__main__":
    unittest.main()
