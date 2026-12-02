# Reproducible Combined-Architecture Evaluation

This directory contains the paper evaluation harness for the combined
OpenNetVM/DPDK and native AF_XDP manager. It measures observed behavior and
does not assume that any architecture wins.

The completed 2 December zero-copy-manager campaign uses implementation
`be49d2e`: fresh native-only and ONVM-only measurements, plus a matched
four-NF-hop O2A IPC versus KNI comparison. All **48 final runs** use
64/128/512/1024-byte frames, three 30-second repetitions and five-second warmups.
See [the committed result snapshot](published/zero-copy-2026-12-02/README.md),
[the full metrics CSV](published/zero-copy-2026-12-02/final-results.csv),
and [the completion tracker](ZERO_COPY_MANAGER_PROGRESS.md).
The paired IPC/KNI cases use the same nine-core DUT budget and source settings;
standalone cases retain their prior eight-core layouts. Actual offered rates,
loss, latency, ownership evidence and independent verification are preserved.

The earlier seven-variant capacity campaign uses **64/128/512/1024 bytes,
three repetitions, maximum supported configurations, and excludes direct IPC**.
See [capacity/README.md](capacity/README.md) and
[FINAL_RESULTS_PROGRESS.md](FINAL_RESULTS_PROGRESS.md). The original experiment
contract below is retained for older campaigns.

The completed **84-run result release** is committed under
[published/capacity-2026-12-01](published/capacity-2026-12-01/README.md).
It contains the final tables, figures, selected measurements and compact audit
evidence; the large raw acquisition stays on the benchmark server.

For manual installation and testbed setup, see the
[amma Pktgen setup guide](../docs/manual-pktgen-paper-testbed-setup.md).

## Frozen experiment contract

- Ethernet frame sizes (including FCS): 64, 128, 256, 512, 1024, and 1518 B.
- Warmup: 5 seconds; measured interval: 30 seconds; repetitions: 5.
- The primary NF is deterministic L2 forwarding/MAC rewriting.
- The B4 combined and KNI/NIC paths execute two ONVM/DPDK NFs followed by two
  native AF_XDP NFs.
- Sustainable throughput is the highest offered load with no correctness
  failure and at most 0.01% loss. Zero-loss throughput is retained separately.
- Wire rate includes FCS, 8 B preamble/SFD, and 12 B inter-frame gap.
- Latency is end-to-end closed-loop latency measured at the generator; it is
  not presented as synchronized one-way latency.
- Validation and release builds are distinct and must never be combined in a
  final plot.
- A point is reportable only when sequence, path, hop, process-health, queue,
  link, NUMA, generator, and manager correctness gates all pass.

The canonical settings are in `config/experiments.yaml`; host-specific values
are in `config/amma.env`. Every entry in `amma.env` is verified at runtime.

## Comparisons

| ID | Variants | Purpose |
|---|---|---|
| B1 | XDP redirect, plain DPDK l2fwd | Raw forwarding baselines |
| B2 | native-manager-only, FLASH-vanilla | Stock-kernel AF_XDP paths |
| B3 | manager ONVM compatibility, pristine OpenNetVM | Compatibility overhead |
| B4 | direct combined handoff, KNI + kernel + physical recirculation | Runtime-domain transition |

FLASH-vanilla does not claim FLASH patched-kernel zero-copy chaining. The KNI
physical-recirculation result includes KNI, kernel networking, and an extra NIC
traversal; it is not reported as KNI-only cost.

## Metadata-only preflight

Run as an ordinary user when only inventory is required:

```bash
bench/common/preflight.sh /tmp/amma-metadata.json
```

The command never starts traffic. Its default mode is read-only and fails if
the configured interfaces, PCI/NUMA placement, links, speed, XDP state,
hugepages, or stale-process gate is wrong. `--report-only` records failures
without returning failure. `--prepare` temporarily sets the configured queue
count, hugepages, hugetlbfs mount, and (when enabled) CPU governor. An
EXIT/INT/TERM trap restores every change.

