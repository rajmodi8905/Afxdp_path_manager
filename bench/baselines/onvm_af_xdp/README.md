# Matched OpenNetVM and OpenNetVM-over-AF_XDP baselines

This baseline builds pristine OpenNetVM `61ce33a4ca6d3d7662bb091bdd8bcfc9a61c792d`
with its pristine DPDK 20.05 revision `e2a234488854fdeee267a2aa582aa082fce01d6e`.

The measured repaired baseline uses two source changes. The [initialization
adapter](initialization.c) masks checksum offloads that the AF_XDP PMD does
not advertise and supplies page-aligned 4 KiB mempool elements for the
translated IOMMU. The [PMD TX patch](dpdk-20.05-af_xdp-tx-1-submit-reap.patch)
changes descriptor submission, wakeup, and completion reaping. The
[diagnostic patch](dpdk-20.05-af_xdp-tx-2-diag-counters.patch) and
[TX path accounting patch](dpdk-20.05-af_xdp-tx-3-path-counters.patch)
are separate variants. The build manifest records the PMD patch hashes
and the initialization adapter hash.
It uses local cached clones, installs no packages and patches no upstream source
(the opt-in E2 builds at the end of this file are separate and patched).
The external benchmark NF increments the sequenced packet's hop counter before
executing the requested next-service/output action. Each NF is a separate
secondary process. A single NF is also a secondary process.

`setup.sh` acquires the same exclusive hardware lock used by the measurement
controllers. Run it as the repository user during an offline build boundary:

```sh
bash bench/baselines/onvm_af_xdp/setup.sh
```

The external linker adapters change initialization and teardown only:

* Disable the stock manager's RSS request for the single-queue AF_XDP PMD.
* Supply the existing 40-byte RSS-key length to the mlx5 PMD.
* Request 8192 RX/TX descriptors and record the actual adjusted sizes. Reject
  fewer than 2048 RX descriptors, which cannot cover the pinned AF_XDP PMD's
  initial FILL-ring population.
* Require `XDP_ZEROCOPY` at the NIC socket. Query `XDP_OPTIONS` and
  `XDP_STATISTICS` at creation and teardown, rejecting missing zero-copy
  support and invalid descriptors in the measurement audit.

There is no change to the upstream PMD's packet path. DPDK's AF_XDP PMD may
copy between NIC UMEM and DPDK mbufs; a NIC socket's zero-copy binding does not
prove that this entire pipeline has no copies. That distinction is part of
the comparison.

The C adapter tests compile against the pinned SDK headers and use mocked
sockets. They do not establish that a real NIC is qualified. The build
manifest records binary/configuration/source digests and keeps hardware
qualification explicitly `not_run`.

`launch.py` requires root, point mode, a dedicated-port configuration and the
CPU budgets in `bench/review/matched_plan.py`. Use it through
`bench/paper/run_point.py`, setting `BENCH_MATCHED_BASELINES=1` and selecting `upstream_open_netvm` for physical mlx5
or `upstream_onvm_af_xdp` for `net_af_xdp`. A campaign controller must hold the
hardware lock for the entire point. The runner snapshots and restores host
state and refuses a DUT/generator interface used by the default route.

The matched resource profile has eight DUT CPUs, all on the NIC's NUMA node:
manager 24, TX 25, RX 28, IRQ 29 and up to four NFs on 26,27,30,31.
The generator has CPUs 1–23 and eleven queues. All DUT variants use one RX
queue and one TX queue. Three manager EAL lcores (24,25,28) give the pinned
stock manager exactly one TX worker/queue; its launch order assigns TX to 25
and RX to 28. The native one-NF implementation combines RX/NF/TX on 28;
this optimization must remain visible in comparisons.

Use only 1, 2, 3 and 4 total NFs, as requested by the user. Qualification must
check the shortest and longest chain at both endpoint frame sizes before
rate searches. Main acquisition needs five independent 30-second passing
PDR confirmations and five fresh latency repetitions at 50% of that PDR,
with source-censored attempts retained separately. Every point must validate
each actual NF's hop/packet evidence, queue configuration, socket health,
packet identity and host restoration before it contributes a result.

This NIC-local eight-CPU resource profile differs from experiment 2's fixed
sixteen-CPU profile, whose NF workers run on NUMA1. Results from those two
profiles cannot be substituted for one another in a matched comparison.

