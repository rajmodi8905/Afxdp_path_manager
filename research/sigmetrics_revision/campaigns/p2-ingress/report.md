# P2 stage report: why the O2A chain runs out of receive buffers

Campaign directory on amma: `~/Afxdp_path_manager/bench/.build/sigmetrics2027-p0-resume/bench/results/p0-resume/`.
- Blocks `e1-threshold-01`, `e1-irq-and-brackets-01` and the pilot were run by Harsh's Codex session (16 Dec, 14:05–14:45 IST).
- Block `e1-pacing-01` was run from Codex's own prepared plan on 16 Dec, 17:20–17:36 IST.
- Build: `harsh-ai-p0-resume` (deferred drop plus ingress instrumentation), `bin/onvm_mgr_combined.ingress` and `.default`.
- Setup: O2A, 2 ONVM + 2 native NFs, paired profile, port IRQs on CPU 23, 30 s points.
- Per-point summaries are in `data/`, written by `summarize.py`.

## 1. Work completed
- **Threshold sweep:** 27 points at 64, 128 and 1024 B, three rates per size bracketing the archived loss threshold, 3 repetitions. Ten more points extend the brackets.
- **I5, interrupt placement:** the port-1 RX interrupt moved from CPU 23 onto the port-1 RX poller core (28). 128 B, at 3.2 and 3.5 Mpps, 3 repetitions each, with its own same-session baseline.
- **I6, arrival burstiness:** generator trains of 16 packets against regular pacing, at the same mean rate. 128 B, at 3.2 and 3.5 Mpps, 3 repetitions each. The instrumentation-free build ran alongside (B-threshold-release).

## 2. Measurements

| Condition | Loss % (3 runs) | NIC `rx_out_of_buffer` (median) | Drops by state (all runs) | Free frames at loss (min, median) |
|---|---|---|---|---|
| 128 B 3.2 Mpps, IRQ on CPU 23 (I5 baseline) | 0.002, 0.002, 0.005 | 2,036 | kernel servicing 8,559 | 24,288 |
| 128 B 3.2 Mpps, IRQ on RX poller | 0.000, 0.000, 0.000 | 0 | — | 22,748 |
| 128 B 3.5 Mpps, IRQ on CPU 23 | 2.9, 2.2, 2.4 | 2.52 M | UMEM exhaustion 3.30 M, kernel servicing 4.61 M; "delayed return" flag on 4.69 M | 1,744 |
| 128 B 3.5 Mpps, IRQ on RX poller | 27.2, 29.1, 29.3 | 30.5 M | UMEM exhaustion 70.8 M, fill starvation 19.0 M | 0 |
| 64 B 4.25 Mpps | 5.0, 5.1 | 6.37 M | kernel servicing 12.7 M | 22,271 |
| 1024 B 4.10 Mpps | 1.55, 1.68 | 1.98 M | kernel servicing 3.95 M | 23,392 |
| 128 B 3.5 Mpps, regular pacing (I6) | 0.64, 0.70, 2.48 | 0.73 M | kernel servicing 1.96 M, UMEM 2.05 M | 22,495 |
| 128 B 3.5 Mpps, trains of 16 (I6) | 0.016, 0.012, 0.059 | 17,107 | kernel servicing 91,628 | 23,488 |
| 128 B 3.2 Mpps, regular / trains of 16 | 0.0004–0.002 / 0.003–0.054 | 1,160 / 3,673 | kernel servicing only | 24,320 |
| 128 B 3.2 / 3.5 Mpps, release build (no instrumentation) | 0.007–0.013 / 8.6–14.8 | n/a | n/a | n/a |

Where the run produced the figure, the Fill ring at loss stays near 7,300 entries.

## 3. Scientific interpretation
- **At and just below the threshold, at all three sizes, the NIC drops while software has buffers to give.**
  - About 22,000–24,000 home-pool frames are free and the Fill ring holds about 7,300 entries, yet mlx5 reports `rx_out_of_buffer`.
  - So neither total UMEM exhaustion nor Fill-ring starvation explains this loss.
  - The descriptors are not moving from the Fill ring into the hardware receive queue in time. That work belongs to the kernel's NAPI poll on the interrupt CPU, so we call it kernel servicing delay.
- **The interrupt-placement intervention supports that reading.**
  - Putting the port-1 interrupt on the RX poller's core removes the residual loss at 3.2 Mpps (NIC drops 2,036 → 0).
  - At 3.5 Mpps the same move collapses throughput: the poller and NAPI now compete for one core, frames stop returning and the pool empties.
  - This is one variable changed with a same-session baseline. It is causal evidence that servicing on the interrupt CPU matters, not only a correlation.
- **Above the knee at 128 B, a second mechanism appears.**
  - Free frames fall to about 1,700, and most drops carry the "delayed return" flag: frames stay held downstream (crossing plus ONVM chain) longer than they arrive.
  - That is UMEM exhaustion caused by downstream saturation, not by the ingress path itself.
- **Burstiness is refuted as a cause of the threshold loss.**
  - At 3.5 Mpps, trains of 16 cut loss by about 40× (0.6–2.5% to 0.01–0.06%).
  - At 3.2 Mpps they slightly raise residual loss (both small).
  - Larger arrival batches let the kernel and the manager amortise per-batch work. That again points at per-batch servicing cost, not burst overflow.
- **The instrumentation does not cause the loss.**
  - The instrumented build lost less than the release build in the same session (3.5 Mpps: 0.6–2.5% instrumented against 8.6–14.8% release).
  - The run-to-run spread near the knee is large, so we claim only "no measurable added loss", not a speed-up.

## 4. Claims
| Claim | Status |
|---|---|
| Threshold loss at the O2A ingress is total UMEM exhaustion | Refuted at and below the knee; true above the knee at 128 B (downstream delayed return) |
| Threshold loss is Fill-ring starvation | Refuted (Fill near 7,300 at loss) |
| Threshold loss is kernel servicing delay on the interrupt CPU | Partially supported (state evidence at 3 sizes plus I5 intervention at 128 B) |
| Arrival burstiness causes the loss | Refuted for 128 B (bursts reduce loss at 3.5 Mpps) |
| Instrumentation adds measurable loss | Not supported (no added loss observed) |

## 5. Remaining limitations
- The hardware receive-queue occupancy cannot be read directly. "Kernel servicing" is inferred from free and Fill populations, and from the intervention.
- The I5 and I6 interventions ran at 128 B only. The NIC receive-queue depth (I4) and UMEM or Fill size (I1–I3) blocks were not run; the observed free and Fill populations make I1–I3 unlikely to matter below the knee.
- The sampler runs at 1 ms, so sub-millisecond bursts are not resolved.
- Near the knee the variance is high: same-condition 3.5 Mpps runs range from 0.6% to 2.9% loss across blocks.

## 6. Next highest-priority experiment
Pin NAPI to a dedicated core next to the poller, not to CPU 23 and not shared with it, and repeat I5 at 3.5 Mpps for 64, 128 and 1024 B. If the knee moves up, kernel servicing is the binding cost. Then try the RQ-depth block (I4, needs a recorded `ethtool -G` change).
