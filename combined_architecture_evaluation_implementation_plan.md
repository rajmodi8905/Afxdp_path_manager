# End-to-End Evaluation Implementation Plan

## Purpose

This document defines the implementation plan for benchmarking the combined heterogeneous NF manager against multiple baselines. It assumes that the **inter-chain communication mechanism between the OpenNetVM/DPDK side and the native AF_XDP side will already be implemented** before the full combined-architecture experiments are executed.

The evaluation framework must be reproducible, stage-wise, and suitable for paper-quality measurements. Each stage should be implemented and committed independently after its acceptance criteria pass.

The evaluation must measure:

- Throughput
- End-to-end latency / RTT-style closed-loop latency
- CPU cycles
- Cache misses
- Context switches

The latter three are required for comparisons 2, 3, and 4.

---

# 1. Evaluation Overview

The paper-level comparisons are:

| ID | Comparison | Main Purpose |
|---|---|---|
| B1-XDP | XDP redirect baseline | Establish raw XDP forwarding capacity |
| B1-DPDK | Plain DPDK L2 forward baseline | Establish raw DPDK forwarding capacity |
| B2 | Native AF_XDP side of our manager vs stock-kernel FLASH/AF_XDP setup | Compare AF_XDP execution path |
| B3 | ONVM side of our combined manager vs original OpenNetVM | Quantify compatibility-layer overhead |
| B4 | Full combined manager vs KNI → kernel/NIC → AF_XDP transition | Main heterogeneous-runtime comparison |

The implementation must not hard-code an expectation that the proposed manager will win. The harness should measure and report actual results.

---

# 2. Physical Testbed

The current topology is:

```text
Generator / DPU2                           DUT / DPU1

enp193s0f0np0  =====================  enp129s0f0np0
NUMA 2                                     NUMA 3
                                            AF_XDP side

enp193s0f1np1  =====================  enp129s0f1np1
NUMA 2                                     NUMA 3
                                            DPDK / ONVM side
```

Expected PCI mappings:

```text
DPU1 / DUT
  enp129s0f0np0 -> 0000:81:00.0
  enp129s0f1np1 -> 0000:81:00.1

DPU2 / generator
  enp193s0f0np0 -> 0000:c1:00.0
  enp193s0f1np1 -> 0000:c1:00.1
```

These values must still be re-discovered and verified at runtime rather than blindly trusted.

---

# 3. Common Experimental Contract

Before implementing individual baselines, freeze common experiment semantics.

Recommended defaults:

```text
Packet/frame sizes:
64, 128, 256, 512, 1024, 1518 bytes

Warmup:
5 seconds

Measurement interval:
30 seconds

Repetitions:
5

Primary NF workload:
Simple L2 forwarding / deterministic MAC rewrite

Combined B4 chain:
2 ONVM/DPDK NFs + 2 native AF_XDP NFs
```

Create:

```text
bench/
├── README.md
├── config/
│   ├── amma.env
│   └── experiments.yaml
├── common/
├── generator/
├── baselines/
├── analysis/
└── results/
```

Suggested `bench/config/amma.env`:

```bash
DUT_AF_XDP=enp129s0f0np0
DUT_DPDK=enp129s0f1np1

GEN_AF_XDP=enp193s0f0np0
GEN_DPDK=enp193s0f1np1

DUT_NUMA=3
GEN_NUMA=2

DUT_AF_XDP_PCI=0000:81:00.0
DUT_DPDK_PCI=0000:81:00.1

GEN_AF_XDP_PCI=0000:c1:00.0
GEN_DPDK_PCI=0000:c1:00.1
```

Every experiment must produce `metadata.json` containing at least:

```text
git SHA
repository dirty/clean state
kernel version
DPDK version/SHA
FLASH SHA where relevant
CPU model
NUMA topology
NIC model
NIC firmware
NIC driver
link speed
FEC
queue count
core allocation
IRQ affinity
hugepage allocation
packet/frame size
chain length
polling mode
generator type
duration
repetition number
```

### Commit

```text
bench: define reproducible evaluation contract
```

### Acceptance

Running:

```bash
bench/common/preflight.sh
```

