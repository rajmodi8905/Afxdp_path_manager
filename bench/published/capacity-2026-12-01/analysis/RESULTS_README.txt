FINAL BENCHMARK RESULTS — 2026-12-01

Acquisition complete: 7/7 variants, 28/28 size cases, 84/84 selected final runs.
Four frame sizes: 64, 128, 512, 1024 bytes including Ethernet FCS.
Each final result uses three independent 30-second runs, each preceded by a
five-second warmup. Qualification/calibration/rejected attempts do not count.
Direct AF_XDP/DPDK IPC is excluded. No dependencies were installed.

AUTHORITATIVE RELEASE FILES (paths relative to this directory)
analysis/final-results.csv — 28 rows; NF count, queues, offered rate, forwarding,
loss, delivered-packet latency, CPU/PMU metrics, run-level median/IQR/min/max,
ordering and source-limit flags.
analysis/audited-three-run-summary.csv — same metrics in long form, 392 rows.
analysis/report-status.json — selected point hashes, report source hash,
protocol provenance, completed cases and generated figures.
analysis/final-verification.json — input, selected-run and final host checks.
analysis/evidence-sha256.json — SHA-256/size of all regular acquisition files.
analysis/figure-artifacts.json — hashes of SVG sources and PDF/PNG exports.
analysis/*.svg, *.pdf, *.png — 18 figures in each format.

ACQUISITION EVIDENCE
final/<variant>/frame-<size>/rate-<pps>/run-<01..03>/
Native two-NF results instead use:
final/combined_manager_native_only/nf-2/frame-<size>/rate-<pps>/run-<01..03>/
Every selected run contains point.json, metadata.json, generator/flow-results.json,
per-flow receive bitmaps, generator/latency-samples.csv and raw/ hardware,
CPU, ownership, PAUSE and cleanup evidence. Exact selected directories and their
point hashes are listed in campaign-status.json and analysis/report-status.json.
calibration/ and qualification/ retain shorter measurements separately.
all-points.csv includes recorded calibration and final attempts, including rejected
attempts. campaign.log records execution. acquisition-manifest.json and
acquisition-inputs.tar.gz preserve original frozen inputs.

WORKLOADS AND RESOURCES
XDP_TX: no NF, eight DUT queues, driver XDP same-port return with MAC swap.
Standalone DPDK l2fwd: no NF, existing single-queue/worker implementation.
Our native manager: TWO existing simple_forward NFs, one AF_XDP queue; RX24,
TX/routing25, NF26/27, manager28, IRQ31.
FLASH: ONE L2 forwarding NF, seven queues/workers, stock kernel. This is not
FLASH patched-kernel chaining. Native-vs-FLASH now has different NF counts.
Our ONVM compatibility manager: TWO NFs, one AF_XDP queue on Port 1.
Pristine OpenNetVM: TWO NFs, existing single RX-thread implementation.
KNI physical recirculation: FOUR logical NF hops, both DUT ports, external DPDK
reflector included in path/latency. This is not the excluded direct IPC feature.
All use the declared DUT CPU budget 24–31; generator uses 1–23, controller 0.
Each implementation keeps its existing datapath and supported scaling limits.
The custom sequenced DPDK 20.05 generator uses 11 TX + 11 RX workers/queues and
56 explicitly steered Ethernet flows. It is not stock Pktgen or UDP/RSS traffic.
Global Ethernet PAUSE RX/TX is disabled for measurement, with readback and zero
physical PAUSE deltas required. Original settings are restored after each run.

PROTOCOL CHANGE AND EXCLUDED HISTORY
protocol-amendment-nf-count.json records the user's choice of two native NFs
and a clearly labeled one-NF FLASH baseline. Both endpoint sizes passed new
qualification before final two-NF acquisition. Earlier one-NF native measurements
are preserved, but excluded from the selected 84-run matrix. Unchanged variants
retain their original measurements and input provenance. The pre-change state
and CSVs remain saved with before-nf-count-change in their names.
Earlier single-queue/steering/PAUSE-affected campaign directories are not mixed in.

SOURCE-LIMIT RECONCILIATION
Use analysis/final-results.csv for publication tables. It considers generator
limitations in BOTH calibration and rejected long runs. The acquisition-root
three-run-summary.csv is retained unchanged: its xdp_tx/1024 source-limit flag
only reflected calibration and omitted the rejected long-run source failure.
The corrected analysis flag is True; no measured numeric values were changed.
The regression test and report-status.json document this derived-table rule.

PAPER INTERPRETATION
These are controlled multistream packet-rate stress measurements at qualified
source loads, with observed DUT loss retained. They are not an RFC2544 result,
a soak/endurance test, a maximum zero-loss search, or universal framework maxima.
Actual offered rates differ across implementations/sizes and must accompany
forwarding and loss; source-limited ranges cannot establish DUT saturation.
Heavy overload can reduce useful forwarding, so more forwarded Mpps at a lower
offered rate does not by itself prove greater intrinsic capacity. Frame size
also changes across size cases; this is not an isolated offered-load experiment.
Latency is for delivered packets only, timestamp-before-generator-TX-burst to
final RX-burst observation on the same host clock. It includes NICs, cables,
queues and observation overhead; KNI also includes its external reflector.
Run-level latency quantiles are summarized across three runs, not pooled.
CPU use is aggregate MPERF/TSC C0 residency over the eight-core DUT budget;
busy polling counts as CPU activity. Raw proc/stat estimates are retained
separately because tick coverage was incomplete under sustained NAPI load.
Packet reordering is reported separately. Malformed, duplicate, wrong-path/hop
and ownership failures invalidate results. The <=0.01% sustainable-loss flag
is distinct from the exact zero-loss flag and also requires preserved ordering.
Three-run IQR/min/max show observed variation; they are not confidence bounds.
