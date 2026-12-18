# SIGMETRICS 2027 progress

**Continuing this work? Start with [HANDOVER.md](HANDOVER.md).**

One-day scope agreed 2026-12-16. P0 packages only, with existing measurements reused. See the [claim ledger](claim_ledger.csv) and [decision](final_review.md).

The follow-up resumes C0 and E1 from Raj's pinned branches in an isolated checkout. The [local report](campaigns/p0-resume/report.md) records the fixture checks. The [live acquisition report](campaigns/p0-resume/live-acquisition.md) records the subsequent authorized hardware runs.

| Package | Implementation and execution | Gate status |
|---|---|---|
| E0 | Verified release and evidence checksums. Rebuilt locally and ran unit tests. Regenerated the archived paper outputs. Independently audited 320 groups and inventoried 4,967 attempts. Corrected PDF checksum and DPDK checkout metadata. [Report](campaigns/e0-archive/report.md) | Archived anchors verified; new anchor reruns omitted per scope. |
| C0 | Audited the ownership transitions and both IPC directions at 1514 B L2. Verified Raj's deferred-drop fix locally and added coverage for TX backpressure, signal-driven shutdown and policy versus enqueue-failure counting. Qualified the collector on the testbed and ran eight matched forwarding points at 1.0 Mpps. [Transition matrix](ownership_transition_matrix.md) | Deferred-drop invariant supported in the local fixture. Forwarding overhead assessed at one common load. Live manager recovery, DMA, near-PDR overhead and drop-heavy overhead remain open. |
| E1 | Reconciled 56 archived O2A runs. The observed loss site was DUT ingress receive-buffer unavailability. Qualified eight live pilot points at 64 B and 2.95 Mpps using Raj's instrumentation with C0. [Historical report](campaigns/e1-historical/report.md) | Partially supported. The instrumentation qualified at the pilot load. A load sweep and causal interventions remain open. |
| E2 | Reused identical-build 64/1024 B confirmations and interleaved common-load trials. Recomputed paired effects. [Controls](baseline_comparison.md#e2--copy-versus-transfer) | Conditional crossover verified. Mechanism, same-build size sweep and session repeat remain open. |
| E3 | Checked simpler callback/worker adapter, versioned AF_XDP and virtio-user references, removed generalized legacy KNI claims. [Controls](baseline_comparison.md#e3--mechanism-and-alternative) | Partial. Modern alternatives lack measured mixed-workload comparison. |
| E4 | Inspected classifier and verified scope of pass-through and mlx5 steering. [Controls](baseline_comparison.md#e4--linux-coexistence) | Open. No qualified simultaneous Linux/NF co-load records. |
| E5 | Verified earlier realistic-NF oracle and A2O/O2A hardware gates. Added local both-direction MTU-size validation. [Controls](baseline_comparison.md#e5--workloads-and-mtu) | Functional scope established. Realistic throughput, A2O PDR and physical MTU remain open. |
| E6 | Reused corrected legacy PMD and FLASH data. Inspected author paper and versioned docs and tracked failed multi-NF attempts. [Controls](baseline_comparison.md#e6--single-kind-references) | Partial. Matched multi-NF FLASH and modern PMD measurements remain open. |
| R1 | Revised manuscript and added evidence/decision/compliance records. Original draft kept as source input. | Review draft delivered; submission readiness unresolved. |
| M1, E7, C1, E8, E9 | Outside one-day scope. | Deferred. |

## Status 2026-12-18 ~17:30 IST
- E5 1518 B complete (20 kpps, AES-bound; all points valid). P5 report written.
- P4 report written: adapter faster at 64/1024/1518 B, XPM at 128 B. need_wakeup refuted as the fix
  (2.81 vs 2.83 Mpps). Profile: XPM's extra kernel cost is in `__xsk_map_redirect` (32% vs 2%); cause open.
- Claim ledger updated (novelty performance part, independent chains and stability refuted;
  TCP coexistence partially supported).

## Status 2026-12-18 ~16:00 IST

- P4 complete: the competing adapter beats XPM by ~20-24% at 64/1024/1518 B; XPM wins at 128 B. XPM's limit is ingress kernel refill on the shared IRQ core; candidate XPM fix (need_wakeup, opt-in) built, awaiting hardware.
- amma froze a second time (17 Dec 18:16 IST, E4 tcp-queue at 90%). E3 split-IRQ and E4 tcp-queue are dropped (user decision) and reported as a stability limitation.
- E5 1518 B audit fixed offline; rerun pending.
- Root expired; next queue: `run-scripts/resume-seq3.sh` (see HANDOVER.md section 4).

## Next iteration (brief of 2026-12-16), status 2026-12-17 13:00 IST

| Priority | Work and evidence | Status |
|---|---|---|
| P1 ownership | Drop-path frame leak fixed on `p1-ownership-fix`. Deterministic tests: every frame returned exactly once, 0 failures in 5,000 random kills. Overhead at 1 Mpps: −0.06% to +0.01%. [Report](campaigns/p1-ownership/report.md) | Supported. Unsupported failure conditions listed in the report. |
| P2 ingress loss | Threshold loss occurs with ~23,000 free frames and a full fill ring: kernel servicing of the hardware RQ, not UMEM exhaustion or fill-ring starvation. IRQ on the polling core removed loss at 3.2 Mpps. Burstiness refuted (bursts of 16 cut loss ~40×). [Report](campaigns/p2-ingress/report.md) | Causal explanation supported at the tested loads. |
| P3 copy vs transfer | Transfer keeps cache misses ~35/pkt at all sizes; copy rises to 66 and p99 is up to 53 µs worse at 1518 B. Equal at 64–128 B. [Report](campaigns/p3-copy-transfer/report.md) | "Copy helps small packets by early frame return" partially supported; no throughput effect at this load. |
| P4 competing adapter | Probe qualified (6/6 points, 0 loss). TX zero-copy qualification passed. Main campaign running. | Running. |
| P5 deployment | A2O 64/1024/1518 and O2A 1518 complete. E5 64 B complete. E3 and E4 first runs were testing artifacts (shared IRQ core; single-queue TCP on the XSK path); fixed harness reruns queued after P4. [Data](campaigns/p5-deployment/data) | Partly complete. |
| P6 references | Vanilla FLASH chain mode never signals readiness; DPDK 24.11 does not build on amma. | Blocked. |

### Testbed incident, 2026-12-17

- amma froze at 03:31 IST during the E3 split-IRQ rerun (journal ends abruptly, no crash dump) and was rebooted by someone at 11:12 IST. Cause unknown.
- The reboot loaded kernel 6.8.0-149 (installed 2 Dec). All earlier results used 6.8.0-138. P4, E5 1518 B, E4 and E3 reruns are on 6.8.0-149; cross-campaign comparisons must note this.
- After reboot, the empty USB root hub `usb3` looped on runtime suspend, keeping CPU 8 ~100% busy in kernel work. A generator worker on CPU 8 was stalled ~65 ms at the warmup-to-measurement switch, so every point failed the 1% collector-window check. With the user's approval, `/sys/bus/usb/devices/usb3/power/control` was set to `on` (CPU 8 busy: 0.6%). Collector windows returned to 5.012–5.013 s. To be set back to `auto` at the end.
- Reboot side effects restored to pre-freeze values: node-3 hugepages 1024, test-port channels 1, `/run/dpdk` recreated. The XPM checkout's git metadata lived in `/tmp`; it now has its own repository at the same commit with a clean tree.
- The P4 adapter NF occasionally takes more than 10 s to exit after a completed measurement. The queue retries only that case (at most 3 times) and keeps each failed attempt under `p4-adapter-run/aside/`.