must generate a complete metadata snapshot without starting traffic.

---

# 4. Stage 1 — Common Topology and Correctness Gate

Refactor the useful safety checks already present in:

```text
scripts/run_combined_traffic_gate.sh
scripts/run_combined_capacity_test.sh
```

into reusable components.

Create:

```text
bench/common/preflight.sh
bench/common/hugepages.sh
bench/common/nic.sh
bench/common/xdp.sh
bench/common/cpu.sh
bench/common/cleanup.sh
```

The common preflight must verify:

```text
all four interfaces exist
PCI BDF mapping is correct
NUMA locality is known
links are operational
link speed is 100 Gbps where expected
FEC mode is recorded
no unexpected XDP programs are attached
no stale ONVM manager is running
no stale DPDK application is running
no stale benchmark process is running
hugepages are sufficient
CPU governor is recorded/fixed
hyperthreading status is recorded
NIC queue counts are recorded
IRQ affinity is recorded
baseline NIC counters are saved
```

Do not rely exclusively on:

```text
/sys/class/net/<iface>/device/numa_node
```

because mlx5 topology can make direct sysfs assumptions unreliable. Fall back to PCI BDF and NUMA information.

Everything modified during a run must be restored with `trap`.

### Commit

```text
bench: add common topology and correctness preflight
```

### Acceptance

Killing a benchmark with Ctrl-C halfway through must restore:

```text
hugepage state
XDP attachment state
NIC queue/channel configuration
temporary hugetlbfs mounts
temporary runtime directories
temporary pktgen state
```

---

# 5. Stage 2 — High-Speed DPU2 Traffic Generator

The final throughput experiments should not rely on Scapy or ordinary `ping`.

The repository already pins an older Pktgen-DPDK version. Build an **isolated generator-side DPDK stack** with mlx5 enabled.

Do not alter the proven manager-side DPDK build merely to support the generator.

Recommended split:

```text
Manager DPDK target:
  CONFIG_RTE_LIBRTE_MLX5_PMD=n

Generator DPDK target:
  CONFIG_RTE_LIBRTE_MLX5_PMD=y
```

Create:

```text
bench/generator/build_pktgen.sh
bench/generator/run_pktgen.sh
bench/generator/pktgen/throughput.lua
bench/generator/pktgen/latency.lua
bench/generator/pktgen/dual_port.lua
```

Keep the current Linux kernel pktgen harness as a fallback and smoke-test generator.

Every result must record the generator implementation:

```text
generator=dpdk-pktgen
```

or:

```text
generator=kernel-pktgen
```

Do not mix different generator types in a single final plot without explicitly distinguishing them.

### Commit

```text
bench: add isolated mlx5 pktgen build
```

### Acceptance

DPU2 must be able to independently generate traffic on:

```text
enp193s0f0np0
enp193s0f1np1
```

and the corresponding physical RX counters on DPU1 must increase.

---

# 6. Stage 3 — Benchmark Packet Format and Path Validation

Add a small benchmark metadata header.

Example:

```c
struct bench_hdr {
    uint32_t magic;
    uint32_t seq;
    uint16_t hop_count;
    uint16_t path_id;
    uint64_t tx_timestamp;
};
```

Each benchmark NF increments:

```text
hop_count++
```

For the main heterogeneous four-NF chain:

```text
expected final hop_count = 4
```

The receiver must track:

```text
valid packets
wrong magic
wrong path ID
wrong hop count
duplicates
out-of-order packets
missing sequence numbers
```

Use either a reserved benchmark EtherType or a dedicated UDP port.

The goal is to ensure that high throughput cannot be reported if packets accidentally bypass one or more NFs.

### Commit

```text
bench: add sequence and hop validation packet format
```

### Acceptance

If one NF is intentionally removed from the four-NF path, the correctness check must fail.

---

# 7. Stage 4 — Common Measurement Subsystem

Create a unified result schema.

Minimum fields:

```text
benchmark
variant
frame_size
run

offered_pps
offered_gbps

rx_pps
rx_gbps
loss_pct

latency_samples
latency_p50_us
latency_p95_us
latency_p99_us
latency_p999_us

cpu_cycles
instructions
cache_references
cache_misses
context_switches
cpu_migrations
task_clock_ms

cycles_per_packet
cache_misses_per_packet
context_switches_per_second
context_switches_per_million_packets
```

