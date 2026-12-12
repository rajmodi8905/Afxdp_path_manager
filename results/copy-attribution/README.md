# Zero copy versus copy: cost attribution, 24 of 24 cases

Experiment 3 of the [PR #1 review plan](../../docs/review-status.md). It compares
the zero-copy manager with the earlier copy implementation (`zc_bench_base` at
`cc8b53a42e5f5bb550fe3cca6cc2344d11f440dc`) on the same hardware. Frame sizes
are 64, 128, 512 and 1024 bytes at 1 Mpps (both designs keep up) and 8 Mpps
(overload) offered. Each case has five paired repetitions, with uninstrumented
runs for throughput and `perf` runs for cycles, cache misses and per-function
profiles. Acquisition ran from 21:20 UTC on 11 December to 01:15 UTC on 12 December.

- Acquisition: PROF checkout `review-copy-profiling` at
  `3d63b6f1ebd159dbf3b57705be14664d43766181`, unchanged from the handover.
- Server data: `bench/results/review-full-20261203/03-copy-attribution` on amma
  (9.4 GB, including every `perf.data`).
- Published here: `campaign-status.json`, `acquisition-manifest.json`, all
  252 point records under `points/`, and the unmodified report from
  `bench/review/report_copy_profiles.py` under `analysis/`. That report includes
  `paired-gains.csv`, `summary.csv`, `function-attribution.csv` and the figures.
  `SHA256SUMS` lists every published file.

Change of zero copy relative to copy: median of five paired runs, with the
reporter's bootstrap band.

| Bytes | Offered Mpps | Throughput change | Cycles/packet change | Cache misses/packet change |
|---|---|---|---|---|
| 64 | 8 | +32.5% [+32.1, +34.8] | -24.5% [-25.9, -24.3] | -57.3% [-58.6, -56.0] |
| 128 | 8 | +26.2% [+24.3, +29.3] | -20.9% [-22.7, -19.5] | -63.4% [-64.6, -61.2] |
| 512 | 8 | +29.2% [+27.7, +34.5] | -22.6% [-25.6, -21.7] | -81.5% [-82.2, -79.2] |
| 1024 | 8 | +55.8% [+53.7, +60.2] | -35.8% [-37.5, -34.7] | -84.9% [-85.2, -84.4] |
| 64 | 1 | +0.0% [-0.0, +0.0] | +0.2% [+0.0, +0.3] | -25.7% [-26.9, -22.2] |
| 128 | 1 | -0.0% [-0.0, +0.0] | +0.3% [+0.2, +0.4] | -32.7% [-36.0, -32.0] |
| 512 | 1 | +0.0% [+0.0, +0.0] | +0.6% [+0.6, +0.8] | -58.8% [-59.8, -58.2] |
| 1024 | 1 | +0.0% [+0.0, +0.0] | +1.2% [+1.1, +1.5] | -66.2% [-67.7, -65.9] |

At 8 Mpps the zero-copy design forwards 26–56% more packets, with 21–36% fewer
cycles and 57–85% fewer cache misses per packet. At 1 Mpps both forward
everything, and zero copy still has 26–66% fewer cache misses per packet.

## Read these numbers with the review findings

- 8 Mpps rows are overload throughput, not loss-bounded PDR.
- The bands are percentile bootstraps of five runs; their 95% coverage claim is
  still open (F5).
- The function profiles show NetworkManager and Xorg samples on measurement
  cores, so the host was not isolated (F6).
- The report stage first failed: `perf` 6.8 refuses to read a `perf.data` file
  that isn't owned by the user running it, and the reporter runs as root on files
  owned by `raj.modi`. A root loop changed ownership of new `perf.data` files to
  root (content and hashes unchanged), and the stage was restarted. All 8 profiles
  then validated. `report_copy_profiles.py` should call `perf report -f` or run as
  the file owner.
