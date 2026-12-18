# P4 stage report: XPM O2A against the simplest competing ONVM design

Branch `p4-onvm-native-adapter-harsh-ai` (adapter, harness), XPM build `xpm-next-run`.
Plan, systems and fairness rules: `plan.md`. Raw records on amma under
`~/xpm-next/p4-onvm-native-adapter/bench/results/`:
`p4-adapter-run/main` (main campaign), `p4-needwakeup2/main` (XPM with need_wakeup),
`p4-profile/main` and `p4-c2c/main` (diagnosis). Kernel 6.8.0-149 for all of them.
Set aside (invalid, kept): `aside/p4-needwakeup-fillwakeup-bug-*` (need_wakeup run with the port-1 bug).

## 1. Work completed
- Main campaign, 17 Dec 13:00 – 18:01 IST: XPM O2A, adapter-dedicated and adapter-fused,
  4 NFs, 64/128/1024/1518 B, PDR (≤0.1% loss, 5 confirmations) plus latency at 10/50/90% of PDR.
  12/12 cases complete; every point valid; adapter TX zero copy verified by the audit.
- Diagnosis of XPM's ceiling: NIC and manager counters, per-CPU time split, one candidate
  fix (AF_XDP need_wakeup, opt-in) measured at 64 B, then `perf` and `perf c2c` at a common load.

## 2. Measurements

**PDR, Mpps** (median of 5 confirmations):

| Frame | XPM O2A | Adapter, dedicated cores | Adapter, fused |
|---|---|---|---|
| 64 B | 2.83 | 3.43 | 3.43 |
| 128 B | 2.85 | 2.34 | 2.28 |
| 1024 B | 2.79 | 3.39 | 3.39 |
| 1518 B | 2.79 | 3.43 | 3.46 |

**Where XPM's limit is** (64 B, from the main campaign):
- XPM delivers at most ≈2.93 Mpps however hard it is driven (surveys at 3.1, 3.75 and 5 Mpps).
- All loss is NIC `rx_out_of_buffer` on the ingress port; inside XPM: 0 drops, 24,576 free
  frames, no fill-ring exhaustion.