Create:

```text
bench/common/perf.sh
bench/common/counters.sh
bench/common/latency.sh
bench/common/result_writer.py
```

For CPU metrics, do not only attach `perf stat` to the manager PID because:

- ONVM NFs may run as child processes.
- AF_XDP performs part of the work through NAPI/ksoftirqd.
- KNI may introduce kernel threads.
- A baseline may distribute work across several processes.

Prefer measuring the dedicated DUT CPU set:

```bash
perf stat -a -C <DUT benchmark cores> \
    -e cycles,instructions,cache-references,cache-misses,\
context-switches,cpu-migrations,task-clock
```

The exact CPU set must be recorded in metadata.

Normalize performance counters using successfully forwarded packets:

```text
cycles_per_packet
cache_misses_per_packet
context_switches_per_million_packets
```

### Commit

```text
bench: add throughput latency and perf collectors
```

### Acceptance

A trivial 10-second benchmark must produce:

```text
metadata.json
raw perf output
raw NIC counters
normalized CSV row
```

---

# 8. Stage 5 — Baseline B1-XDP: XDP Redirect

Create:

```text
bench/baselines/xdp_redirect/
├── xdp_redirect_kern.c
├── loader.c
├── Makefile
└── run.sh
```

Desired packet path:

```text
DPU2
  ↓
DPU1 physical port
  ↓
native XDP
  ↓
MAC rewrite
  ↓
bpf_redirect_map()
  ↓
DPU1 TX
  ↓
DPU2
```

Keep this as a **single-DUT-port baseline**.

Do not silently replace `bpf_redirect_map()` with `XDP_TX`.

If same-interface redirect is unsupported or unreliable on this mlx5 setup, fail the test and implement a separately named variant:

```text
xdp_tx
```

Measure:

```text
RX packets
redirect success
redirect failures
TX packets
throughput
closed-loop latency
loss
```

The expected "around 40 Gbps" result should only be a sanity reference, never an acceptance condition.

### Commit

```text
bench: implement single-port XDP redirect baseline
```

### Acceptance

Returned packets must pass sequence validation and:

```text
RX ≈ TX
```

within the configured loss threshold.

---

# 9. Stage 6 — Baseline B1-DPDK: Plain DPDK L2 Forwarding

This baseline must not use OpenNetVM.

Create:

```text
bench/baselines/dpdk_l2fwd/
├── main.c
├── Makefile
└── run.sh
```

Packet path:

```text
NIC
 ↓
rte_eth_rx_burst()
 ↓
MAC swap/rewrite
 ↓
rte_eth_tx_burst()
 ↓
same NIC
```

Start with:

```text
1 RX queue
1 TX queue
1 NUMA-local worker
```

because the current AF_XDP setup is primarily queue 0 based.

Use an mlx5-enabled DPDK build suitable for the ConnectX-6 Dx NIC.

Store B1 results separately:

```text
b1-xdp.csv
b1-dpdk.csv
```

### Commit

```text
bench: implement single-port DPDK l2fwd baseline
```

### Acceptance

Sustained forwarding must work with:

```text
valid benchmark sequences
no unexpected drops
stable NIC counters
```

---

# 10. Stage 7 — Native Manager AF_XDP-Only Benchmark Mode

The ONVM side must truly stay inactive.

Add an explicit mode, for example:

```text
--bench-native-only
```

or an equivalent configuration option.

This mode should initialize:

```text
Port0 AF_XDP
native NF chain
native RX/TX manager workers
```

but avoid unnecessary ONVM-side work:

```text
no ONVM NF processes
no Port1 compatibility RX worker
no Port1 compatibility TX worker
```

The goal is to compare the native manager path without idle-side interference.

Use equivalent L2-forward benchmark NFs.

Retain native-side counters such as:

```text
native NF RX/TX
ring full events
ring high-water marks
holder exhaustion
AF_XDP kernel drops
TX-ring pressure
```

### Commit

```text
bench: add native-only manager benchmark mode
```

### Acceptance