Benchmark launchers use the helpers in `common/` to register process IDs, XDP
attachments, pktgen state, and runtime directories. Cleanup verifies process
start times before signalling them, detaches only harness-owned XDP programs,
and restores NIC channels, governors, hugepages, and mounts in reverse order.

Generated runs live under `bench/results/<timestamp>/` and are ignored by Git.
Raw inputs remain alongside normalized rows so every figure can be reproduced.

## Reproducible B4 experiment runner

`run.py` is the fail-closed entry point for the paper's combined-manager versus
KNI/NIC comparison. It verifies prebuilt artifacts and clean pinned submodules,
runs preflight, then executes each frame size and repetition in its own child
result directory. A failed audit, non-finite/excessive loss, or any packet
anomaly stops the experiment before the next point. The default command is:

```bash
sudo ./bench/run.py --benchmark combined-vs-kni \
  --sizes 64,128,256,512,1024,1518 --repetitions 5
```

The top-level result contains normalized `summary.csv`, run metadata, the exact
host configuration, SHA-256 hashes of every prebuilt artifact, preflight
evidence, and all child raw logs, counters, latency samples, validation output,
and audits. The runner uses the AF_PACKET correctness generator and explicitly
records `capacity_claim=false`; sustainable-throughput claims still require the
high-rate generator. CPUs 23-31 are reserved for the nine-core combined DUT,
while generator CPUs 16-22 cannot overlap the manager on core 23.

## Deterministic analysis and figures

The dependency-free tools in `analysis/` accept one or more saved result CSVs
or result directories. They reject correctness failures, packet anomalies,
non-finite measurements, loss above the frozen 0.01% ceiling, mismatched
valid/received counts, mixed build modes, duplicate repetitions, and any point
with fewer than five raw samples. `summarize.py` computes the median, quartiles,
and min/max spread for every metric. The specialized throughput, latency, and
efficiency tools emit subsets of that same aggregation.

Generate all paper figures only after supplying a complete result set:

```bash
bench/analysis/plot_all.py --input bench/results/paper-run \
  --output bench/results/paper-run/figures
```

`plot_all.py` reads benchmark values only from the normalized raw-result CSVs.
It writes Figures A-F as deterministic SVG, an analysis summary, and a manifest
containing source and figure SHA-256 hashes. Deleting the output directory and
rerunning the command with unchanged inputs produces byte-identical figures.
The renderer displays each point's median, interquartile range, and min/max
error whisker. It fails rather than fabricating a panel when any comparison or
frame-size point is absent.

## Traffic generators

`generator/build_pktgen.sh` builds the pinned DPDK and Pktgen submodules into
the separate `x86_64-generator-linuxapp-gcc` target with mlx5 enabled. It
fingerprints the manager target before and after the build and fails if that
target changes. Missing build dependencies are reported without attempting to
install them.

`generator/run_pktgen.sh` provides throughput, latency, and simultaneous
dual-port profiles and records `generator=dpdk-pktgen`. The bounded
`generator/run_kernel_pktgen.sh` fallback records `generator=kernel-pktgen`,
uses one generator-NUMA thread per link, verifies both DUT RX counters, and
removes only state it created. The fallback is suitable for smoke tests, not
high-rate or latency claims.

## Benchmark packet contract

Benchmark traffic uses reserved EtherType `0x88b5`. Its L2 payload begins with
the packed 20-byte header in `common/bench_packet.h`: magic `0x414d4d41`, uint32
sequence, uint16 hop count, uint16 path ID, and uint64 transmit timestamp. All
fields are in network byte order. Every measured NF must call
`bench_hdr_increment_hop()` exactly once; the primary heterogeneous chain is
valid only at four hops.

`common/path_validator.py` can validate live frames from an AF_PACKET
interface or replay JSONL header fixtures. It exits unsuccessfully on an empty
run, malformed metadata, wrong magic/path/hop, duplicates, reordering, or
missing sequence numbers. For example:

```bash
sudo bench/common/path_validator.py --interface enp193s0f0np0 \
  --expected-path 1 --expected-hops 4 --first-sequence 0 --output validation.json
```

## Common measurement subsystem

The common collectors deliberately measure the whole dedicated DUT CPU set.
`common/perf.sh` invokes system-wide `perf stat -a -C 23-31`;
`common/counters.sh` captures raw sysfs and ethtool counters with PCI and NUMA
identity; and `common/latency.sh` converts one-way sample files into consistent
percentiles. `common/result_writer.py` combines those raw inputs into the
column contract in `common/result_schema.json`, using successfully received
packets for per-packet normalization. A missing or unsupported perf event makes
normalization fail rather than silently emitting zero.

## B1 native XDP baseline

`baselines/xdp_redirect/` is the requested native-driver, same-interface
DEVMAP baseline. It always calls `bpf_redirect_map()` for benchmark frames and
never falls back to `XDP_TX`. On this mlx5 host the helper accepted all 10,000
requests but no frames returned, so this variant is recorded as unsupported.

`baselines/xdp_tx/` is the separately named fallback required by the plan.
Its 10-second correctness run returned all 1,000 sequenced 64-byte frames with
zero loss or validation error. The AF_PACKET probe is intentionally a
correctness/closed-loop-latency smoke generator and must not be used for a
high-rate throughput claim.

## B1 standalone DPDK baseline

`baselines/dpdk_l2fwd/` is independent of OpenNetVM. It uses the isolated
mlx5-enabled DPDK target, one RX queue, one TX queue, and one worker on DUT NUMA
node 3. Benchmark frames are validated in the worker, MAC addresses are swapped,
and the same NIC port transmits them back. The runner writes its normalized row
to `b1-dpdk.csv` and rejects TX drops or any sequence/path/hop anomaly.

## B2 native-manager-only baseline

`manager/native_only/build.sh` produces the release combined-manager binary
without installing dependencies. The explicit `--bench-native-only` runtime
contract initializes only Port 0 AF_XDP and the native `simple_forward` chain;
it rejects `-D`, ONVM-only options, and cross-chain IPC. The run emits a worker
audit proving zero Port 1 workers, zero Port 1 worker CPU time, no ONVM control
plane or NF processes, and no Port 1 counters.

Run the build wrapper as the repository user, then the transactional hardware
gate as root:

```bash
bench/manager/native_only/build.sh
sudo bench/manager/native_only/run.sh --output bench/results/b2-native-smoke
```

The gate requires every frame to return with path ID 3 and exactly one native
NF hop. It retains Port 0 AF_XDP kernel/drop/TX-pressure counters, native NF
RX/TX and ring pressure, process snapshots, strict validation, perf counters,
and the normalized `b2-native.csv` row. Any Port 1/ONVM evidence fails the run.

## B2 FLASH stock-kernel baseline

`baselines/flash_vanilla/` pins the official FLASH repository and builds its C
monitor, C L2 forwarder, and optional userspace-chain example in an ignored,
benchmark-only worktree. The setup uses the cJSON source already present in
this repository and never installs a package, library, kernel, or module.

The primary `FLASH-vanilla` comparison is one C L2-forward NF on the stock
kernel. It matches the native-manager run's DUT port, queue 0, CPU 24, 4096-byte
UMEM frames, 65,536 frames, 8192-entry rings, 256-packet batch, zero-copy bind,
and busy-wait mode. FLASH's ordinary-page, memfd-backed UMEM allocation differs
from the manager's hugetlbfs allocation and is recorded in `raw/fairness.json`.

Build as the repository user and run the transactional gate as root:

```bash
bench/baselines/flash_vanilla/setup.sh
sudo bench/baselines/flash_vanilla/run_1nf.sh \
  --output bench/results/b2-flash-smoke
```

