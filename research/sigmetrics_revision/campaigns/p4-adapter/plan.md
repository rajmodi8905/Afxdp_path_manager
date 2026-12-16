# P4 · The simplest competing design: stock ONVM + an in-process native-function adapter

Campaign id `p4-adapter`. Branch `p4-onvm-native-adapter`. Status: code built and tested locally without a NIC; **no hardware result yet**.

## Purpose and hypothesis

Harsh's E3 note (`baseline_comparison.md`) names a simpler design that might give most of what XPM claims: keep the AF_XDP PMD primary and the stock ONVM secondaries, and let native processing functions run in-process on the mbuf payload (`rte_pktmbuf_mtod`/`data_len`) with no copy, then continue on the same mbuf. P4 builds that competitor and measures it against XPM's O2A mixed chain.

H0, which we try to refute, says that at equal per-packet work, topology, generator, frame sizes and CPU budget, the adapter reaches XPM O2A's PDR, latency and CPU efficiency.

- **XPM's datapath claim does not survive** if at every size at least one adapter variant has a PDR whose five-run min–max range reaches or exceeds XPM's median, and its p50/p99 latency at 50% PDR and its cycles/packet are no worse. XPM's novelty must then rest on non-performance properties (see the end).
- **H0 is refuted** if XPM's PDR exceeds both adapter variants beyond the confirmation ranges at a size, or if the adapter cannot run at all (for example, a UMEM registration blocker). The result is then reported per size, and never as an average.

## What was built