- CPU 23 (both ports' queue IRQs) is pure softirq in both systems: XPM 91% busy at 2.83 Mpps,
  adapter 96% at 3.43 Mpps, i.e. ≈0.32 against ≈0.28 µs of IRQ-CPU time per packet (+15%).
  XPM's manager thread does not run on CPU 23.
- XPM's 1518 B O2A PDR was 3.69 Mpps on kernel 6.8.0-138 (16 Dec, same harness), so XPM's
  per-packet softirq cost rose with the kernel. The adapter was never measured on 6.8.0-138.

**Candidate fix 1 — AF_XDP need_wakeup (XPM commit 01825645, port-1 fix c9ca55f3), 64 B:**
PDR 2.81 Mpps (without: 2.83); zero loss at 10/50/90% of PDR. **No improvement.**
(The first attempt lost 5–60% at all loads because the port-1 RX path never issued the wakeup;
that was our bug, fixed, and the run is set aside.)

**Candidate fix 2 — 2048-entry AF_XDP rings (PMD-like; default 8192), 64 B:** 2.81 Mpps ceiling,
14.8% loss at 3.3 Mpps, same profile. **No improvement.**

**IRQ-CPU profile at saturation** (5 Mpps offered, CPU 23 100% busy, so share × 1/delivered rate = time per packet):

| | XPM (default XDP program) | Adapter (PMD default program) |
|---|---|---|
| Delivered | 2.82 Mpps | 3.47 Mpps |
| CPU-23 time per packet | ≈355 ns | ≈288 ns |
| `__xsk_map_redirect` | 124.5 ns | 7.0 ns |
| `iommu_dma_sync_single_for_cpu` | 18.1 ns | 49.4 ns |
| Rest of the RX/TX path | similar | similar |

AMD IBS (precise, no skid) puts XPM's `__xsk_map_redirect` samples on four instructions after the
zero-copy receive returns; the sampled load there is an L1 hit, so the time is a pipeline stall on
earlier work, not that load. `perf c2c` found no contended kernel cache line. Load-latency weight on
CPU 23 is dominated (both systems) by remote-node DRAM reads of freshly DMA'd frames: CPU 23 is on
NUMA node 2, the NIC and the UMEM on node 3.

**Candidate fix 3 — redirect-only XDP program** (`diag/af_xdp_kern_min.c`, identical to the PMD's default
program: no packet read in the kernel), same XPM build otherwise, 64 B:

| Offered | Default program | Redirect-only |
|---|---|---|
| 5 Mpps (saturation) | 2.82 Mpps delivered | **3.66 Mpps** delivered |
| 3.3 Mpps | 14.8% loss | **0.00007%** loss |

`__xsk_map_redirect` leaves the top of the profile. Cause identified: XPM's XDP program parses every
packet (ARP / TCP-22 / pass rules), which makes the remote IRQ CPU take the first DRAM miss on each
frame (~117 ns/packet); the PMD's program defers that touch to the user-space RX thread on a NUMA-3 core.
Made available as an opt-in program `xdp_redirect_prog` (`BENCH_XDP_PROG`, commit 76b861d2); the full
P4 XPM campaign with it is `p4-redirect/main` (§2b).

**§2b. Equal-program comparison** — XPM with `xdp_redirect_prog` (`p4-redirect/main`, 18 Dec 18:16–19:39 IST,
all points valid) against the unchanged adapter rows. The adapter's DPDK 20.05 PMD creates its sockets with
`libbpf_flags = 0`, so libbpf 0.5.0 loads its default program, `bpf_redirect_map(&xsks_map, rx_queue_index, XDP_PASS)`:
no packet read and no kernel pass-through while a socket is bound. Both systems now run the same class of program.

| Frame | XPM PDR | Adapter dedicated | Adapter fused | XPM vs best adapter |
|---|---|---|---|---|
| 64 B | **3.62** | 3.43 | 3.43 | +5.6% |
| 128 B | **3.20** | 2.34 | 2.28 | +36.9% |
| 1024 B | **3.58** | 3.39 | 3.39 | +5.6% |
| 1518 B | **3.68** | 3.43 | 3.46 | +6.2% |

At 50% of each system's own PDR (64 B; other sizes similar):

| | XPM | Adapter dedicated | Adapter fused |
|---|---|---|---|
| p50 / p99 latency | 82 / 123 µs | 86 / 132 µs | 85 / 131 µs |
| Cache misses per packet | 28.0 | 35.8 | 28.7 |
| Busy core-equivalents | 8.7 | 6.7 | 4.7 |
| PDR per busy core | 0.42 Mpps | 0.51 Mpps | 0.73 Mpps |

Cycles per packet are not comparable as work (all threads busy-poll); core count is the efficiency measure.
With XPM's default (pass-through) program the old row stands: 2.83 / 2.85 / 2.79 / 2.79 Mpps.

## 3. Interpretation
- **On this kernel the simple adapter beats XPM by 17–24% at 64, 1024 and 1518 B;
  XPM wins only at 128 B** (+22%). H0 ("the adapter matches XPM") is therefore *not refuted*;
  for 3 of 4 sizes the adapter is faster.
- XPM's ceiling was not in XPM's datapath (no internal drops, plenty of frames) and not in the
  architecture: it was XPM's XDP program reading every packet on an IRQ CPU that is remote from
  the NIC. The comparison was therefore unequal (the adapter got the PMD's read-free program).
  With the same read-free program XPM is faster than the best adapter variant at every size
  (+5.6% at 64 and 1024 B, +6.2% at 1518 B, +36.9% at 128 B) with equal or lower latency, but
  it uses 8.7 busy cores against 6.7 (dedicated) or 4.7 (fused): per core, the adapter is more efficient.
- This is a testing/implementation issue, fixed as an opt-in program. The paper must disclose that
  XPM was changed after the first comparison, and that the redirect-only program gives up kernel
  pass-through (ARP/SSH/TCP rules) on the benchmark ports.
- The underlying testbed limit for both designs is the IRQ CPU's NUMA placement (node 2 vs NIC node 3).

## 4. Claims
| Claim | Status |
|---|---|
| XPM's mixed-chain datapath outperforms the simplest ONVM-only alternative (throughput) | Supported with equal XDP programs (+5.6% to +36.9%, §2b); refuted with XPM's default pass-through program |
| ... per busy core | Refuted (0.42 vs 0.51 / 0.73 Mpps per core) |
| XPM is faster at 128 B | Supported (3.20 vs 2.34 Mpps) |
| XPM's ceiling is inside XPM | Refuted (0 internal drops; limit is kernel softirq on CPU 23) |
| need_wakeup removes the gap | Refuted (2.81 vs 2.83 Mpps) |
| Ring size is the cause | Refuted (2048-entry rings: no change) |
| XPM's XDP program packet parse on the remote IRQ CPU is the cause | Supported (redirect-only: 2.82 → 3.66 Mpps at saturation) |

## 5. Limitations
- One kernel (6.8.0-149); the 138 → 149 change was not isolated (needs a reboot into 138).
- The need_wakeup run covered 64 B only (the ceiling is size-independent in the main campaign).
- Profiles are one 30 s point per system; sample attribution inside `__xsk_map_redirect` has skid.
- XPM uses 8 busy cores, the adapter 6 (dedicated) or 4 (fused); per-core efficiency favours the adapter further.

## 6. Next highest-priority experiment
Fairness check the other way: both systems with IRQs on a NIC-local CPU (NUMA 3), one size; and a
matched-core comparison (XPM restricted to the adapter's core budget, if its design allows).