The runner refuses the default-route interface and any DUT interface carrying
a global IP address. It bypasses FLASH's broad `setup_mlx5.sh`, uses an isolated
Unix socket directory, and restores the selected benchmark port's queue/XDP
state on every exit. Acceptance requires `/sys/kernel/flash` to be absent,
kernel routing to remain disabled, 1-hop sequence validation to pass, and all
FLASH/kernel drop counters to remain zero.

`run_afxdp_us.sh` reserves the separately labeled `AF_XDP-US` variant but
currently fails closed: the pinned upstream experimental userspace-chain process
crashed on this host before returning packets. It emits no benchmark result and
must never be described as FLASH zero-copy chaining, which requires FLASH's
patched kernel.

## B3 combined-manager ONVM-only baseline

`manager/onvm_only/build.sh` builds the same release combined-manager binary
and the unmodified ONVM secondary-process ABI without installing dependencies.
The explicit `--bench-onvm-only` contract creates only the Port 1 AF_XDP socket,
the `rte_mbuf` compatibility pool, and two supervised ONVM NFs. Port 0 has no
XDP attachment, AF_XDP socket, native chain, RX/TX worker, or cross-chain IPC.

Run the build wrapper as the repository user, then the transactional hardware
gate as root:

```bash
bench/manager/onvm_only/build.sh
sudo bench/manager/onvm_only/run.sh \
  --output bench/results/b3-manager-onvm-smoke
```

The gate sends reserved-EtherType frames on the Port 1 link and requires path
ID 7 with exactly two NF hops. The first ONVM NF is `simple_forward`, the second
is `bridge`; each increments only the reserved benchmark header. Acceptance
requires both NF RX/TX counter streams, both compatibility copies, and the
returning sequence to cover every offered frame with zero drops or copy
failures. Process snapshots must show exactly those two DPDK secondary NFs,
while the manager audit and live link state prove the native side stayed absent.

## B3 pristine OpenNetVM baseline

`baselines/open_netvm/setup.sh` checks out official OpenNetVM v20.10 at
`61ce33a4ca6d3d7662bb091bdd8bcfc9a61c792d` and its official DPDK v20.05
gitlink at `e2a234488854fdeee267a2aa582aa082fce01d6e`. It builds an isolated
mlx5-enabled target without installing anything and refuses either source tree
when `git status --porcelain` is non-empty. The two measurement NFs are external
to the upstream checkout, so the recorded upstream patch state remains clean.

OpenNetVM leaves `rss_key_len` zero while supplying its 40-byte symmetric RSS
key. DPDK's mlx5 PMD rejects that initialization. The build therefore links one
checksum-recorded compatibility wrapper around `rte_eth_dev_configure()`; it
sets only that zero length to 40 during NIC initialization and immediately
calls the unmodified DPDK function. It does not intercept or alter packet
processing, and its exact scope and SHA-256 are emitted in `build-manifest.json`.

Build as the repository user and run the transactional hardware gate as root:

```bash
bench/baselines/open_netvm/setup.sh
sudo bench/baselines/open_netvm/run.sh \
  --output bench/results/b3-open-netvm-smoke
```

The primary uses only DUT Port 1 and CPUs 27-29; service 1 runs on CPU 30 and
forwards to service 2 on CPU 31, which swaps L2 addresses and returns through
the same DPDK port. Traffic starts only after both services appear in the
manager's own stats. Acceptance requires path ID 8, exactly two NF hops,
complete manager and NF counters, no loss/reorder/drop, clean source trees, no
XDP attachment, and an unchanged default route.

## Cross-runtime handoff instrumentation

`manager/crosschain/run.sh` validates the existing ONVM-to-native transition
without changing its routing design. Controlled path-ID 9 traffic enters DUT
Port 1, traverses two supervised ONVM NFs, crosses once into the native runtime,
traverses two native `simple_forward` NF instances, and exits DUT Port 0. The
cross-port probe transmits on the Port 1 generator and receives on the Port 0
generator; its source MAC is
set to the Port 0 generator address so the final L2 reflection is delivered to
the intended peer.

