# New zero-copy manager results — 2 December 2026

**48/48 final runs complete:** four variants, four frame sizes, three independent 30-second repetitions after five-second warmups. Every manager invocation uses frozen implementation `be49d2e4dc75ae4f81c9fae53ecd123c04c1b728`.

Medians across three repetitions. Frames include FCS; wire Gb/s additionally includes 20 bytes of preamble/IFG. Loss is retained. These are controlled fixed-load stress measurements, not zero-loss maximum-rate certification.

| Variant | Bytes | Actual offered Mpps | Forwarded Mpps | Observed min–max Mpps | Loss % | p50 µs | p99 µs | Active cores |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Native-only, 2 NFs | 64 | 66.99467 | 4.40325 | 4.39858–4.40657 | 93.42746 | 916.61 | 1617.41 | 5.027 |
| Native-only, 2 NFs | 128 | 28.47097 | 4.05987 | 3.87076–4.10966 | 85.74031 | 15478.50 | 18910.77 | 5.048 |
| Native-only, 2 NFs | 512 | 18.05131 | 4.45024 | 4.43522–4.45759 | 75.34673 | 517.51 | 535.85 | 5.038 |
| Native-only, 2 NFs | 1024 | 11.97318 | 4.45659 | 4.37815–4.51523 | 62.77852 | 348.72 | 2610.01 | 5.020 |
| ONVM-only, 2 NFs | 64 | 76.17702 | 3.96810 | 3.89486–3.97792 | 94.79095 | 1764.70 | 2131.98 | 5.032 |
| ONVM-only, 2 NFs | 128 | 29.14913 | 3.66887 | 3.60865–3.86730 | 87.41346 | 1151.30 | 1613.27 | 5.051 |
| ONVM-only, 2 NFs | 512 | 18.08443 | 3.96385 | 3.78426–4.07734 | 78.08143 | 768.63 | 964.73 | 5.043 |
| ONVM-only, 2 NFs | 1024 | 11.97318 | 3.96010 | 3.85240–4.00587 | 66.92521 | 373.02 | 3505.69 | 5.045 |
| Zero-copy O2A, 4 NF hops | 64 | 76.82374 | 1.88845 | 1.87805–2.36899 | 97.54185 | 9982.58 | 10362.29 | 9.000 |
| Zero-copy O2A, 4 NF hops | 128 | 30.52990 | 1.87402 | 1.81395–1.88485 | 93.86167 | 9281.06 | 9635.43 | 9.000 |
| Zero-copy O2A, 4 NF hops | 512 | 23.31760 | 1.88745 | 1.88471–1.88979 | 91.90547 | 10808.33 | 11010.47 | 9.000 |
| Zero-copy O2A, 4 NF hops | 1024 | 11.97318 | 1.88291 | 1.87951–1.88731 | 84.27391 | 9137.20 | 9819.40 | 9.000 |
| KNI + Linux + physical recirculation, 4 logical NF hops | 64 | 76.82374 | 0.13722 | 0.13565–0.14645 | 99.82138 | 3361.76 | 5116.96 | 6.926 |
| KNI + Linux + physical recirculation, 4 logical NF hops | 128 | 30.52990 | 0.30879 | 0.30492–0.30905 | 98.98857 | 2584.57 | 4387.14 | 6.962 |
| KNI + Linux + physical recirculation, 4 logical NF hops | 512 | 23.46438 | 0.35107 | 0.34588–0.35193 | 98.50383 | 4269.00 | 5867.66 | 6.960 |
| KNI + Linux + physical recirculation, 4 logical NF hops | 1024 | 11.97318 | 0.41800 | 0.41646–0.42281 | 96.50886 | 2613.64 | 4476.42 | 6.793 |

Latency describes delivered packets, timestamped before generator TX to final generator RX on the same clock. It includes NICs/cables/queues and does not describe missing packets. Percentiles are per-run values, then summarized across runs.

Native-only and ONVM-only each use two NFs, one DUT queue and CPUs24–31; the source retains 11 TX/RX queues and CPUs1–23. For the paired four-hop IPC/KNI comparison, both use DUT CPUs23–31, generator CPUs1–22, ten TX/RX queues and 56 flows. Generator EAL initializes on local CPU22, with its displaced TX worker on CPU11; IPC EAL initializes on local CPU24, and IPC control plus the two active DUT IRQs use CPU23. The packet-processing worker layout is preserved. The new paired budget is explicitly different from the historical eight-core KNI campaign; KNI is rerun here.

The IPC route is Port1 → ONVM service1 → service2 → O2A → native NF0 → NF1 → Port0. KNI executes two inline logical NFs, the existing KNI/Linux path and extra physical recirculation, followed by two native NFs. It is an architecture-level comparison: NF process placement and the extra KNI traversal differ. The requested offered rate is equal for IPC and KNI at each size; actual offered rates are retained separately. A2O and simultaneous bidirectional performance are outside this paired acquisition.

Zero-copy means no userspace payload copies after UMEM admission for the supported single-segment packet shape. Measured socket zero-copy mode, zero payload-copy counters, NF/handoff coverage, ownership counters and shutdown conservation are checked; pointer-identity mechanism proofs remain in the implementation source archive. Native-only retains its existing ring allocator when the mbuf-backed representation is not needed.

Validation: the independent audit reconciles raw per-flow bitmaps and latency identities for all 48 selected runs, rechecks zero-copy gates, confirms common paired rates/disjoint affinities, verifies frozen source/binary hashes and final host restoration. Ethernet PAUSE is disabled, with zero measured PAUSE deltas. No dependencies were installed and no kernel was patched.

Packet reordering observations (all retained and explicitly flagged):

- `final/combined_manager_native_only/frame-1024/group-01-rate-11973180/run-01`: 1 out-of-order packet(s).
- `final/combined_manager_native_only/frame-1024/group-01-rate-11973180/run-03`: 1 out-of-order packet(s).
- `final/kni_physical_recirculation/frame-1024/group-01-rate-11973180/run-02`: 3 out-of-order packet(s).

Files:

- `final-results.csv`: all throughput, loss, latency, CPU, cycle/cache and context-switch statistics, with ranges.
- `ipc-vs-kni.csv`: matched offered loads and four-hop architecture comparison.
- `standalone-vs-previous.csv`: rerun native/ONVM results with actual offered-rate differences shown.
- `campaign-status.json`: every attempt and selected independent repetitions; calibration/rejected points are excluded from final counts.
- `verification.json`: independent verification of the 48 selected final runs.
- `inputs/`: protocol, frozen binaries, source archives, source/dependency hashes and preparation notes.
- `final/`: individual `point.json`, generator identity bitmaps/latency samples, NIC/perf/CPU/affinity logs and zero-copy audit.
- `qualification/`, `calibration/`, `preparation/`: supporting and rejected evidence, separately labeled.
- `evidence-sha256.txt`: checksums of every other saved result file.

Absolute directory: `/home/raj.modi/Afxdp_path_manager/bench/results/zero-copy-manager-20261202`.
