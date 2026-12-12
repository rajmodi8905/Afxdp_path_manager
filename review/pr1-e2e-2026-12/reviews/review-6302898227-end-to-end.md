## End-to-end hardware review of `3de0d27` (11 December 2026)

This review checks what the handover says is done, on amma, with the server to ourselves. Before starting I confirmed Harsh's controllers had stopped at 11:25 UTC, the hardware lock was free and no XDP was attached. Everything was built from a fresh clone of `final-manager-release` at `3de0d27` and run through Harsh's own harness (`b9fc0be` + the teardown fix), with his frozen generator, profiles and runtime-cleanup helper. Every completed point restored the host (`cleanup_verified=true`). All raw data is kept on amma under `/var/lib/pr1-e2e/bench/results/`.

### Verdict

| Area | Result |
|---|---|
| Fresh-clone build following the README | **Pass**: DPDK, `make build` and `make test` ("All local tests passed"); `git status` clean afterwards |
| Route correctness, all 4 routes × release and validation builds | **Pass, 8/8**: about 20,010 packets per route, `copy_rx/tx_delta = 0` everywhere |
| Spot re-runs of the published PDRs (12 cases × 3 × 30 s) | **Rates reproduce**: every run within 0.3% of the published rx. The 0.1% loss gate reproduces at 1024 B for all 5 variants and at 64 B for FLASH and stock OpenNetVM, but **not** at 64 B for native-only (1/3), ONVM-only (1/3) and XDP_TX (0/3) |
| **F1 (O2A PDR 0.165 Mpps)** | **A measurement artifact on the collector side, not a PR defect.** Root cause below. The published O2A PDR and the O2A-vs-KNI comparison are invalid |
| NF kill under load | Host restored 6/6, but **the manager segfaulted in 1 of 6 NF kills** |

### F1: the O2A ceiling is the generator NIC dropping correct frames

The O2A numbers in experiment 1 are not the DUT's capacity, and not a correctness bug in the manager.

1. **Same binaries, different outcome.** The manager source is identical between `341ee4b` (measured) and `3de0d27`; only the Makefile changed. I ran a 2×2 swap at 944 kpps: Harsh's frozen `onvm_mgr_combined` vs a clean build, crossed with the system `/usr/local` libxdp vs a root-owned libxdp 1.6.3. All four ran with 0% loss and 99.4–99.8% generator acceptance, including his exact binary with his exact library. On 3 December the same 944 kpps point accepted only 20%.
2. **The collapse is intermittent and only affects O2A.** Today, O2A at 64 B runs cleanly at 0.94, 1.18 and 1.42 Mpps in most runs. But some runs (at 1.0, 1.89, 2.83, 3.78 and 7.55 Mpps) collapse to a steady ≈0.19 Mpps accepted, whatever the offered load, which shows up as 80–97% "loss". Bad runs cluster in time. Native-only and ONVM-only at 1.89 Mpps, and native-only at 7.55 Mpps, were clean *inside* the bad windows. Turning the NIC's MPWQE transmit off doesn't change it, and neither do the ONVM NF start order or the UMEM (a hugepage memzone on NUMA3 in both cases).
3. **The DUT forwards every frame correctly in the bad state.** In run `162524-o2a-64-1888446-r1` (89.7% loss):
   - DUT port1 received 19,182,635 frames; XDP redirected 19,087,350.
   - All four NFs processed every frame with `hop_failures=0`; the cross-chain export reports `copied=0 failures=0 ring_full=0`; the frame audit accounts for all 65,536 frames.
   - DUT port0 transmitted 19,087,355 frames, and the generator port physically received **exactly 19,087,355** (`rx_packets_phy`), of which only **1,947,644** reached its vport (`rx_vport_unicast_packets`).
   - No drop or discard counter on any of the four ports accounts for the difference.