The handoff is explicitly classified as a single payload copy with descriptor
conversion, not zero-copy. AF_XDP-to-DPDK copies UMEM bytes into an mbuf;
DPDK-to-AF_XDP copies mbuf bytes into a Slice-A frame. A completed handoff is
counted only after target-runtime injection succeeds. Copy counters record each
payload copy that actually occurred, while failure, ring-full, and no-buffer
counters are packet-level and non-overlapping at the aggregate level. Aggregate
counters include every crossed frame; the parallel `benchmark_*` counters
identify the reserved benchmark EtherType/magic subset, so ambient link frames
remain visible without weakening exact controlled-run acceptance.

Build as the repository user and run the transactional 1,000-packet gate as
root:

```bash
bench/manager/crosschain/build.sh
sudo bench/manager/crosschain/run.sh \
  --output bench/results/stage11-crosschain-accepted
```

Acceptance reconciles benchmark-only counts for both ONVM and both native NFs,
the completed handoff count, and the final receiver at exactly 1,000 packets
with exactly four hops. It also requires one copy per crossing, zero zero-copy
claims, zero handoff/drop/ring failures, both expected XDP attachments during
the run, an unchanged default route, and complete cleanup afterward.

## B4 full combined architecture

`manager/combined/run.sh` is the primary four-NF system measurement. It uses
path ID 4 for two supervised ONVM NFs, the direct internal single-copy handoff,
and two native AF_XDP NFs. Before measurement it sends bounded non-benchmark
frames for the configured warmup interval; these exercise the whole chain but
do not contaminate exact benchmark-frame counters.

The measured interval emits `b4-combined.csv` plus raw perf, NIC, manager,
latency, process, and correctness records. The fail-closed combined audit
requires valid sequence/path metadata and exactly four hops for every received
packet; exact offered/received counts; zero manager, NF, ring, and kernel
drops; finite throughput, cycles, cache-miss, and context-switch metrics; and
native/cross-chain ring occupancy and high-water records. Latency is labeled
`end-to-end closed-loop latency` because both timestamps are on the generator.

Build without installing dependencies, then run the transactional gate:

```bash
bench/manager/combined/build.sh
sudo bench/manager/combined/run.sh \
  --output bench/results/stage12-b4-combined-accepted
```

The raw AF_PACKET generator is a low-rate correctness and measurement point,
not a capacity claim. Stage 15 replaces the fixed offered rate with the
sustainable-throughput search.

## DPDK 20.05 KNI compatibility

`baselines/kni_bridge/` extracts pristine DPDK v20.05 KNI source, applies a
checksummed Linux 5.9-6.8 kernel-API-only patch, and builds an isolated module
plus userspace smoke app without installing anything. The transactional gate
loads only its owned module and creates only `amma_kni0`. It proves a
controlled frame crossed from DPDK userspace through `rte_kni` by requiring
the Linux netdev RX packet and byte counters to advance, then releases the
netdev and unloads the module. Complete source, patch, vermagic, checksum, and
cleanup details are in `baselines/kni_bridge/README.md`.

## B4 KNI physical recirculation

`baselines/kni_nic/` implements the aggregate alternative path requested for
B4: two DPDK-side logical NFs, `rte_kni`, the Linux kernel, physical DUT Port 0
TX, one generator XDP recirculation transition, and two native AF_XDP NFs
before final generator collection. The generator sends path ID 10; its XDP
reflector changes it to path ID 11 only at hop 2 and passes it to the final
collector only at hop 4. This state machine prevents silent extra
recirculations.

The runner owns an ephemeral `amma_kni0` netdev and a software-only `tc`
ingress redirect for EtherType `0x88b5`. It never changes the management
route. The fail-closed audit reconciles exact benchmark counts at both DPDK
NFs, KNI enqueue and kernel RX, the kernel redirect, both generator reflector
states, both native NFs, and final sequence validation. It also requires zero
controlled drops and exactly one physical recirculation transition per
offered packet.