Port1 workload counters and Port1 compatibility-worker CPU usage must remain absent or zero.

---

# 11. Stage 8 — FLASH Stock-Kernel Baseline

Use the FLASH repository:

```text
https://github.com/networkedsystemsIITB/flash
```

Pin the tested SHA in:

```text
bench/third_party/versions.lock
```

Do not install the FLASH-patched kernel for this baseline.

FLASH userspace applications can operate on a normal kernel, but FLASH's optimized zero-copy inter-NF chaining requires its kernel modifications. Therefore distinguish two ideas:

```text
FLASH-vanilla:
  FLASH userspace library/example on stock Linux

AF_XDP-US:
  stock AF_XDP upper-bound style userspace chaining
```

Do not label a stock-kernel multi-NF chain as "FLASH zero-copy chaining."

Create:

```text
bench/baselines/flash_vanilla/
├── setup.sh
├── amma-config.json
├── run_1nf.sh
├── run_afxdp_us.sh
└── parse.sh
```

Primary fair comparison:

```text
Our native manager:
  1 C L2-forward NF

vs

FLASH userspace:
  1 C L2-forward NF
  stock kernel
```

Match as closely as possible:

```text
port
queue
packet size
core placement
busy/default AF_XDP mode
UMEM sizing
batch size
```

Use the C implementation for pure performance comparison unless a Rust comparison is explicitly desired.

### Commit

```text
bench: integrate stock-kernel FLASH baseline
```

### Acceptance

The run must confirm:

```text
stock kernel
no FLASH kernel redirection interface
no FLASH-patched-kernel dependency
```

---

# 12. Stage 9 — Our ONVM Side Only

Add:

```text
--bench-onvm-only
```

or equivalent.

This mode should execute:

```text
Port1 AF_XDP socket
      ↓
UMEM
      ↓
copy into rte_mbuf
      ↓
ONVM NF1
      ↓
ONVM NF2
      ↓
copy back into UMEM
      ↓
AF_XDP TX
```

Port0/native NF processing should be disabled or fully idle.

Continue reporting:

```text
copy_rx_packets
copy_rx_bytes
copy_rx_failures

copy_tx_packets
copy_tx_bytes
copy_tx_failures
```

This experiment intentionally measures the compatibility-path cost.

### Commit

```text
bench: add combined-manager ONVM-only benchmark mode
```

### Acceptance

Both ONVM NFs must process the controlled stream while native-side workers remain absent or inactive.

---

# 13. Stage 10 — Original OpenNetVM Baseline

Do not describe the modified combined tree as "original OpenNetVM."

Create a pinned clean checkout/worktree of upstream OpenNetVM corresponding to the project's current generation.

The project's existing base is OpenNetVM 20.10 with DPDK 20.05.

Build an upstream-compatible version with mlx5 support enabled for DPU1.

Run the same two benchmark NFs:

```text
NF1 = L2 forward
NF2 = L2 forward
```

Path:

```text
DPU2 p1
 ↓
DPU1 p1
 ↓
DPDK RX
 ↓
ONVM NF1
 ↓
ONVM manager
 ↓
ONVM NF2
 ↓
DPDK TX
 ↓
DPU2 p1
```

This isolates:

```text
our ONVM compatibility datapath
vs
native DPDK/OpenNetVM datapath
```

Record:

```text
OpenNetVM SHA
DPDK SHA
patch state
build flags
mlx5 PMD state
```

### Commit

```text
bench: add pristine OpenNetVM baseline
```

### Acceptance

The baseline must use a clean upstream source tree and emit its source/build metadata.

---

# 14. Stage 11 — Cross-Chain Benchmark Instrumentation

This stage is executed after inter-chain communication is implemented.

Do not redesign the handoff in the benchmark code. Only expose measurement and correctness instrumentation.

Required counters:

```text
dpdk_to_afxdp_handoffs
afxdp_to_dpdk_handoffs

handoff_packets
handoff_bytes

handoff_zero_copy_packets
handoff_copy_packets
handoff_copy_bytes

handoff_failures
handoff_ring_full
handoff_no_buffer

handoff_batch_count
handoff_batch_packets
```