4. **The bytes on the wire are right.** A temporary kprobe on `mlx5e_xmit_xdp_frame[_mpwqe]` (removed afterwards) sampled 479,277 frames at the DUT's transmit during that bad run. Every one carried one of the 56 per-flow destination MACs (`0a:c0:eb:bf:c0:00`–`…:37`, about 1.8% each) and source `08:c0:eb:bf:ef:cb`. When the generator NIC does accept these frames, its collector validates all of them (sequence and flow checks, 0% loss at 1.89 Mpps).

So the generator's NIC (`enp193s0f0np0`, c1:00.0) silently discards correct O2A frames between PHY and vport, intermittently, above a load threshold that varies (about 0.2 Mpps on 3 December; about 1–1.9 Mpps today). The one thing that makes O2A traffic different at that port is its source MAC: O2A frames leave DUT port0 carrying port1's MAC (`…:cb`, the "reflected ingress destination" the harness expects), while every other variant's frames carry the MAC of the link they arrive on. I haven't proven this is the trigger; it's the next experiment.

**Consequences for the paper:**
- The O2A PDR (0.164–0.166 Mpps), the README's O2A/KNI PDR table and the conclusion that O2A is 2× below KNI all have to be withdrawn.
- In clean-state runs, O2A forwards 1.42 Mpps at 64 B and 1024 B with ≤0.03% loss over 30 s. That's **8.5×** the published PDR and **4.5×** KNI's PDR. Its true PDR is unknown until the collector is fixed.
- In clean-state runs O2A also forwards 1.89 Mpps with 0% loss, so the historical 1.89 Mpps overload figure may be right.
- Every experiment-1 and experiment-2 point that crosses ONVM→AF_XDP needs a per-point check of the generator's `rx_vport_unicast_packets / rx_packets_phy`. Any point below about 0.97 should be marked collector-limited. Every other variant in experiment 1 stays at 0.977–1.0.

**Suggested fixes, cheapest first:**
1. Make the collector immune: one `rte_flow` catch-all rule to a collector queue, or rewrite the O2A egress source MAC to port0's own MAC.
2. Re-measure O2A's PDR at 64/1024 B, then re-run the KNI comparison.
3. Keep the TX-side byte check as a methodology note for the artifact appendix; it's the kind of evidence reviewers look for.

### Spot re-runs (3 × 30 s at the published PDR)

Pass = rx within ±5% of the published median **and** loss ≤0.1% in at least 2 of 3 runs. Same harness, profiles and generator as experiment 1.

| Variant | Size | Published PDR rx (Mpps) | Our rx (Mpps), 3 runs | Our loss % | Pass |
|---|---|---|---|---|---|
| native-only | 64 | 4.2782 | 4.2765 / 4.2696 / 4.2799 | 0.116 / 0.278 / 0.036 | **no (1/3)** |
| native-only | 1024 | 3.7954 | 3.7956 / 3.7954 / 3.7935 | 0.008 / 0.013 / 0.064 | yes |
| ONVM-only | 64 | 3.7434 | 3.7360 / 3.7433 / 3.7341 | 0.206 / 0.010 / 0.256 | **no (1/3)** |
| ONVM-only | 1024 | 3.3722 | 3.3725 / 3.3726 / 3.3727 | 0.015 / 0.012 / 0.012 | yes |
| FLASH | 64 | 4.3868 | 4.3867 / 4.3870 / 4.3862 | 0.044 / 0.037 / 0.055 | yes |
| FLASH | 1024 | 4.4661 | 4.4649 / 4.4649 / 4.4661 | 0.027 / 0.028 / 0.000 | yes |
| stock OpenNetVM | 64 | 7.2237 | 7.2236 / 7.2230 / 7.2242 | 0.010 / 0.018 / 0.002 | yes |
| stock OpenNetVM | 1024 | 6.0517 | 6.0521 / 6.0521 / 6.0511 | 0.003 / 0.002 / 0.019 | yes |
| XDP_TX | 64 | 26.7845 | 26.7534 / 26.7541 / 26.7570 | 0.134 / 0.131 / 0.120 | **no (0/3)** |
| XDP_TX | 1024 | 9.3312 | 9.3312 / 9.3312 / 9.3312 | 0.000 / 0.000 / 0.000 | yes |
| O2A, offered 1.4163 Mpps | 64 | 0.1657 | 1.4163 / 1.4163 / 1.4163 | 0.000 / 0.003 / 0.000 | clean at 8.5× the published PDR |
| O2A, offered 1.4163 Mpps | 1024 | 0.1643 | 1.4160 / 1.4159 / 1.3258 | 0.020 / 0.031 / 6.39 (F1) | clean at 8.6× the published PDR (2/3) |

