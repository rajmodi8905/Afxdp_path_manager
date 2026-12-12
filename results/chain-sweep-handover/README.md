# Stopped chain-sweep checkpoint: 11 of 22 cases

The user requested a stop and handover on 11 December 2026. All benchmark
processes and automatic handoffs are stopped; host restoration was verified.
Read [the handover](../../docs/handover-2026-12-11.md) before any new acquisition.

This snapshot contains all **267 attempted point JSON records**, including
qualification, survey and rejected confirmation observations, plus complete
case/attempt state and the original frozen source manifest. All 117 original
source/binary/configuration hashes and all 267 point digests were checked at
shutdown. Full raw packet bitmaps, latency samples and logs remain on the server.

The table gives the selected offered PDR and median run-level latency at 50%
of that case's actual PDR. Each selected group has five distinct 30-second
runs. PDR allows at most 0.1% loss in every run. Latency is delivered-packet
round trip and can also have loss. `summary.csv` retains medians, observed
minimum/maximum and losses, with **no confidence-interval claim** while review
F5 remains open. These are finite-duration observations, not true-capacity CIs.

```sh
make analysis-handover
# Or, directly:
python3 analysis/chain_checkpoint.py results/chain-sweep-handover --check
```

These are read-only scalar checks. They verify every point digest and selected
workload/rate/repetition/threshold, then reproduce the complete summary CSV.
They do not replay omitted raw bitmaps or execute frozen hardware binaries.

| Kind | NFs | Bytes | Offered PDR Mpps | p50 RTT µs at 50% PDR | p99 RTT µs at 50% PDR | Maximum latency-run loss % |
|---|---:|---:|---:|---:|---:|---:|
| native | 1 | 64 | 4.233905 | 22.63 | 33.28 | 0.000000 |
| native | 1 | 1024 | 4.233905 | 21.39 | 32.62 | 0.002091 |
| native | 2 | 64 | 4.018755 | 51.81 | 75.27 | 0.001656 |
| native | 2 | 1024 | 4.256875 | 33.55 | 60.25 | 0.008111 |
| native | 3 | 64 | 3.819415 | 36.62 | 62.50 | 0.000000 |
| native | 3 | 1024 | 4.187968 | 39.18 | 67.81 | 0.006366 |
| native | 4 | 64 | 4.210937 | 45.47 | 79.21 | 0.013603 |
| native | 4 | 1024 | 4.210937 | 47.22 | 72.59 | 0.000000 |
| onvm | 1 | 64 | 3.774530 | 27.92 | 42.10 | 0.005311 |
| onvm | 1 | 1024 | 4.119062 | 29.91 | 46.01 | 0.000086 |
| onvm | 2 | 64 | 3.881718 | 31.65 | 57.64 | 0.006411 |

Native length1 is fused into RX24; native lengths2–4 use separate NF workers
on NUMA1 with NIC/UMEM on NUMA3. Active worker counts increase inside the same
16-CPU DUT budget. The chain profile differs from experiment1, so it must not
be treated as a matched cross-campaign comparison.

The next unmeasured case is ONVM length2 at 1024 bytes. ONVM lengths3/4 and all
six mixed O2A cases remain unmeasured. This snapshot is neither a completed
22-case sweep nor completion of the 16-item review.