Real FLASH chains remain a separate prerequisite: the stock kernel does not
provide FLASH's routing sysfs API, including its copy fallback. This baseline
does not substitute for FLASH or establish AF_XDP-US results.

The acquisition controller is `bench/review/matched_baselines.py`. Its fixed
matrix contains native, ONVM, stock ONVM and ONVM over AF_XDP at 1–4 NFs and
64/1024 bytes (32 cases). It runs sixteen shortest/longest endpoint
qualifications before any searches. A point records exact executable paths,
binary digests and process multiplicities, verifies each NF's actual CPU,
source/DUT budgets, active queue IRQ placement, and hashes the raw evidence.
Resume checks these hashes before reusing a point.

`bench/review/report_matched_baselines.py` independently replays selected
NF/socket audits and validates those resource and binary identities. It
exports median/95%-interval CSVs and throughput/p99/p99.9 plots only after
acquiring the offline hardware lock. It retains undefined/source-limited PDR
cases and explicitly excludes real FLASH and AF_XDP-US.

For the ordered review campaign, use `bench/review/continue_matched_baselines.py`.
The driver requires root and the exact committed checkout SHA. It waits for
all 24 experiment-3 cases and validated perf attribution, then performs the
offline builds/tests, endpoint acquisition/audit, full subset and report.
It stops if qualification fails. Completion marks review item4 only
`partially-measured`; the two excluded systems remain outstanding. The
already-running experiment1/2/3 controllers use their own frozen worktrees;
this controller does not modify them or bypass their completion gates.

## Experiment E2: opt-in patched PMD builds

Everything above describes the default `stock` build, which stays pristine.
E2 tests one candidate cause of this baseline's throughput ceiling by
changing only the DPDK 20.05 AF_XDP PMD's TX routine:

* `dpdk-20.05-af_xdp-tx-1-submit-reap.patch`: `af_xdp_tx_zc()` submits the
  burst before `kick_tx()` wakes the kernel, and reaps every ready completion
  (bounded by the completion-ring size) instead of at most `nb_pkts`. The
  copy-mode routine gets the same reap change. See the patch header.
* `dpdk-20.05-af_xdp-tx-2-diag-counters.patch`: per-queue TX counters,
  compiled only with `-DAF_XDP_TX_DIAG`, printed as one
  `{"af_xdp_pmd_tx_diag":true,...}` line per queue at port close or process
  exit.

Build either variant after the stock build, during an offline build boundary
(same lock as `setup.sh`):

```sh
bash bench/baselines/onvm_af_xdp/setup_pmd.sh fixed           # patch 1
bash bench/baselines/onvm_af_xdp/setup_pmd.sh fixed-counters  # patches 1+2, -DAF_XDP_TX_DIAG
```

Each variant gets its own ONVM and DPDK clones under
`$ONVM_AFXDP_BUILD_ROOT/pmd/<variant>` (default
`bench/.build/onvm_af_xdp/pmd/<variant>`), the stock SDK `.config` byte for
byte, the same linker adapters and a rebuilt manager. The stock NF binary is
reused (ONVM NFs never call the PMD's TX routine). The variant's
`build-manifest.json` records the patches, flags and digests.

Select the build per run with `BENCH_ONVM_AFXDP_PMD=stock|fixed|fixed-counters`
(unset means `stock`, which behaves exactly as before). It applies only to the
`net_af_xdp` port mode. `bench/paper/run_point.py` passes the environment
through. `bench/review/matched_baselines.py` passes it only to `onvm-af-xdp`
points, pins the selected manager and records `onvm_af_xdp_pmd` in its
protocol; a resumed campaign must keep the same selection, and
`report_matched_baselines.py` must be run with the same selection.

For a non-stock build, `launch.py` refuses to start unless the selected build
exists and matches its manifest: current patch digests, flags, adapter, stock
NF and stock SDK configuration, clean ONVM checkout, and a DPDK checkout whose
only change is the patched PMD source. The run then carries the selection in
`raw/af-xdp-pmd-build.json`, in `metadata.json` (environment overrides and the
manager's path and digest), and as `af_xdp_pmd_build` in
`measurement-summary.json` (and so `point.json`) and
`raw/matched-baseline-audit.json`. A `fixed-counters` run also copies its TX
counter lines there and fails if the manager printed none.
