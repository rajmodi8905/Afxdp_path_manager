# Final non-IPC benchmark results — 1 December 2026

**7 variants, 28 size cases and 84 final repetitions completed and verified.**
Frames are 64, 128, 512 and 1024 Ethernet bytes including FCS. Each case has
three independent 30-second runs, each with a five-second warmup. KNI is
included; direct AF_XDP/DPDK IPC is excluded.

Start with [final-results.csv](analysis/final-results.csv), the authoritative
28-row table. It includes actual offered load, forwarding, loss, latency,
CPU metrics, run-level variation, ordering and source-limit flags.
[RESULTS_README.txt](analysis/RESULTS_README.txt) explains metric definitions,
host paths, protocol history and interpretation. Its paths describe the full
server acquisition; this directory is the compact Git snapshot described below.

## Observed forwarding

Median forwarded Mpps across three runs. Actual offered load and loss differ
between cases; read them alongside these values in the final table. These are
stress-load observations, not maximum zero-loss throughput claims.

| Implementation | NF hops | 64 B | 128 B | 512 B | 1024 B |
|---|---:|---:|---:|---:|---:|
| XDP_TX | 0 | 27.551 | 21.236 | 10.173 | 7.254 |
| Standalone DPDK l2fwd | 0 | 19.596 | 19.893 | 12.711 | 7.434 |
| Our native AF_XDP manager | 2 | 4.447 | 4.153 | 4.483 | 4.465 |
| FLASH, stock kernel | 1 | 7.852 | 7.383 | 14.806 | 7.498 |
| Our ONVM compatibility manager | 2 | 2.943 | 2.974 | 2.951 | 2.408 |
| Pristine OpenNetVM | 2 | 7.430 | 7.055 | 5.491 | 5.368 |
| KNI physical recirculation | 4 | 0.147 | 0.318 | 0.360 | 0.434 |

Native uses the existing two-NF chain. FLASH remains the explicitly selected
one-NF stock-kernel baseline: its normal multi-NF chain requires its patched
kernel. This is not an equal-NF comparison between native and FLASH. KNI's
whole-path latency includes its external generator-side reflector.

## Included evidence

- `analysis/`: final wide/long tables, 18 figures each in SVG/PDF/PNG,
  verification records, original release/provenance manifests and raw-data hashes.
- `final/`: the original 84 selected `point.json` files at their acquisition
  relative paths. Their bytes and hashes are unchanged.
- `evidence/selected-run-audits.json`: compact original generator, NF-stage,
  physical, PAUSE, CPU-residency and PMU evidence, with original file hashes.
- `preparation/`: measured resource profiles and FLASH profile selection.
- `campaign-status.json`, `all-points.csv`: execution state and attempt summaries,
  including calibration/rejected attempts and separately retired native one-NF
  records in the state. Only selected three-run groups populate the final table.
- `acquisition-manifest.json`, `protocol-amendment-nf-count.json`: frozen input
  provenance and the user-selected change to two native NFs.
- `snapshot-manifest.json`: hashes of the files actually included in this Git
  snapshot. The original `analysis/evidence-sha256.json` instead describes the
  full server acquisition, including intentionally omitted files.

The approximately 17 GB of full packet bitmaps, raw latency samples, process
snapshots, logs, executable archives and build products are not committed.
They remain on the acquisition server at:

`/home/raj.modi/Afxdp_path_manager/bench/results/capacity-nopause-20261201/`

The source is in [../../capacity](../../capacity/README.md),
[../../paper](../../paper/README.md) and
[../../generator/capacitygen](../../generator/capacitygen/). No new packages,
kernel or NIC driver were installed by the benchmark agent.

## Recreate the tables and SVG figures

This is read-only analysis; it does not launch traffic or require root. Copy the
snapshot first to preserve its original release hashes:

```bash
cp -a bench/published/capacity-2026-12-01 /tmp/capacity-result-review
python3 bench/paper/capacity_report.py --campaign /tmp/capacity-result-review
```

The report checks selected point hashes and validation gates before exporting
the tables and 18 SVGs. `analysis/render_figures.py` is the preserved original
server-specific PDF/PNG export helper; PDF and PNG outputs are already included.
Do not run the privileged acquisition coordinator against this compact snapshot:
full qualification/build artifacts and original host paths are intentionally
not reconstructed here.

## Reporting limitations

The custom DPDK 20.05 generator uses 11 TX and 11 RX workers/queues and 56
Ethernet flows. These are not stock Pktgen runs. Global Ethernet PAUSE was
disabled during measurement and the original settings restored after each run.
Correct packet identity/path/hop counts, zero ownership errors, source-rate
qualification and successful cleanup gate every selected point.

Valid DUT loss is retained, reordering is reported separately, and latency
describes delivered packets only. Different frame sizes also use different
qualified offered rates, so the FLASH increase at 512 bytes cannot isolate a
packet-size effect from recovery under a lower offered packet rate.

The authoritative analysis flags source limits from calibration **and** rejected
long runs. In particular, XDP_TX at 1024 bytes is source-limited despite its
successful short calibration. This corrects an acquisition-summary flag without
changing any measured numerical values. The original acquisition files remain
unchanged on the server. Three-run IQR/min/max are observed variation, not
confidence bounds; these are not RFC 2544 or endurance-test results.
