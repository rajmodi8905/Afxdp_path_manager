# Non-IPC final paper campaign

This single-queue protocol was superseded by the user's four-size,
three-repetition capacity request. The active protocol and result definitions
are in [../capacity/README.md](../capacity/README.md); current data belongs under
`bench/results/capacity-nopause-20261201/`. The completed compact result release
is in [../published/capacity-2026-12-01](../published/capacity-2026-12-01/README.md).
The description below is retained as
history for `paper-final-20261201`, whose measurements must not be mixed into
the new capacity matrix.

The campaign measures XDP_TX, instrumented standalone DPDK L2fwd, native-only
manager, stock-kernel FLASH, ONVM compatibility, pristine OpenNetVM and the
KNI/kernel/physical-recirculation/native-AF_XDP path. Direct cross-runtime IPC
is excluded. XDP_TX is explicitly a substitute for unsupported same-port XDP
redirect. ONVM compatibility at 1518 bytes is accounted for as unsupported,
with hardware evidence of the existing 1024-byte copy limit.

The active campaign writes under:

`/home/raj.modi/Afxdp_path_manager/bench/results/paper-final-20261201/final-run/`

The live human-readable counter is `bench/FINAL_RESULTS_PROGRESS.md`.
`campaign-status.json` records each attempt, its classification and hash.
`campaign.log` records starts and finishes. The acquisition manifest freezes
source, executables and configuration; an archive and workspace diff retain
the measured implementation. Changing a frozen input stops acquisition.

On 2026-12-01 the user explicitly authorized continuing when packet loss is
observed. `protocol-amendment-loss-observations.json` records that instruction,
the revised scheduling/loss policy and new orchestration/report hashes.
The original manifest, archived source, all eleven existing observations and
their packet counts remain intact. DUT, generator, collector and configuration
hashes must still match the original manifest. The amended orchestration source
and diff are saved alongside it.

## Protocol

- Sizes including FCS: 64, 128, 256, 512, 1024 and 1518 bytes.
- Continuous warmup at least 5 seconds, followed by 30 measured seconds.
- Five separate repetitions for each final rate/configuration.
- The amended schedule first confirms 64-byte B1 XDP_TX and DPDK rates, then
  collects 1000 pps latency/efficiency for the five main architectures:
  29 supported size/architecture cases, 145 individual runs. Five repetitions
  per low-load configuration complete together, with a fixed seeded order.
- Exploratory 5-second surveys use 10/25/50/75/90/100% of wire rate, with
  geometric descent when needed and bisection to 1% relative resolution.
  Surveys do not count as final results.
- Independent 30-second confirmations use a declared 2% margin below the
  surveyed rate (except demonstrated line rate). If any of five runs fails,
  reduce the rate 5% and confirm a new complete group, at most ten candidates.
  All unsuccessful candidates remain saved.
- Under the amended policy, zero-loss confirmation tests at most three lower
  rate candidates. If no complete five-run group has zero loss, its rate is
  recorded as **not demonstrated**, and the other measurements continue.
- Sustainable means loss at most 0.01%, correct packet validation, a generator
  within 1% of requested rate, no collector drops and verified cleanup.
  Zero-loss confirmation is retained separately. The demonstrated rate is
  not asserted to be an exact theoretical maximum.
- Latency/efficiency runs at 50%, 90% and 99% of confirmed sustainable rate.
  Loss remains explicit; latency from a lossy run describes delivered packets.
  Paired B2/B3 comparisons also use the same absolute offered rate, 90% of the
  smaller confirmed sustainable rate.
- Valid loss, including loss above 0.01%, is an observation rather than a
  campaign-wide stop. Such a run cannot establish a sustainable or zero-loss
  rate. Five-run latency summaries retain the loss flag. If no packets return,
  latency and per-delivered-packet efficiency are undefined. A missing confirmed
  sustainable rate also makes its relative-load experiments undefined; the
  fixed-rate characterization and reason remain recorded.
- Generator shortfall or collector overflow censors the upper range; it never
  proves DUT saturation. Unexpected packet correctness or cleanup errors stop
  the campaign for review. No failed result is silently overwritten.

## Generator and metric definitions

The final acquisition uses the repository-local `sequenced-dpdk-pointgen`,
built against the existing pinned DPDK 20.05 mlx5 target. It is not a stock
DPDK-Pktgen Lua run. The pinned Pktgen build is retained separately, but its
profiles lack the required packet ABI and raw latency distributions.

One sequenced stream uses separate generator TX/RX workers and one queue.
The generator RX descriptor request is 32768, independently of the DUT queue
policy. Every received packet is checked for sequence, run identity, frame
size, MACs, path and hop count. Full receive identity bitmaps and deterministic
sequence-based raw latency samples are retained. Measured NIC physical TX
counters prove traffic delivery to the wire; collector errors are disqualifying.

Latency is the interval from the generator timestamp just before a TX burst
to final observation in a generator RX burst, using one shared generator timer.
It includes generator queues and the physical return path; it is neither a
DUT-only processing time nor synchronized one-way latency. KNI uses DPDK
generator-side reflection outside the DUT, explicitly distinct from older
XDP-reflector measurements. Do not combine their distributions silently.

The offered-load sweep and saturation attempts can be described as controlled
packet-rate load/stress experiments. A low-rate correctness or latency run
alone is not a stress test. Cite the actual generator and protocol, rather
than calling these final runs stock pktgen stress tests.

CPU counters include the fixed DUT CPU budget, its IRQ/NAPI work and KNI kernel
worker (CPU 29). Generator workers occupy a separate CPU budget. PMU counting
is acknowledged and enabled only around the measured interval. Temporary
governor, hugepage, channel, XDP and KNI state is restored after each point.

## Artifacts and analysis

Each committed point has `point.json`, `metadata.json`, raw NIC/perf/CPU and
affinity evidence under `raw/`, plus generator packet identities, latency
samples and counters under `generator/`. Failed attempts retain their logs
and any incomplete evidence, without a successful point commit.

`report.py` exports:

- `analysis/audited-final-points.csv`: individual audited 30-second runs.
- `analysis/five-run-summary.csv`: only complete five-repetition groups;
  throughput rows use the selected confirmed rate.
- `analysis/report-status.json`: partial/complete status and exceptions.
- SVG comparison figures when all required groups for a panel are present.

`plot_loads.py` additionally exports standalone latency and efficiency SVGs for
each main architecture at low load and at 50/90/99% of its confirmed sustainable
rate, under `analysis/loads/`. A panel is withheld until every supported size
has five measured repetitions with defined metrics. Latency panels show packet
loss alongside p50/p95/p99/p99.9. The plotting status records source hashes.

Statistics are median, IQR and min/max across five per-run metrics. A reported
median p99 is the median of five run-level p99 values, not a pooled percentile.
Keep generator-censoring and unsupported-size annotations in paper tables.
No direct IPC comparison figure is generated.

The completed-variant counter advances only when all supported sizes have their
core measurement matrix accounted for, including the five low-load repetitions
where required. Paired common-load comparisons and overall campaign completion
are reported separately. Generator-invalid measurements do not count as valid
final repetitions.

To inspect progress without disturbing acquisition:

```bash
cat bench/FINAL_RESULTS_PROGRESS.md
tail -20 bench/results/paper-final-20261201/final-run/campaign.log
cat bench/results/paper-final-20261201/analysis/report-status.json
```

Do not start another hardware runner against these interfaces while the
campaign holds `bench/results/.paper-hardware.lock`. Resuming is appropriate
only after the recorded error is reviewed; failed attempt directories are
preserved and are never reused automatically.