The 6.39% run is F1 again: the DUT transmitted all 49,797,188 frames, and the generator port physically received 49,797,188 but passed only 47,012,868 to its vport.

The 64-byte PDRs of the three AF_XDP-receive systems sit exactly on today's loss edge. Their rates reproduce to 0.3%, but the loss gate fails in most runs. That is what F6 predicts: no CPU isolation, turbo and C-states on, a shared host. Before claiming these PDRs in the paper, report them with the platform state, or re-search them on a controlled host.

### NF kill under load

I sent SIGTERM or SIGKILL to an ONVM NF (`bridge` or `simple_forward`) during a 1 Mpps point, on ONVM-only and O2A: 6 runs in total. Every kill landed in warmup, so the harness correctly aborted the point ("DUT process population changed during warmup"). Every run then restored the host: no XDP left on the four ports, prefixes cleaned, irqbalance resumed. In the O2A SIGKILL run, the manager tore down cleanly and the frame audit accounted for all 65,536 frames.

**In 1 of 6 runs (SIGTERM to `bridge`, ONVM-only, point `165732-onvm-64-1000000-r1`) the manager segfaulted during teardown:** `segfault at 40 ... error 4 in onvm_mgr_combined ... likely on CPU 29`. That's a NULL+0x40 read in a non-main thread, at binary offset `0x32c9b0`, inside a loop that walks a linked list until it hits NULL. An identical repeat did not crash. Please rebuild with `-g`, reproduce it with core dumps on (10–20 SIGTERM kills during measurement), and fix it before claiming graceful NF-failure handling. Experiment 11 (recovery) also needs kills *during measurement*, not warmup.

### Not checked

- The libc `memcpy` uprobe audit didn't run: the kernel rejected my uprobe definition (`EINVAL`). So there is no new copy-free evidence beyond the gate counters (`copy_rx/tx_delta = 0` on all 8 routes) and the manager's own `copied=0` cross-chain counters.
- I ran spot checks only, not the full matrix.
- None of Harsh's checkouts, frozen inputs or results were changed.
- No other users' services were stopped, and turbo, C-states and CPU isolation were left as they are, so F6 is still open.

### Other findings

- **Security, amma:** `/usr/local/lib/libxdp.so.1.6.0` (and `libxdp.a`) are owned by `raj.modi` with group write. Every root run of the manager, FLASH and the harness loads that library, so any process running as that user can get root. Our runs used a root-owned libxdp 1.6.3; the 2×2 above shows it makes no performance difference. Suggest `chown root:root` and `chmod 755` on them.
- **Security, amma:** `/etc/sudoers.d/afxdp-bench-session` sets `timestamp_type=global, timestamp_timeout=60`. One `sudo` password entry gives every process of that user 60 minutes of root.
- **Build, amma only:** the README's libxdp build step fails on amma because `/usr/include/bpf` no longer matches its `libbpf-dev 0.5.0` package (`dpkg -V`). It builds with the package's own headers. This is a host problem, not a PR problem, but a README note would help.
- **Harness portability (not the PR):** each of these stopped a relocated run before it measured anything:
  - the harness only accepts output paths containing `/bench/results/`;
  - it derives DPDK prefixes from the output name, so long names overflow the 108-byte socket-path limit;
  - it needs `git rev-parse` to work on the implementation root.