| Item | Files |
|---|---|
| Adapter interface: data pointer, length, verdict; no XPM, libxdp or DPDK types | `bench/baselines/onvm_native_adapter/xpm_native_adapter.h` |
| XPM side, linked with XPM's **unmodified** `onvm_afxdp_nf_registry.c` and `nfs/afxdp_simple_forward.c` | `xpm_native_adapter.c` |
| ONVM host: a stock-nflib NF that runs the stages on its own mbuf and forwards it (TONF or OUT with XPM's own MAC reflection) | `adapter_host.h`, `onvm_native_adapter_nf.c` |
| NIC-free tests on synthetic mbufs (real EAL/mempool, `--no-huge --in-memory`, no root) | `test_adapter.c`, `test_probe_nf.c` |
| Build plus build record (source commit, source digests with git blobs, binary SHA-256 values, stock build manifest hash) | `build.sh`, `build_record.py` |
| Launcher (same transaction as `onvm_af_xdp/launch.py`, with two PMD ports) | `launch.py`, `run.sh` |
| Diagnostic PMD build `fixed-txpath`: patch 1 plus TX-branch counters | `bench/baselines/onvm_af_xdp/dpdk-20.05-af_xdp-tx-3-path-counters.patch`, `pmd_build.py`, `setup_pmd.sh` |
| Harness kinds `onvm_native_adapter` (path id 13) and `onvm_native_adapter_fused` (14) | `bench/paper/run_point.py`, `bench/paper/measure_point.py`, `bench/capacity/capacity_support.py` |
| Placement, per-point audit, campaign driver, offline report | `bench/review/adapter_plan.py`, `adapter_audit.py`, `adapter_campaign.py`, `report_adapter.py`, `test_adapter_audit.py` |

Per packet, the native work is exactly that of one XPM native NF thread (`onvm_afxdp.c`):

1. XPM's benchmark hop accounting. For the reserved EtherType and magic only, the hop counter is incremented, and a saturated counter drops the packet. XPM implements this as a static manager function. The adapter repeats the same statement sequence, reading the frame at `umem_base + desc.umem_addr`, and the tests check every case.
2. The registered handler, through XPM's own `simple_forward` fast path.

The holder that the native function sees carries `umem_addr = data − umem_base`. For an AF_XDP PMD port, this is the frame's byte offset in the UMEM that the PMD registered, and a test checks it against the PMD's own TX address formula. The adapter deliberately does not copy XPM's per-packet relaxed atomic counter increments. A stage has a single owner thread, so plain counters are used, which favours the competitor.

## Systems compared (all with 4 hops, the same generator and the same markers)

All three systems use the crossing profile of the loss/load campaign: DUT CPUs 23–31 on NUMA3, generator CPUs 1–22, controller on CPU 0, one queue per port, and both ports' queue IRQs on CPU 23. Ingress is DUT_DPDK and egress is DUT_AF_XDP. The generator settings are those of `zero_copy_ipc_o2a`: GEN_DPDK → DUT_DPDK, then DUT_AF_XDP → GEN_AF_XDP, with the final source MAC check and 4 hops. Only the path id differs.

| System | Processes and threads (core) | Busy-polling threads |
|---|---|---:|
| `xpm-o2a` (`zero_copy_ipc_o2a`) | manager 23, port0 RX 24, port0 TX 25, native NFs 26, 27, port1 RX 28, port1 TX 29, ONVM NFs 30, 31 | 8 |
| `adapter-dedicated` | pristine ONVM manager (fixed PMD), master 23, TX 25, RX 28; `amma_onvm_l2fwd` 30 → 31 → adapter NF (simple_forward) 26 → adapter NF (simple_forward, OUT port 1) 27 | 6 |
| `adapter-fused` | same manager; `amma_onvm_l2fwd` 30 → adapter NF 31 running its ONVM hop, then two simple_forward stages, then OUT port 1 | 4 |

The adapter is never given fewer cores than it can use. Stock ONVM runs one TX thread per queue, and the one-queue AF_XDP PMD allows one queue per port, so CPUs 24 and 29 stay idle for the adapter. The ONVM NFs are the same benchmark NF as the published stock-ONVM baseline. XPM's ONVM NFs are its modified `simple_forward`/`bridge` (the same hop accounting). That difference already exists in the matched campaign and is disclosed there.

## TX zero copy on the testbed configuration

DPDK 20.05 `af_xdp_tx_zc()` sends an mbuf as a bare descriptor only when `mbuf->pool == umem->mb_pool`. Otherwise it allocates a UMEM mbuf and copies with `rte_memcpy`. In the adapter's topology, the egress port is not the port that received the frame. The code was read at revision `e2a2344`:

- The PMD creates one UMEM per RX queue over that queue's mempool: `xdp_umem_configure()` sets `umem->mb_pool = rxq->mb_pool` and `umem->buffer = get_base_addr(pool)`. TX queues share their RX queue's UMEM (`txq->umem = rxq->umem`).
- Pristine ONVM passes the single `pktmbuf_pool` to `rte_eth_rx_queue_setup` for every port (`onvm_init.c:379`).
- The baseline's `initialization.c` makes that pool one page-aligned memzone with one memory chunk.

Both ports therefore register UMEMs over the same memory, with `umem->mb_pool` equal to the same pool. Every mbuf the adapter transmits comes from that pool: the adapter allocates nothing and refuses foreign-pool or multi-segment mbufs, and counts `foreign_pool`, which the audit requires to be 0. By the code, **egress TX is zero copy without any PMD change, so no fix was implemented.** The manager never closes its ports, so `xdp_umem_destroy()` does not run, and the double `rte_mempool_free` that closing two ports over one pool would cause is never reached.

This has not been verified on hardware. Two things can still fail:

- The kernel or mlx5 might refuse a second zero-copy UMEM registration over pages that are already registered. The XSK create wrapper would then fail and the launcher stop.
- The direct-descriptor branch might not be taken.

The diagnostic `fixed-txpath` build prints, per TX queue, the registered pool name and pointer, the UMEM base, and how many mbufs went direct and how many were copied. `adapter_audit.py` requires one shared pool for both ports, `copied == 0`, and an egress `direct` count of at least the delivered packets. The diagnostic statements exist only under `-DAF_XDP_TX_PATH_DIAG`, so timing runs use the paper's `fixed` build unchanged. If the registration is refused, the fair fix would be shared-UMEM support in the PMD (a later DPDK feature), which is a disclosed PMD change outside this campaign. Record it as a blocker; do not substitute a copying TX.

## Exact hardware run plan (amma; the lead runs every step)

Steps marked **root** need sudo; the others run as `raj.modi` with `nice -n 19` and `make -j2`. Paths are relative to the checkout used for runs (this branch, committed and clean).

1. (user) Stock ONVM-over-AF_XDP build: `bash bench/baselines/onvm_af_xdp/setup.sh`. This build was done in `~/xpm-next/p4-onvm-native-adapter`; see the report.
2. (user) Fixed PMD builds, one DPDK build each, about 1 h each at `-j2`. Not done, because the coordinator asked to keep amma builds minimal:
   `bash bench/baselines/onvm_af_xdp/setup_pmd.sh fixed` and `bash bench/baselines/onvm_af_xdp/setup_pmd.sh fixed-txpath`.
3. (user) Adapter build and NIC-free tests: `bash bench/baselines/onvm_native_adapter/build.sh`, which writes `bench/.build/onvm_af_xdp/native-adapter-build-manifest.json`. Repeat it after any commit that touches the adapter sources, because the record pins source digests.
4. The XPM build under test needs `onvm/onvm_mgr/build/onvm_mgr_combined`, `af_xdp_kern.o` and `examples/{simple_forward,bridge}/build/*` in `$XPM`. Use the lead's current XPM release build, after P1 if it has landed. The protocol records `$XPM`'s commit.
5. **root** TX zero-copy qualification: 6 points, about 10 min.
   ```sh
   sudo python3 bench/review/adapter_campaign.py --output bench/results/p4-adapter-txpath \
     --generator <bench_capacitygen> --implementation-root $XPM --baseline bench/.build/onvm_af_xdp \
     --pmd fixed-txpath --paired-env <loss-load inputs/paired.env> --qualify-only
   ```
   Each system runs at 64 and 1518 B, 100 kpps, 5 s, with zero loss required. For both adapter points, `raw/adapter-audit.json` must show `"tx_zero_copy": "verified"`. If it does not, stop and report.
6. **root** Main campaign (fixed PMD):
   ```sh
   sudo python3 bench/review/adapter_campaign.py --output bench/results/p4-adapter \
     --generator <bench_capacitygen> --implementation-root $XPM --baseline bench/.build/onvm_af_xdp \
     --pmd fixed --paired-env <loss-load inputs/paired.env>
   ```
   Run it under the same host isolation as the paper campaign (`host_isolation.py apply`). It resumes after interruption: points are hashed, and an unrecorded attempted point must be inspected first.
7. (user) Offline analysis: `python3 bench/review/report_adapter.py bench/results/p4-adapter`.

**Variables.** Each case changes only the system (3) or the frame size (64, 128, 1024, 1518 B). The PMD build is fixed per campaign. The TX-path diagnostic is a separate qualification campaign, so its counters never touch timing points.

**Run count and duration (estimate).** There are 6 qualification points. Each of the 12 cases has about 8–12 survey points of 5 s, at least 5 confirmation points of 30 s (more if a group fails), and 15 latency points of 30 s, or about 30–35 points. Each point costs roughly 60–80 s, including DUT start, the 5 s warmup and teardown. That is about 400 points, **about 8–10 h**, plus about 10 min for step 5.

## Record contents and analysis

Each point holds `point.json`/`measurement-summary.json` (offered and delivered rates, loss, latency percentiles, cycles and cache misses per packet, MPERF/TSC core residency, correctness) and `metadata.json` (SHA-256 of every running DUT binary, the generator command, CPU and IRQ placement, environment). For adapter points, `raw/adapter-audit.json` adds:

- both PMD ports, the descriptors, the pool geometry and the XSK zero-copy and health records;
- each NF's forwarding step and packet and hop coverage;
- each native stage's coverage, hop failures and outside-UMEM count;
- `unsupported_mbuf` and `foreign_pool` counts;
- sampled packet-pool occupancy (10 ms period, from the last adapter NF's idle-loop callback: min, max and mean in-use, a 64-bucket histogram);
- and, for `fixed-txpath` runs, the TX branch counters.

`raw/adapter-build.json` pins the adapter build record. XPM points keep their zero-copy audit. `campaign-status.json` records each case's selected runs with their digests, and `acquisition-manifest.json` hashes every input.

`report_adapter.py` re-checks every selected `point.json` digest. It writes `p4-results.csv` and `p4-results.md` with, per system and size:

- PDR as the median and min–max of the five confirmation runs' delivered Mpps;
- the medians of five runs of p50, p99 and p99.9 latency at 10, 50 and 90% of PDR;
- cycles/packet, cache-misses/packet and active core equivalents at 50%;
- adapter pool occupancy;
- adapter-to-XPM ratios.

**Buffer lifecycle caveat.** Today XPM prints only an end-of-run `frame_audit` (free frames) and no periodic occupancy. A like-for-like occupancy comparison needs P2's home-pool free-frame instrumentation in the XPM build. Without it, the report shows adapter occupancy alone and does not infer XPM's.

## Local verification (done)

Built on amma in `~/xpm-next/p4-onvm-native-adapter` at commit `cae533b` with `nice -n 19` and `-j2`. The stock build is `onvm_mgr` sha256 `70c3d91b…`; `amma_onvm_l2fwd` is `19c08e2b…`. The adapter NF is `onvm_native_adapter_nf` sha256 `fcf98d50…`. The records are copied to `build-records/`: the adapter build record, the stock build manifest and the test log, which shows 12/12 passing. The micro-measurement from that run, 21.5 / 36.6 TSC cycles per packet for a host with 1 / 2 stages, was taken on shared CPU 0 under nice. It is indicative only and is not a datapath result. The `fixed` and `fixed-txpath` PMD builds were **not** made, because the coordinator asked to keep amma build load minimal. They are run-plan step 2.


- On amma, `build.sh` builds the XPM-side archive with `-Werror` from unmodified XPM sources, the NF and the test against the stock SDK. The test (12 functional cases plus a cycles-per-packet micro-measurement) is run, and its log is pinned in the build record.
- `python3 -m unittest test_adapter_audit` checks placement against XPM's core map, the audit on synthetic records (a clean point, coverage, hop, foreign-pool, port and XSK failures, and TX-path verified, copied and split pools), harness registration (topology equals O2A, unique path ids, both ports steered) and the campaign environment and binaries.
- `bench/baselines/onvm_af_xdp/test_pmd_build.py` covers the new `fixed-txpath` variant, and patch 3 applies after patch 1 to the pinned PMD source.

## How much of XPM's novelty this competitor covers (pre-measurement assessment)

**Covered by the adapter (about 30 lines of glue plus stock ONVM):**

- Native processing code runs on ONVM-delivered packets in-process, with zero payload copy.
- The frame leaves through the second AF_XDP port without a copy (by code reading, verification pending).
- Unmodified ONVM NFs stay in the same chain.

The core "mixed native + ONVM chain without a copy" datapath capability can therefore be reproduced without XPM's ownership-transfer machinery, at least for native functions that fit an ONVM NF's process model.

**Not covered:**

- The native functions are not native AF_XDP NFs. They need a DPDK EAL secondary process with hugepages, an ONVM service ID and the PMD primary, and a dedicated native stage costs a full ONVM NF process. The adapter cannot run a native-only chain without DPDK. XPM can (native-only kind).
- Ownership is not scoped per domain. A crash in an adapter NF strands the mbufs it holds in the shared pool, because stock ONVM has no reclamation. XPM's home-pool return and frame recovery (E6) have no counterpart.
- Zero-copy TX depends on every port sharing one pool by construction. That is true for pristine ONVM, but it is a property of this configuration and not a guarantee of the design. Any second pool, clone or multi-segment mbuf falls back to a PMD copy.
- The adapter inherits the PMD's limits: one queue per port, and therefore one ONVM TX thread for both ports.

**Unknown until measured:** whether XPM's datapath is faster. If the adapter matches XPM's PDR and latency, the defensible contribution narrows to the ownership, recovery and native-without-DPDK properties above, in line with Harsh's E3 wording. If it does not, the gap per size, with cycles/packet and pool occupancy, shows where the difference lies. That attribution would still be correlational unless a single variable is isolated.

One observation from building the adapter: XPM's native handler API gives an NF only a holder (UMEM offset, length, action) and no data pointer. The only data access in the benchmark chain is the manager-side hop accounting. The adapter's interface (data pointer, length, verdict) is strictly more usable by native code than XPM's current handler API.