The benchmark must truthfully establish whether the transition is:

```text
zero-copy descriptor handoff
single-copy
descriptor conversion
or another mechanism
```

Do not infer "zero-copy" only because both sides use a unified UMEM architecture.

For validation builds only, optionally record timestamps around:

```text
ONVM NF2 TX
cross-chain handoff
AF_XDP NF1 RX
```

Do not use per-packet timestamping in throughput builds.

### Commit

```text
bench: instrument cross-runtime handoff
```

### Acceptance

For a 1,000-packet controlled run:

```text
ONVM NF1      = 1000
ONVM NF2      = 1000
cross handoff = 1000
AF_XDP NF1    = 1000
AF_XDP NF2    = 1000
final receive = 1000
hop_count      = 4
```

---

# 15. Stage 12 — Full Combined Architecture Benchmark

This is the primary system experiment.

Topology:

```text
DPU2 p1
   ↓
DPU1 p1
   ↓
ONVM NF1
   ↓
ONVM NF2
   ↓
INTERNAL DPDK → AF_XDP HANDOFF
   ↓
AF_XDP NF1
   ↓
AF_XDP NF2
   ↓
DPU1 p0
   ↓
DPU2 p0
```

Measure:

```text
throughput
end-to-end closed-loop latency
cycles/packet
cache misses/packet
context switches/sec
drops
ring occupancy
ring high-water marks
handoff counters
copy counters if any
```

Call the latency metric:

```text
end-to-end closed-loop latency
```

rather than claiming synchronized one-way latency.

Both timestamp endpoints can remain on DPU2, eliminating cross-host clock synchronization problems.

### Commit

```text
bench: add four-NF heterogeneous chain benchmark
```

### Acceptance

Every final packet must have:

```text
valid sequence
correct path_id
hop_count = 4
```

---

# 16. Stage 13 — KNI Compatibility Layer

Use the same DPDK generation as the OpenNetVM baseline, preferably DPDK 20.05.

Create:

```text
bench/baselines/kni_bridge/
├── README.md
├── build_kni.sh
├── kni_compat/
├── setup.sh
├── cleanup.sh
└── run.sh
```

On Linux 6.8, old DPDK KNI code may require compatibility patches.

If patches are necessary:

```text
patch only Linux-kernel API incompatibilities
do not optimize KNI
record every patch
store patch files in repository
record source SHA
```

Do not tune KNI in a way that would turn the baseline into a custom optimized architecture.

### Commit

```text
bench: add DPDK 20.05 KNI compatibility baseline
```

### Acceptance

A controlled packet must successfully travel:

```text
DPDK userspace
 ↓
rte_kni
 ↓
Linux KNI netdev
```

and be visible in a kernel capture or equivalent counter path.

---

# 17. Stage 14 — KNI → NIC → AF_XDP Baseline

This is the main alternative architecture requested for B4.

Logical path:

```text
DPU2 p1
 ↓
DPU1 p1
 ↓
DPDK NF1
 ↓
DPDK NF2
 ↓
KNI
 ↓
Linux kernel
 ↓
DPU1 physical NIC TX
 ↓
physical recirculation
 ↓
DPU1 AF_XDP ingress
 ↓
AF_XDP NF1
 ↓
AF_XDP NF2
 ↓
DPU1 NIC TX
 ↓
DPU2
```

Recommended use of current cabling:

```text
                         DPU1
                    +----------------+
DPU2 p1 ----------> | DPDK p1        |
                    | NF1 → NF2      |
                    |      ↓          |
                    |     KNI         |
                    |      ↓          |
                    | kernel          |
                    |      ↓          |
                    | DPU1 p0 TX -----+------> DPU2 p0
                    |                  |           |
                    |                  |      XDP reflector
                    |                  |           |
                    | DPU1 p0 RX <----+-----------+
                    |      ↓          |
                    | AF_XDP NF1      |
                    |      ↓          |
                    | AF_XDP NF2      |
                    |      ↓          |
                    | DPU1 p0 TX -----+------> DPU2 p0 FINAL
                    +----------------+
```

The DPU2 reflector must distinguish between recirculation traffic and final output.

Suggested state:

