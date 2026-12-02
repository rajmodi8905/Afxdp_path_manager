The compact campaign measures the seven non-IPC implementations at 64, 128,
512 and 1024 Ethernet bytes including FCS, with three independent 30-second
measurements and a five-second warmup per point. Direct AF_XDP/DPDK IPC is
excluded. Calibration and rejected attempts are preserved separately.

Current acquisition: `bench/results/capacity-nopause-20261201/`.
The live completion counter is `bench/FINAL_RESULTS_PROGRESS.md`.

The user selected a two-NF native chain during acquisition. The explicit
`protocol-amendment-nf-count.json` preserves original inputs, retires one-NF
native points from the selected matrix, and freezes the narrowly scoped runner,
hop-validation, IRQ placement and coordinator changes before new acquisition.
Native now runs two existing simple_forward NF threads (26,27), RX 24, TX 25,
manager 28 and IRQ 31. FLASH remains a clearly labeled one-NF stock-kernel
baseline; its normal chained path requires the absent FLASH patched kernel.
Compatibility and pristine OpenNetVM remain two-NF workloads. Unchanged
variants retain their existing measurements and original input provenance.

The DUT uses all eight physical CPUs on its NIC-local NUMA node (24–31).
The generator uses CPUs 1–23; CPU 0 handles collection/control. Kernel XDP_TX
uses eight receive queues. FLASH uses its existing multi-socket/thread
configuration, selected after supported four- versus seven-queue calibration;
eight queues failed UMEM registration before traffic on this build. The
native and compatibility managers, standalone DPDK l2fwd implementation,
upstream OpenNetVM RX stage and KNI ingress retain their intrinsic single-queue
limits. Their existing stages are pinned across the available DUT budget.
This compares the maximum supported configuration of the tested implementations
within the declared CPU budget; it does not establish every framework's
unrestricted hardware maximum. No forwarding datapath is changed for scaling.

The traffic source is the repository's custom sequenced DPDK 20.05 generator,
not stock Pktgen. Eleven TX workers and eleven RX workers use eleven queues;
56 Ethernet flows carry independent sequences, timestamps, run nonces and
warmup/measurement phase tags. Hardware Ethernet filters balance flows over
DUT queues and route returned flows to generator queues. This is explicit L2
flow steering, not a UDP/RSS workload. Source and collector are separate from
DUT cores. NIC channels, owned filters, IRQ affinity, irqbalance state, CPU
governors, hugepage allocations and owned processes are restored after each
point. No dependency downloads or installations occur during acquisition.

Global Ethernet PAUSE RX/TX is disabled on the four reserved benchmark ports
for each point and verified again after DPDK initialization. Physical PAUSE
counter deltas must be zero. Exact original autoneg/RX/TX settings are restored
and read back during cleanup. Earlier `capacity-max-20261201-v2` measurements
had PAUSE enabled; DUT backpressure throttled the offered rate, so their source
ceilings cannot be attributed solely to generator CPU capacity. Those results
remain separate from this no-PAUSE matrix. The collector also prefetches packet
data ahead of validation to improve receive headroom; identity, ordering and
latency timestamp definitions are unchanged.

Before final acquisition, every installed steering rule must read back with
the expected source/destination/queue. Low-rate endpoint qualification must
also show balanced hardware queue counters. The first capacity attempt used
rule locations 1000–1055; only 24 rules were visible and queue zero received
the fallback flows. That entire attempt is excluded. The corrected campaign
uses verified locations 100–155 and saves the full rule readback per point.

Per case, at most four five-second calibrations start at the 100-Gbit/s wire
rate, then back off only when the source cannot deliver its target or the
collector reports loss. A 20% backoff leaves headroom; the selected final rate
has another 2% margin unless calibrated at wire rate. Valid DUT packet loss is
retained, including zero returned packets. The three final runs use a common
offered rate. At most one replacement group is allowed for long-run generator
censoring, with all original attempts retained. Correctness or restoration
failures stop acquisition for investigation. Per-flow reordering is reported
as a separate forwarding outcome, not classified as malformed or duplicated
data. A reordering observation cannot establish ordered sustainable service.
The earlier v2 campaign's `protocol-amendment-ordering.json` records that
interpretation before its first final run and preserves its original inputs.
The current no-PAUSE protocol includes this distinction from the outset.

These are controlled multistream packet-rate capacity/stress measurements.
They are not an RFC 2544 certification, a soak/endurance test, a universal
maximum throughput claim, or a maximum zero-loss-rate search. Report actual
offered rate, forwarding rate, loss and the generator ceiling alongside every
result. A generator-limited upper range cannot locate DUT saturation. A lossy
final run remains useful throughput/loss evidence; delivered-packet latency
cannot describe missing packets. Five-second calibrations do not count as
final paper repetitions.

Latency measures generator timestamp-before-TX-burst to final RX-burst
observation on the same host clock. It includes NICs, cables, host queues and
sampling/observation overhead. Sampling uses a fixed per-sequence stride,
with raw flow/sequence/value records and exact receive identity bitmaps.
KNI measures the existing four-hop physical recirculation path and includes
an external DPDK reflector; it is not the excluded direct IPC architecture.
XDP_TX and DPDK l2fwd perform zero NF hops, native two, FLASH one,
compatibility/upstream OpenNetVM two, and KNI four. Paper figures must state these workloads.

`campaign-status.json` and `bench/FINAL_RESULTS_PROGRESS.md` track progress.
`all-points.csv` includes calibrations and censored attempts.
`three-run-summary.csv` includes only complete three-run groups and reports
median, minimum and maximum across independent runs. Individual per-run
quantiles are summarized without pooling samples. Raw points contain
`point.json`, `metadata.json`, `generator/flow-results.json`, per-flow bitmaps,
`generator/latency-samples.csv`, hardware accounting and `raw/` evidence.
`acquisition-manifest.json` hashes acquisition inputs and
`acquisition-inputs.tar.gz` retains them. Earlier single-queue campaign data
must not be mixed into this revised matrix.

CPU utilization uses the DUT budget's aggregate MPERF/TSC C0-residency ratio,
the Busy% definition used by [Linux turbostat](https://github.com/torvalds/linux/blob/master/tools/power/x86/turbostat/turbostat.c).
Raw MSR counts, observed constant-TSC frequency and interval checks are saved.
The qualification exposed incomplete /proc/stat tick coverage during sustained
NAPI load, so those snapshots and tick estimates are retained separately and
are not substituted for the residency metric. PMU cycles/cache counters use
the acknowledged measured interval. Residency counts busy polling as CPU use;
it measures core activity, not how much useful work each cycle accomplished.
