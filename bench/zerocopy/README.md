# New zero-copy manager benchmark

Completed acquisition: `../results/zero-copy-manager-20261202/`.

The [compact Git snapshot](../published/zero-copy-2026-12-02/README.md) contains
the final tables and 48 selected measurements with supporting audits. Verify it
without hardware or the raw server dataset:

```bash
python3 bench/zerocopy/verify_snapshot.py bench/published/zero-copy-2026-12-02
```

Implementation: `/home/raj.modi/zc_bench` at
`be49d2e4dc75ae4f81c9fae53ecd123c04c1b728`. The manager and XDP object are
copied into the acquisition's `inputs/` directory; all manager invocations,
including the native side of KNI, use that frozen newer binary. NF processes
use that implementation checkout's unchanged `simple_forward` and `bridge`
binaries. The workspace branch is not silently switched or merged.

The 48 selected final runs cover four sizes (64/128/512/1024 Ethernet bytes
including FCS), three independent 30-second runs and five-second warmups:

- Native-only: two NFs, one queue, eight-core DUT budget, original source layout.
- ONVM-only: two NFs, one queue, eight-core DUT budget, original source layout.
- Zero-copy O2A: two ONVM plus two native NF hops; one queue per port.
- KNI: two inline DPDK logical NFs plus two native NF hops, including Linux
  and physical recirculation; one queue per port.

IPC and KNI use the same nine-core budget (CPUs23–31), source CPUs1–22,
ten generator queues and 56 independently sequenced flows. Generator EAL
initializes on local CPU22, moving its former TX worker to unused CPU11.
IPC EAL initializes on local CPU24, while control and active DUT IRQs use
CPU23. This is an explicit accounting adjustment for the combined topology;
the generator's packet format, sequence validation, timestamp definition
and sampling method are preserved. Both paired implementations are freshly
measured at the same requested rates, with actual rates reported separately.

`campaign.py` serializes hardware access with the shared benchmark lock,
freezes the harness and binaries, archives the implementation source, performs
endpoint qualifications and source calibration, and schedules the final groups.
Valid DUT loss/reordering are retained; ownership or packet-integrity errors
stop acquisition. Source/collector failures cause bounded rate backoff and a
fresh independent repetition group. Every attempt is retained.

`audit.py` validates zero payload-copy counters, socket zero-copy mode,
frame ownership, mbuf-pool shutdown conservation, real NF-stage coverage and
four-hop O2A handoffs. Native-only keeps its existing ring allocator and does
not claim a pinned-pool conservation record.

`report.py` independently rereads all selected point files, raw per-flow
bitmaps and latency identities, checks frozen inputs, CPU isolation, common
paired rates and final host restoration, then writes tables and evidence
checksums. Run it against the completed acquisition in the host namespace:

```bash
python3 bench/zerocopy/report.py bench/results/zero-copy-manager-20261202
```

Results are fixed-load stress observations with explicit loss. KNI includes
Linux and an extra physical traversal; the two initial logical NFs also use
different process placement. This is a whole-architecture O2A comparison.
A2O and simultaneous bidirectional performance are not included in this matrix.
No packages were installed and no kernel was patched.

Progress: [manager campaign](../ZERO_COPY_MANAGER_PROGRESS.md) and
[IPC/KNI](../IPC_KNI_PROGRESS.md).