```text
path_id = KNI_RECIRC
  → reflector changes path_id
  → XDP_TX back toward DPU1

path_id = FINAL
  → collector consumes/records packet
```

This avoids infinite recirculation.

Important methodological note:

The KNI+NIC baseline measures the aggregate cost of:

```text
KNI handoff
+ kernel path
+ physical NIC recirculation
```

It does not isolate KNI alone.

Therefore, if feasible, add an optional second baseline:

```text
kni-software-handoff
```

to separate:

```text
our direct internal handoff
vs
KNI software/kernel handoff
vs
KNI + physical NIC recirculation
```

### Commit

```text
bench: implement KNI physical recirculation baseline
```

### Acceptance

Every final packet must show:

```text
exactly one recirculation transition
hop_count = 4
valid final sequence
```

---

# 18. Stage 15 — Sustainable Throughput Search

Do not simply send at 100% line rate and report whatever is received.

For each frame size, sweep offered load:

```text
10%
25%
50%
75%
90%
100%
```

Then refine around the throughput knee.

Recommended refinement:

```text
1–2% load increments
```

Store:

```text
maximum observed forwarding throughput
highest sustainable throughput below configured loss threshold
```

Recommended threshold:

```text
loss <= 0.01%
```

Also retain zero-loss results separately.

Report both:

```text
Mpps
wire Gbps
```

For Ethernet wire-rate conversion:

```text
wire_bits_per_packet =
(frame_size_including_FCS + 8-byte preamble/SFD + 12-byte IFG) * 8
```

For a 64-byte Ethernet frame:

```text
84 bytes of wire time
```

Do not equate:

```text
payload_bytes * 8
```

with true wire throughput.

### Commit

```text
bench: automate sustainable throughput search
```

### Acceptance

The harness must automatically locate the saturation knee without manual tuning.

---

# 19. Stage 16 — Latency Under Load

Latency must be measured at several offered loads.

For every major architecture:

```text
idle / low-rate
50% of sustainable throughput
90% of sustainable throughput
99% of sustainable throughput
```

Report:

```text
p50
p95
p99
p99.9
```

Avoid relying on ordinary Linux `ping`.

Use benchmark packets containing:

```text
sequence ID
timestamp
path ID
hop count
```

The DPU2 generator/collector should timestamp both send and receive events.

### Commit

```text
bench: add latency-under-load experiments
```

### Acceptance

At least one latency distribution must be collected with valid sequence/path verification at each configured load.

---

# 20. Stage 17 — CPU, Cache, and Context-Switch Measurements

Required for comparisons B2, B3, and B4.

Primary metrics:

```text
cycles / successfully forwarded packet
cache misses / packet
cache miss rate
context switches / second
context switches / million packets
```

For the combined manager, capture component-level CPU placement:

```text
ONVM NF1
ONVM NF2

AF_XDP NF1
AF_XDP NF2

native RX worker
native TX worker

ONVM compatibility RX worker
ONVM compatibility TX worker

manager/control thread

ksoftirqd / NAPI processing
```

For KNI additionally track:

```text
KNI-related kernel work
kernel networking CPU
```

Also report:

```text
total active DUT cores
aggregate CPU utilization
```

### Commit

```text
bench: add system efficiency experiments
```

### Acceptance

A B4 run must produce enough data to attribute CPU cost to both userspace and kernel-side processing.

---

# 21. Stage 18 — Master Benchmark Runner

Create:

```text
bench/run.py
```

Example:

```bash
sudo ./bench/run.py \
    --benchmark combined-vs-kni \
    --sizes 64,128,256,512,1024,1518 \
    --repetitions 5
```

Execution flow:

```text
preflight
  ↓
environment configuration
  ↓
build/SHA verification
  ↓
start DUT
  ↓
wait for readiness
  ↓
warmup
  ↓
start perf/counter collection
  ↓
generate traffic
  ↓
collect latency
  ↓
stop traffic
  ↓
validate path
  ↓
collect final counters
  ↓
stop DUT
  ↓
cleanup
  ↓
write normalized result
```

Never move to the next repetition if correctness validation fails.

Directory structure:

```text
results/
  YYYYMMDD-HHMMSS/
    metadata.json
    summary.csv

    raw/
      manager.stdout
      manager.stderr
      perf.txt
      nic-before/
      nic-after/
      generator/
      latency/
      counters/
```

### Commit

```text
bench: add reproducible paper experiment runner
```

### Acceptance

One command must run a full experiment repetition and produce a self-contained result directory.

---

# 22. Stage 19 — Deterministic Analysis and Paper Figures

Create:

```text
bench/analysis/
├── validate.py
├── summarize.py
├── throughput.py
├── latency.py
├── efficiency.py
└── plot_all.py
```

All plots must derive from raw CSV/result files.

Never manually type benchmark values into plotting scripts.

Recommended paper figures:

```text
Figure A
XDP redirect vs DPDK L2fwd
Throughput vs packet size

Figure B
Native combined-manager AF_XDP path vs FLASH vanilla
Throughput and latency

Figure C
Our ONVM compatibility path vs original OpenNetVM
Throughput and latency
CPU cycles/packet
Cache misses/packet
Context switches

Figure D
Combined heterogeneous manager vs KNI/NIC baseline
Throughput vs packet size

Figure E
Combined heterogeneous manager vs KNI/NIC baseline
Latency p50 / p99

Figure F
Combined heterogeneous manager vs KNI/NIC baseline
Cycles/packet
Cache misses/packet
Context switches/Mpacket
```

For each point:

```text
5 repetitions minimum
median
spread/error bars
```

Store raw samples so the result can be recomputed later.

### Commit

```text
bench: add deterministic result analysis
```

### Acceptance

Deleting the generated plots and rerunning `plot_all.py` must regenerate all figures only from saved raw results.

---

# 23. Exact Main B4 Comparison

## Proposed Combined Architecture

```text
Ingress DPU1 p1
     │
 ONVM NF1
     │
 ONVM NF2
     │
     │ internal heterogeneous-runtime handoff
     ▼
 AF_XDP NF1
     │
 AF_XDP NF2
     │
Egress DPU1 p0
```

## KNI-Based Baseline

```text
Ingress DPU1 p1
     │
 DPDK NF1
     │
 DPDK NF2
     │
    KNI
     │
 Linux kernel
     │
 NIC TX
     │
 physical recirculation
     │
 NIC RX
     │
 AF_XDP NF1
     │
 AF_XDP NF2
     │
 NIC TX
```

Both systems must execute four logically equivalent NFs.

The intended comparison is the cost of the runtime-domain transition.

The research question should be framed as:

> What is the performance and system-efficiency cost of crossing from a DPDK/OpenNetVM execution domain into an AF_XDP execution domain using a conventional kernel/NIC path, compared with a unified manager that supports a direct in-host handoff?

Do not write that the proposed architecture "must" outperform the baseline. The experiment should establish the result.

---

# 24. Fairness Rules

The harness must enforce the following wherever possible:

```text
same hardware
same cables
same packet sizes
same offered load
same number of logical NFs
same NF operations
same chain order
same measurement interval
same warmup
same number of repetitions
same CPU frequency policy
same hyperthreading state
same NUMA locality policy
same NIC queue count
same loss threshold
same throughput calculation method
same latency statistic definitions
```

Any unavoidable difference must be recorded.

Examples:

```text
FLASH kernel vs stock kernel
KNI physical recirculation vs direct shared-memory handoff
copy-based ONVM compatibility vs native OpenNetVM zero-copy mbuf chaining
```

---

# 25. Release vs Validation Builds

Keep two build modes.

## Validation build

May enable:

```text
frame ownership checks
wrong-slice checks
duplicate-free detection
extra state transitions
per-handoff diagnostics
additional logging
optional timestamps
```

Use it for correctness.

## Release benchmark build

Must disable expensive validation-path instrumentation.

Use it for paper throughput and latency.

Every result must record:

```text
build_mode=validation
```

or:

```text
build_mode=release
```

No final performance plot should accidentally mix the two.

---

# 26. Recommended Result Files

Per run:

```text
metadata.json
correctness.json
throughput.csv
latency.csv
perf.csv
nic.csv
nf_counters.csv
handoff.csv
```

