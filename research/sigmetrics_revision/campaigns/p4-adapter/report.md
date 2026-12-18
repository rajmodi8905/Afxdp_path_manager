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

**IRQ-CPU profile, 64 B, 2.7 Mpps, both systems loss-free** (`perf record -C 23`, share of samples):

| Kernel function | XPM | Adapter |
|---|---|---|
| `__xsk_map_redirect` (hand the packet to the AF_XDP socket) | **32.4%** | 1.9% |
| `iommu_dma_sync_single_for_cpu` | 4.7% | 15.9% |
| `mlx5e_xdp_mpwqe_add_dseg` | 5.6% | 4.8% |
| `retbleed_return_thunk` | 3.9% | 4.5% |

Inside `__xsk_map_redirect`, 94% of XPM's samples fall on the instructions right after the
zero-copy receive returns (`cmpq $0,0x320(%r12)`, the socket's flush-list check), which
usually indicates a stall on that load or skid from the receive itself.
`perf c2c` (all CPUs) shows no contended *kernel* cache line for XPM; its top HITM lines are
user-space lines shared by XPM's native NF threads and port-0 TX thread (CPUs 25–27).

## 3. Interpretation
- **On this kernel the simple adapter beats XPM by 17–24% at 64, 1024 and 1518 B;
  XPM wins only at 128 B** (+22%). H0 ("the adapter matches XPM") is therefore *not refuted*;
  for 3 of 4 sizes the adapter is faster.
- XPM's ceiling is not in XPM's own datapath (no internal drops, plenty of frames): it is
  the kernel's per-packet work on the shared IRQ CPU, and the extra work is concentrated in
  delivering each packet to XPM's ingress AF_XDP socket. Why that step costs XPM ~15× more
  samples than the DPDK PMD's socket is **not yet explained**: kernel-line contention was not
  found, and need_wakeup was ruled out. Remaining suspects: socket/UMEM configuration
  differences (XPM shares one UMEM across both ports; ring sizes; aligned vs unaligned chunks),
  memory placement of XPM's socket, and the 6.8.0-138 → 149 regression.
- Because both run on the same kernel, NIC, driver and IRQ placement, this is an
  implementation cost of XPM's socket path, not shown to be inherent to the architecture —
  but until it is fixed and re-measured, the paper cannot claim a datapath advantage over
  this adapter.

## 4. Claims
| Claim | Status |
|---|---|
| XPM's mixed-chain datapath outperforms the simplest ONVM-only alternative | **Refuted** on kernel 6.8.0-149 (adapter faster at 64/1024/1518 B) |
| XPM is faster at 128 B | Supported (2.85 vs 2.34 Mpps) |
| XPM's ceiling is inside XPM | Refuted (0 internal drops; limit is kernel softirq on CPU 23) |
| need_wakeup removes the gap | Refuted (2.81 vs 2.83 Mpps) |
| XPM's extra cost is in kernel delivery to its AF_XDP socket | Supported (`__xsk_map_redirect` 32% vs 2%) |
| Cause of that extra cost | Untested / open |

## 5. Limitations
- One kernel (6.8.0-149); the 138 → 149 change was not isolated (needs a reboot into 138).
- The need_wakeup run covered 64 B only (the ceiling is size-independent in the main campaign).
- Profiles are one 30 s point per system; sample attribution inside `__xsk_map_redirect` has skid.
- XPM uses 8 busy cores, the adapter 6 (dedicated) or 4 (fused); per-core efficiency favours the adapter further.

## 6. Next highest-priority experiment
Give XPM's port-1 ingress socket the PMD's configuration one item at a time (separate UMEM
per port instead of one shared UMEM; the PMD's ring sizes; socket created on a NUMA-3 CPU),
re-profiling CPU 23 at 2.7 Mpps after each change; then repeat both systems on kernel 6.8.0-138.
