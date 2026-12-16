# Campaign p6-references · plan

Owner: P6 workstream. All hardware steps run as root, serialized by the lead. Nothing here has run on hardware.

## Purpose and hypotheses

- A (equivalent-chain FLASH): determine whether a vanilla-FLASH multi-NF chain can run on the stock kernel. Result: **blocked** (`flash-chain-feasibility.md`). Optional, not vanilla: measure FLASH's own in-process AF_XDP-US design with five application-level fixes at 2 and 4 stages, against XPM native 2/4-NF chains with the same generator, loss rule and DUT CPU budget.
  - H-A: the XPM native chain's PDR is within the paper's "on par or a little less" band of the patched AF_XDP-US chain at the same length. Refuted if AF_XDP-US PDR exceeds XPM's by more than the run-to-run spread (non-overlapping bootstrap CIs) at 2 and 4 stages for 64 B. Either outcome is reported if the variant is used at all.
- B (contemporary DPDK AF_XDP): bound modern single-queue AF_XDP PMD forwarding (testpmd macswap, DPDK 24.11.8) at 64/128/1024/1518 B. Purpose: a reference, not a hypothesis test. **Blocked** until the amma libbpf header/library mismatch is resolved (`dpdk2411-reference.md`).

## Preconditions (user steps, no root)

1. B only: resolve the libbpf blocker (admin decision), then `bash bench/baselines/dpdk2411_af_xdp/setup.sh`. It verifies MD5, SHA-256 and the git-tag tree identity and writes `~/xpm-next/p6-references/dpdk-24.11/build-manifest.json`. About 10-15 min on two cores at nice 19. Do not run it during measurements.
2. A only, and only if the authors approve a non-vanilla variant: `bash bench/baselines/flash_vanilla/setup_afxdp_us.sh`, which builds `monitor` and `userspace-chain` into `bench/.build/flash_afxdp_us` (light build).
3. `python3 -m unittest bench/tests/test_p6_references.py` must pass on the harness checkout.

## Hardware runs (root; one variable changed at a time)

Qualification first (root), one point per variant at 100 kpps, 5 s, 64 B, run through the transactional runner:

```
sudo python3 bench/paper/run_point.py --variant flash_afxdp_us_fixed_2 --frame-size 64 --offered-pps 100000 --duration 5 --repetition 1 --output bench/results/p6-qual-<date>/us2
# likewise flash_afxdp_us_fixed_4, dpdk2411_af_xdp_testpmd
```

Gates: `point.json` with `correctness_pass` true and zero generator errors (wrong hop/MAC/path, duplicates). For AF_XDP-US: the per-stage counters in `raw/app.log` must cover all delivered packets, `capacity-steering-readback-*.txt` must show all 56 rules "Direct to queue 0", and the monitor must still be alive at the end. If qualification fails, stop and record. Do not iterate on FLASH beyond the five documented fixes.

NDR/PDR (root), same controller and loss rule as the paper's loss-load stage (NDR 0 %, PDR 0.1 %, 5 s survey, 5 × 30 s confirmations, latency at 10/50/90 % of PDR):

```
# A (only if approved): FLASH AF_XDP-US vs XPM native, 2 NF
sudo python3 bench/review/ndrpdr.py --harness-root . --implementation-root <xpm-build> \
  --output bench/results/p6-references-<date>/us2 \
  --variants combined_manager_native_only flash_afxdp_us_fixed_2 --sizes 64 128 1024 1518
# A, 4 stages: flash_afxdp_us_fixed_4 here; the XPM native 4-NF counterpart comes from the matched harness
# (bench/review/matched_baselines.py --kinds native, length 4), so state the harness difference
# or extend ndrpdr's fixed BENCH_NATIVE_NFS=2 before claiming a paired 4-NF comparison.
# B:
sudo python3 bench/review/ndrpdr.py --harness-root . --implementation-root <xpm-build> \
  --output bench/results/p6-references-<date>/dpdk2411 \
  --variants dpdk2411_af_xdp_testpmd --sizes 64 128 1024 1518
```

The variable changed within each campaign is only the variant. Size is swept, and everything else (generator, flows=56, DUT budget 24-31, IRQ CPU 31 for the references, XPM's own layout for XPM) is fixed by the variant definitions.

Expected volume: about 10-14 survey points plus 15-25 confirmation/latency runs of 30 s per (variant, size). For 3 variants × 4 sizes that is roughly 12 cases × ~35 points × ~45 s ≈ 5-6 h including setup and teardown per point. A alone (2 variants × 4 sizes) ≈ 3.5 h, B alone ≈ 2 h.

## Records

Per point (existing contract): `metadata.json`, `point.json`, `generator/result.json` with the per-flow sequence bitmap and raw latency samples, `raw/app.log` (AF_XDP-US per-stage counters and XSK drop statistics; testpmd stats), `raw/build-manifest.json` (FLASH fix-patch SHA or DPDK binary hashes), `raw/fairness.json` / `raw/reference-config.json`, `raw/state/capacity-steering.json`, steering readback, IRQ plan, thread affinity, CPU accounting, and cleanup evidence. Per campaign: `acquisition-manifest.json` with frozen input hashes; `protocol.json` records `p6_reference_selection` whenever a P6 variant or 1518 B is selected.

## Analysis

`bench/review/report_ndrpdr.py` turns campaign records into NDR/PDR tables and latency CDFs (median of five runs, 95 % bootstrap CI), as for the paper's loss-load stage. Report CPU efficiency (cycles per delivered packet) from the existing CPU accounting. Label every AF_XDP-US number "patched AF_XDP-US (not vanilla FLASH)". Label DPDK 24.11 as a single-kind I/O reference with MAC-swap-only work.

## Refutation

- H-A is refuted as stated above. The vanilla-FLASH blocker is refuted only if a FLASH commit appears that runs `userspace-chain` (or another chain) correctly on a stock kernel without our patch; re-check `git log 5bb8c14..origin/HEAD` before any run.
- The ONVM-on-24.11 assessment (`dpdk2411-reference.md`) is refuted if a single-port 24.11 PMD run shows the copy path (`mbuf->pool != umem->mb_pool`) being taken, or if a cross-port layout turns out to be the compared one.