Important normalized fields:

```text
offered_mpps
received_mpps
offered_wire_gbps
received_wire_gbps
loss_pct

p50_us
p95_us
p99_us
p999_us

cycles_per_packet
instructions_per_packet
cache_misses_per_packet
context_switches_per_million_packets

nf1_packets
nf2_packets
nf3_packets
nf4_packets

handoff_packets
handoff_failures
```

---

# 27. Required Correctness Gates Before Reporting Performance

A run must be rejected if any of the following occur:

```text
wrong hop count
wrong path ID
sequence corruption
unexpected duplicate packets
unexpected frame ownership violation
cross-chain handoff failure
manager crash
NF crash
XDP detach
unexpected queue change
wrong NUMA placement
unexpected link-speed change
packet generator error
invalid result parsing
```

Do not report throughput from a run that fails correctness.

---

# 28. Commit Dependency Order

Codex should implement and commit stages in this order:

```text
00 evaluation contract
        ↓
01 topology/preflight
        ↓
02 generator
        ↓
03 packet/path validation
        ↓
04 common metrics
        ↓
05 XDP baseline
        ↓
06 DPDK baseline
        ↓
07 native-only mode
        ↓
08 FLASH vanilla
        ↓
09 ONVM-only mode
        ↓
10 original OpenNetVM
        ↓
        ┌─────────────────────────────┐
        │ inter-chain work completed │
        └──────────────┬──────────────┘
                       ↓
11 cross-chain instrumentation
        ↓
12 full combined benchmark
        ↓
13 KNI compatibility
        ↓
14 KNI/NIC/AF_XDP baseline
        ↓
15 throughput search
        ↓
16 latency-under-load
        ↓
17 perf/system metrics
        ↓
18 master runner
        ↓
19 analysis and paper plots
```

Do not combine multiple stages into one large commit.

---

# 29. Important Methodological Decisions

## 29.1 FLASH comparison

On an unmodified Linux kernel:

```text
FLASH userspace library + one AF_XDP NF
```

is a valid stock-kernel baseline.

However:

```text
FLASH optimized zero-copy NF-to-NF chaining
```

requires FLASH's kernel modifications.

Therefore the benchmark naming should distinguish:

```text
FLASH-vanilla
AF_XDP-US
FLASH-ZC / FLASH patched-kernel mode
```

and not conflate them.

For the planned comparison against our native manager on stock Linux, the safest primary experiment is:

```text
our native AF_XDP path, 1 L2fwd NF
vs
FLASH C L2fwd on stock kernel, 1 NF
```

If multi-NF stock-kernel chaining is desired, treat it as an AF_XDP-US-style userspace-chain baseline.

---

## 29.2 KNI baseline interpretation

The requested KNI experiment includes:

```text
DPDK
→ KNI
→ Linux kernel
→ NIC TX
→ physical recirculation
→ NIC RX
→ AF_XDP
```

Therefore the measured penalty contains multiple components.

The paper must not claim the full difference is caused solely by KNI.

If practical, add a second KNI software-only transition baseline to separate:

```text
KNI/kernel transition overhead
```

from:

```text
extra NIC traversal overhead
```

---

# 30. Final Deliverables

The complete implementation should provide:

```text
1. Reliable common preflight and cleanup framework
2. Reproducible DPU2 traffic generator
3. XDP redirect baseline
4. Plain DPDK L2fwd baseline
5. Native-manager-only benchmark mode
6. FLASH stock-kernel integration
7. ONVM-manager-only benchmark mode
8. Clean upstream OpenNetVM baseline
9. Cross-chain instrumentation
10. Four-NF combined benchmark
11. KNI compatibility layer
12. KNI → NIC → AF_XDP baseline
13. Automated throughput saturation search
14. Latency-under-load runner
15. perf-based CPU/cache/context-switch collector
16. Master benchmark runner
17. Deterministic analysis and plotting pipeline
```

The final framework should make every paper data point traceable back to:

```text
exact source SHA
exact configuration
raw traffic-generator output
raw NIC counters
raw manager/NF counters
raw perf output
correctness validation
normalized result row
```

That traceability is essential for a reliable systems-paper evaluation.