Build without installing dependencies, then run the transactional gate:

```bash
bench/baselines/kni_nic/build.sh
sudo bench/baselines/kni_nic/run.sh \
  --output bench/results/stage14-kni-nic-accepted
```

The accepted 10-second correctness point returned 1,000/1,000 frames at path
ID 11 with four hops. KNI RX and the kernel redirect each counted exactly
1,000 packets with zero drops, while the generator reflector counted exactly
1,000 transitions and 1,000 final packets. This result is explicitly the
aggregate cost of KNI handoff, Linux kernel processing, and an extra physical
NIC traversal; it is not an isolated KNI-cost claim. Stage 15 supplies the
capacity measurement.

## Sustainable-throughput search

`throughput/search.py` drives an architecture-specific point runner through
the canonical 10/25/50/75/90/100 percent offered-load sweep for every frame
size. It then automatically refines the interval between the highest passing
coarse point and the next failure in 1% increments. Every load is accepted
only when all repetitions meet the 0.01% loss threshold, the generator reaches
the requested rate within tolerance, and the architecture correctness gate
passes. Interrupted searches can reuse validated `point.json` artifacts with
`--resume`.

The output retains every measurement in `throughput-points.csv` and reports
maximum observed, highest sustainable, and highest zero-loss throughput
separately in both Mpps and Ethernet wire Gbps. Wire conversion includes FCS,
preamble/SFD, and inter-frame gap; a 64-byte frame therefore consumes 84 bytes
of wire time.

The search implementation has deterministic knee and resume coverage, but no
hardware capacity result is claimed yet: the pinned DPDK-Pktgen executable is
still unavailable because the server lacks the Lua development headers noted
at Stage 2, and dependency installation is forbidden. Architecture point
runners and the full hardware matrix remain fail-closed until a compliant
high-rate generator is available.

## Latency under load

`latency/run.py` consumes a sustainable-throughput summary and schedules
timestamped benchmark probes at low rate and at 50%, 90%, and 99% of each
frame size's sustainable knee. Architecture point runners must retain raw
microsecond samples, actual offered-load evidence, and strict sequence/path/hop
validation. The driver rejects empty samples, generator-rate error, any header
or sequence anomaly, and any mismatch between valid packets and samples.

The driver recomputes p50, p95, p99, and p99.9 from raw samples for every load
and repetition, then writes both point-level CSV and aggregate JSON. These are
end-to-end closed-loop distributions timestamped at the generator/collector;
they are not Linux ping or synchronized one-way latency. Deterministic coverage
passes for all four required loads, while hardware distributions remain
blocked by the same unavailable high-rate generator recorded at Stages 2 and
15. No synthetic distribution is reported as a hardware result.

## System-efficiency attribution

`efficiency/collect.py` measures pinned userspace thread runtime alongside
per-CPU busy, system, IRQ, and softirq ticks and NET_RX/NET_TX activity.
`efficiency/summarize.py` joins that evidence with DUT-wide perf counters and
successfully forwarded packets to report cycles and cache misses per packet,
cache-miss rate, context switches per second and per million packets, active
core equivalents, aggregate CPU utilization, and userspace/kernel components.

The KNI B4 runner records manager/control, native RX/TX, both AF_XDP NFs, its
DPDK/KNI loop, and KNI/kernel-networking work. Every component is pinned inside
the measured DUT CPU set; absent runtime or softirq evidence fails the run. The
accepted 10-second point retained exact 1,000-packet correctness while exposing
all seven components at
`bench/results/stage17-efficiency-accepted-cpufixed-20261005/`.
The kernel component is total kernel-domain time on the DUT CPU set plus
explicit networking softirq evidence, not an isolated KNI-only CPU claim.

## Fairness

Comparisons use the same hardware, cables, packet sizes, loads, logical NF
operations/order, durations, repetitions, CPU policy, SMT state, NUMA policy,
queue count, loss threshold, and statistic definitions wherever possible.
Every unavoidable difference is captured in `metadata.json`.
