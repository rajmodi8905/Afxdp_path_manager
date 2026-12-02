# Zero-copy AF_XDP <-> ONVM/DPDK: final results

Branch `cross-chain-communication`, December 2026. This file collects the
whole result: the feasibility experiments, the implementation, how each part
was tested, and the before/after benchmarks. The design it implements is
`ipc_zero_copy_final_plan.md`. Experiment details are in
`tests/zc_proof/checkpoints.md` and raw evidence is in `tests/zc_proof/results/`.

## 1. Summary

- **Zero copy is implemented on every route of the combined manager.** After
  the NIC writes a packet into UMEM, no payload byte is copied again in user
  space: Port 0 native, Port 1 through the ONVM NFs, native -> ONVM (A2O)
  and ONVM -> native (O2A).
- **ONVM path: 30-53% faster.** On the repo's own capacity campaign, Port 1
  through stock `simple_forward` and `bridge` forwards 3.85 Mpps at every
  frame size, against 2.95 Mpps (64 B) down to 2.52 Mpps (1024 B) with the
  copy design. CPU cycles per packet are 22-35% lower, and cache misses per
  packet stay at about 12.8 instead of rising from 31 to 85 with frame size.
- **Cross-chain traffic now works under load.** Bidirectional A2O + O2A at
  saturation runs at about 2.6 M handoffs per second with 0 frames lost. The
  copy design failed every such run because it freed Slice-A frames twice.
- **No frames lost.** Every zero-copy run ends with a frame audit that
  accounts for all 65,536 frames, including runs where the real `bridge` NF
  was killed mid-traffic.

| Path | Copy design | Zero copy |
|---|---|---|
| ONVM path (Port 1, 2 stock NFs), 64 B | 2.95 Mpps | **3.85 Mpps (+30%)** |
| ONVM path, 1024 B | 2.52 Mpps | **3.85 Mpps (+53%)** |
| CPU cycles per packet (all sizes) | 5590-6580 | **4260-4390** |
| Cache misses per packet | 31 (64 B) to 85 (1024 B) | **~12.8 at every size** |
| Bidirectional cross-chain at saturation | every run fails (Slice-A double frees) | **~2.6 M handoffs/s, 0 frames lost** |
| Payload copies after the packet lands in UMEM | 2 per Port-1 packet, 1 per crossing | **0** |

## 2. Test system

| Item | Value |
|---|---|
| Host | `amma`, kernel 6.8.0-138-generic, gcc 11.4.0 |
| NICs | mlx5 ConnectX, firmware 24.41.1000. DUT `enp129s0f0np0` (Port 0), `enp129s0f1np1` (Port 1); generators `enp193s0f0np0`, `enp193s0f1np1` |
| AF_XDP | native XDP, `XDP_ZEROCOPY` on both sockets, one shared UMEM (Port 0 socket created first) |
| Libraries | libxdp 1.6.3, libbpf 0.5.0, DPDK 20.05 (repo submodule, legacy make) |
| UMEM | 65,536 x 4 KiB frames = 256 MiB, split into Slice A (Port 0, native) and Slice B (Port 1, ONVM), 32,768 frames each |
| Rings | fill and RX rings 8192 entries per socket |
| NUMA | DUT NICs on node 3; manager and NFs on node-3 cores 23-31 |

## 3. Design

```mermaid
flowchart LR
  subgraph NIC["mlx5 NIC, AF_XDP zero copy"]
    P0["Port 0"]
    P1["Port 1"]
  end

  subgraph UMEM["UMEM in a DPDK memzone (65,536 x 4 KiB)"]
    SA["Slice A<br/>Pool A: one pinned mbuf per frame"]
    SB["Slice B<br/>Pool B = ONVM packet pool"]
  end

  subgraph Native["Native chain (manager process)"]
    NNF["Native NF"]
  end

  subgraph ONVM["ONVM chain (secondary processes)"]
    ONF["simple_forward -> bridge"]
  end

  SA -. "fill ring" .-> P0
  SB -. "fill ring" .-> P1
  P0 -- "RX: Slice A frame" --> NNF
  NNF -- "TX: same frame" --> P0
  P1 -- "RX: the frame's own mbuf" --> ONF
  ONF -- "TX: the mbuf's own frame" --> P1
  NNF -- "A2O: the frame's own mbuf" --> ONF
  ONF -- "O2A: guard, then the mbuf's own frame" --> NNF

  classDef net fill:#FFEDD5,stroke:#EA580C,color:#7C2D12;
  classDef mem fill:#FEF9C3,stroke:#CA8A04,color:#713F12;
  classDef run fill:#DCFCE7,stroke:#16A34A,color:#14532D;

  class P0,P1 net;
  class SA,SB mem;
  class NNF,ONF run;
```

| Route | Before (copy design) | After (zero copy) |
|---|---|---|
| Port 1 RX -> ONVM NFs | frame copied into a heap mbuf | the frame's own pinned mbuf |
| ONVM NFs -> Port 1 TX | mbuf copied into a new Slice-B frame | the mbuf's own frame is transmitted |
| A2O (native -> ONVM) | frame copied into a heap mbuf | the frame's own pinned mbuf |
| O2A (ONVM -> native) | mbuf copied into a borrowed Slice-A frame | the mbuf's frame becomes the native holder |

How it works:

1. **UMEM in DPDK memory.** The UMEM is a DPDK memzone (`afxdp_umem`)
   reserved after EAL init, so the ONVM NFs (DPDK secondary processes) see it
   at the same virtual address as the manager.
2. **One permanent mbuf per frame.** Each slice's frame allocator is a
   pinned-external-buffer mbuf pool (`rte_pktmbuf_pool_create_extbuf`), with
   exactly one mbuf per UMEM frame and pool cache size 0. Slice B's pool is the
   ONVM packet pool (`MProc_pktmbuf_pool`), so NFs free packets straight back
   into UMEM.
3. **Peer routing.** A frame of the other slice is always returned to its home
   socket's pool, so a Slice-A frame sent on Port 1 (or the reverse) is freed
   and checked in the right place.
4. **Refuse, never copy.** `afxdp_zc_mbuf_to_frame` accepts only an mbuf that
   is exactly one UMEM frame's own mbuf: a single segment, refcnt 1, no live
   clone, from a UMEM pool, data inside its frame, `data_len == pkt_len`.
   Anything else is dropped and counted as `unsupported_mbuf`.
5. **Refill by what came back.** Both ports refill the fill ring only for
   frames the RX ring returned, so the kernel never holds more frames than the
   RX ring can take (see 4.3).
6. **Shutdown frame audit.** At exit the manager checks
   free + in kernel + in TX = 65,536 and prints `unaccounted`.

Native-only mode is not affected: it keeps its original allocator.

## 4. Feasibility experiments (before any manager change)

A standalone prototype (`tests/zc_proof/`) with the plan's exact design was
run on the real NICs first, to answer "will zero copy work" with evidence.
Each checkpoint was committed when it passed.

### 4.1 Checkpoint 1: the mechanism at full scale, across processes — PASS

- 256 MiB memzone, two pinned-extbuf pools of 32,768 mbufs: every frame has
  exactly one mbuf, in its own slice's pool. Setup takes 0.02 s.
- The NF (a separate binary, DPDK secondary) sees the UMEM at the same
  address as the primary.
- 20 s stress with three threads in two processes: **183.4 M handoffs**
  (9.1 M/s through one NF), 0 bad mbufs, 0 illegal ownership transitions;
  18.3 M frames freed inside the NF all went home. Afterwards every frame
  was free exactly once.
- The guard catches every unsupported shape: refcnt 2, a live clone (either
  side), a 2-segment chain, a non-UMEM mbuf, data past the frame,
  `data_len != pkt_len`.
- Header edits (`prepend`, `adj`, `append`) stay inside the frame. The largest
  packet that fits is 3840 B, so the 1024 B limit is a manager choice.
- **Rule found:** an NF must not free the original while a clone is alive.
  The last free calls `free_cb`, a function pointer from the primary process,
  and the NF crashes. `simple_forward` and `bridge` never clone.

### 4.2 Checkpoint 2: UMEM in DPDK memory on the real NICs — PASS

- `xsk_umem__create` accepts the memzone, and the kernel reports
  `XDP_OPTIONS_ZEROCOPY` on both sockets.
- Every packet crossed slices (Port 0 RX -> Port 1 TX and back), the hardest
  case for shared-UMEM ownership: **35.2 M cross-slice transmits** at
  saturation, each completed exactly once and returned to its home pool, in
  both socket orders. Wire captures show packets leave from the address they
  arrived at.
- **Earlier anomaly explained:** libxdp 1.6.3 does not initialize
  `fill->cached_prod` or the completion ring's cached indexes. The Phase 0
  harness passed uninitialized structs; reproduced on purpose (321 frames
  received that were never posted, phantom completions). The manager zeroes
  these structs, so it was never affected.

### 4.3 Checkpoint 3: all four routes through a separate NF process — PASS

- `off`, `a2o`, `o2a`, `bidir`: the NF writes a marker into each packet, and
  the generator captures show that marker on the wire, sent from the same
  UMEM address the NIC received into. A copy anywhere in between could not
  produce that.
- Saturation: up to 94.9 M packets per 30 s run through one NF (3.2 Mpps),
  0 violations, exact conservation.
- NF killed with SIGKILL 30 times under load: every frame the dead NF held
  (about 30 per kill) was reclaimed, and every run ended with every frame
  home exactly once.
- **Hazard found (mlx5, kernel 6.8):** when the XSK RX ring overflows, the
  driver recycles frames user space still owns, so a frame is delivered
  twice. Reproduced without any NF (RX ring 2048, worker stalled 10 ms):
  FAIL without a cap, PASS with frames in the kernel capped below the RX ring
  size. **Rule:** never give the kernel more frames than the RX ring holds.
  The manager already refilled only what it received; a
  `_Static_assert(AFXDP_FILL_RING_SIZE <= AFXDP_RX_RING_SIZE)` now keeps it
  that way.

### 4.4 Checkpoint 4: real NF binaries, and a copy audit — PASS

- The real manager, nflib, `simple_forward` and `bridge`, with the ONVM pool
  swapped for a pinned-extbuf pool in a memzone: the traffic gate passes,
  saturation runs pass (1.94 Mpps at 64 B), and a `bridge` SIGKILL and
  restart under load passes.
- Runtime `memcpy` audit (uprobe on the libc `memcpy` actually selected at
  runtime, 5 s of bidirectional traffic): **0 copies of packet size**. All
  datapath calls were 8-byte multiples inside DPDK ring code (copying mbuf
  pointers).

## 5. Implementation

Six phases, each tested on amma, then committed and pushed:

| Commit | Phase |
|---|---|
| `0e71e57` | 1: UMEM in a DPDK memzone, pinned-mbuf frame allocator, peer routing |
| `6615740` | 2: zero-copy A2O (native -> ONVM passes the frame's own mbuf) |
| `8845aae` | 3: zero-copy O2A (ONVM -> native passes the mbuf's own frame), zero-copy guard |
| `ebe6ec7` | 4: zero-copy Port 1 RX and TX, Port 1 refill by what came back, Pool B = ONVM packet pool |
| `18c4450` | 5: shutdown frame audit, NF SIGTERM/SIGKILL restart testing |
| `be49d2e` | 6: copy paths and helpers deleted; `scripts/check_combined_forbidden_paths.sh` fails the build if they return |
| `f3b7364` | bench audits require the zero-copy contract (zero-copy counters cover all packets, copy counters 0) |
| `0af8882` | benchmark results and evidence |

Main files: `onvm/onvm_mgr/afxdp/onvm_afxdp.c`, `onvm_afxdp_frames.c`,
`onvm_combined_dpdk.c`, `onvm_crosschain_ipc.c`, `onvm_afxdp_types.h`,
`onvm_afxdp_config.h`. `onvm_combined_copy.h` was deleted.
`onvm/onvm_mgr/afxdp/README.md` describes the zero-copy design.

## 6. Verification

Every phase ran: release build and unit tests, a validation build that
checks every frame ownership transition, the repo's traffic gates, and
saturation runs on the NICs. Final state:

- **Unit tests:** AF_XDP helpers; frame allocator (zero-copy pools, peer
  routing, NF-side free, duplicate and foreign returns); cross-chain IPC (A2O
  and O2A identity: same mbuf, same address, no copy counters; the guard
  refuses refcnt 2, live clones, chains, length mismatches, heap mbufs); all
  103 bench tests.
- **Validation-build traffic gates** `off` / `a2o` / `o2a` / `bidir`: pass,
  with 0 illegal frame transitions, 0 duplicate returns, 0 unsupported mbufs,
  copy counters 0.
- **Release saturation, bidirectional cross-chain:** 66.4 M zero-copy
  handoffs in 30 s, `handoff_copy_packets` 0.
- **NF restarts under saturation:** 3 x SIGTERM and 3 x SIGKILL of the real
  `bridge` NF. The manager survived every time, and every run's shutdown
  `frame_audit` accounted for all 65,536 frames.
- **No copy code left:** `scripts/check_combined_forbidden_paths.sh` passes
  (no `combined_copy_`, `rte_memcpy`, `rte_pktmbuf_linearize`,
  `rte_pktmbuf_append` or `rte_pktmbuf_alloc` in the combined datapath).

## 7. Benchmark A: ONVM path (the repo's capacity campaign)

Same harness, generator and settings as the published campaign
(`bench/published/capacity-2026-12-01`):

- variant `combined_manager_onvm_only`: Port 1 -> stock `simple_forward` ->
  stock `bridge` -> Port 1;
- custom sequenced DPDK generator, 11 queues, 56 flows,
  `single-queue-limit.env`;
- 30 s measured after 5 s warmup, 3 runs per size, PAUSE disabled; the
  harness enforces IRQ placement, steering and cleanup;
- offered rate = the published campaign's rate for each size, far above
  capacity, so the result is the forwarding ceiling under overload;
- copy design = commit `cc8b53a`, zero copy = `be49d2e`, run back to back and
  interleaved per run.

All 24 runs passed the harness's correctness, generator-rate and cleanup
checks on the first attempt.

Median of 3 runs (min-max in brackets):

| Frame | Offered (Mpps) | Copy design (Mpps) | Zero copy (Mpps) | Gain |
|---:|---:|---:|---:|---:|
| 64 B | 76.18 | 2.947 [2.946-2.952] | **3.847** [3.771-4.015] | **+30.5%** |
| 128 B | 29.15 | 2.962 [2.955-2.963] | **3.776** [3.740-3.810] | **+27.5%** |
| 512 B | 18.08 | 2.939 [2.938-2.940] | **3.888** [3.842-3.958] | **+32.3%** |
| 1024 B | 11.97 | 2.517 [2.517-2.518] | **3.853** [3.792-3.899] | **+53.1%** |

The copy-design numbers reproduce the published campaign (2.943 / 2.974 /
2.951 / 2.408 Mpps).

| Frame | Gb/s copy -> zc | Cycles/packet copy -> zc | Cache misses/packet copy -> zc | Latency p50 (us) copy -> zc |
|---:|---:|---:|---:|---:|
| 64 B | 1.98 -> 2.59 | 5624 -> 4319 (-23%) | 30.6 -> 12.8 | 1525 -> 1477 |
| 128 B | 3.51 -> 4.47 | 5592 -> 4388 (-22%) | 37.4 -> 12.9 | 966 -> 880 |
| 512 B | 12.51 -> 16.55 | 5636 -> 4262 (-24%) | 70.8 -> 12.7 | 1038 -> 550 |
| 1024 B | 21.02 -> 32.18 | 6582 -> 4299 (-35%) | 84.6 -> 12.8 | 3366 -> 373 |

Reading the tables:

- With copies, cost grows with packet size: cache misses per packet rise from
  31 to 85, and 1024 B throughput drops to 2.52 Mpps. With zero copy, cycles
  and cache misses per packet are the same at every size, so throughput no
  longer depends on packet size. That is what removing the two copies should
  look like.
- Latency is the generator round trip under heavy overload (offered load is
  3x to 20x capacity), so queueing dominates it. It is lower with zero copy at
  every size.
- Both builds use the same CPU (about 5.0 busy-polling cores of 8); the gain
  is work done per cycle.
- Ordering: one out-of-order packet in one run per build (copy 128 B, zero
  copy 512 B) out of about 115 M; both builds behave alike.

## 8. Benchmark B: bidirectional cross-chain IPC (A2O + O2A)

The published campaign does not cover IPC, so this uses the repo's capacity
harness (`scripts/run_combined_capacity_test.sh`):

- both DUT ports driven at once by kernel pktgen, 4 threads per link, 20 s per
  run, 3 runs per size, builds interleaved;
- `AFXDP_CROSSCHAIN_MODE=bidir`: Port 0 -> native NF -> A2O -> ONVM `bridge`
  -> Port 1 TX, and Port 1 -> ONVM `simple_forward` -> O2A -> native NF ->
  Port 0 TX;
- manager on core 23, native NFs on 26 and 27, ONVM NFs on 30 and 31;
- irqbalance stopped and the two DUT queue-0 interrupts pinned (Port 0 -> core
  31, Port 1 -> core 26) for both builds, then irqbalance restarted. A first
  attempt with irqbalance running moved Port 1's interrupt onto the Port 0 RX
  core and cut every result about 3x; it is not used.

Handoff rate = handoffs enqueued per second, median of 3 runs (min-max):

| Frame | Build | Offered P0 / P1 (Mpps) | A2O handoffs (Mpps) | O2A handoffs (Mpps) | Valid runs |
|---:|---|---:|---:|---:|---:|
| 64 B | zero copy | 6.64 / 4.80 | **0.81** [0.75-0.81] | **1.85** [1.77-2.02] | 3/3 |
| 1024 B | zero copy | 5.87 / 5.32 | **0.77** [0.75-0.79] | **1.79** [1.46-2.02] | 3/3 |
| 64 B | copy design | same | - | - | **0/3** |
| 1024 B | copy design | same | - | - | **0/3** |

- **Zero copy:** about 2.6 M cross-chain handoffs per second at saturation.
  Every run passed on the first attempt with 0 copies, 0 import drops, 0
  kernel RX-ring overflows (`rx_ring_full` 0 on both ports), and a shutdown
  frame audit that accounts for all 65,536 frames. The load is well above
  capacity, so packets are dropped before the boundary: the A2O ring is full
  0.6-2.1 M times per run (the native NF drops what it cannot hand off), and
  Port 1 TX drops what it cannot send. These are overload drops of whole
  packets, not copies or ownership errors.
- **Copy design (commit `cc8b53a`):** every run failed the harness's
  frame-ownership check, on both attempts the script allows (12 of 12
  attempts). Port 0 reported 0.64-1.73 M `invalid_frame_returns` per run
  ("Slice A frame allocator overflow"): more Slice-A frames were freed than
  exist, so frames were freed twice. It also failed at a quarter of the load
  (1 pktgen thread per port, 3.5 M invalid returns) and passes only the
  low-rate (20 kpps) traffic gate. This was not debugged further, because zero
  copy replaced the whole frame-borrowing path where the double frees happen.
  At that lower load zero copy forwarded 1.33 Mpps O2A and 1.06 Mpps A2O, again
  with 0 frames lost.

So for bidirectional cross-chain traffic under load there is no valid
copy-design number to compare against: zero copy is the first version that
runs it correctly.

## 9. Problems found and fixed along the way

| Problem | Where it showed up | What was done |
|---|---|---|
| mlx5 RX-ring overflow delivers frames user space still owns | prototype NF-kill runs (CP3) | proved the cap rule; manager already refills only what it received; `_Static_assert` added |
| libxdp leaves cached ring indexes uninitialized | the old Phase 0 anomaly (CP2) | explained and reproduced; manager zeroes ring structs |
| An NF clone outliving its original crashes the NF | CP1 clone test | added to the NF contract (section 10) |
| Port 1 refill could permanently shrink its fill ring while NFs held many frames | phase 4 | Port 1 now refills by what came back, like Port 0 |
| O2A read an allocator that no longer exists in zero-copy mode (segfault in `bidir`) | phase 1 gates | switched to `afxdp_frames_available` |
| Test scripts sometimes read a half-written stats line (false failures) | traffic gate, capacity test | read only complete JSON lines |
| irqbalance moved Port 1's IRQ onto the Port 0 RX core (results ~3x lower) | benchmark B, first attempt | IRQs pinned identically for both builds, irqbalance restored afterwards |
| Copy design double-frees Slice-A frames under cross-chain load | benchmark B | not fixed: that code was removed by zero copy |
| `rte_pktmbuf_pool_create_extbuf` is experimental in DPDK 20.05 (warning with `-Werror`) | phase 1 build | `-DALLOW_EXPERIMENTAL_API` in the manager and test Makefiles |

## 10. Rules the zero-copy manager depends on

1. **Frames in the kernel never exceed the RX ring size** (refill only what
   came back; `AFXDP_FILL_RING_SIZE <= AFXDP_RX_RING_SIZE` is checked at
   build time).
2. **Ring structs passed to libxdp are zeroed.**
3. **Refuse, never copy:** an mbuf that is not exactly one UMEM frame's own
   mbuf is dropped and counted (`unsupported_mbuf`).
4. **NF contract:** a clone must not outlive its original; no multi-segment
   chains; refcnt 1; no re-attaching buffers. `simple_forward` and `bridge`
   follow it.
5. **NF death:** a restarted NF gets fresh rings (stock ONVM behavior); pool
   cache size 0, so a killed NF cannot strand frames in a per-lcore cache.
6. **Keep NIC interrupts off the worker cores** (irqbalance can move them
   back).

## 11. What these numbers do not show

- Benchmark A drives the ONVM path into overload; it measures the forwarding
  ceiling, not a zero-loss rate.
- Port 1's NIC interrupt core runs the kernel's AF_XDP RX and TX for that port
  and is saturated in both builds. That, not the manager, caps both designs
  near 4 Mpps on one queue.
- Native-only mode was not re-measured: it keeps its own allocator and was
  not changed.
- One NIC, driver and kernel combination (mlx5, 6.8.0-138), one queue per
  port.
- The mlx5 RX-overflow recycling is characterized and avoided here, not
  matched to a specific upstream kernel fix.

## 12. Evidence and how to rerun

| What | Where |
|---|---|
| Feasibility experiments (CP1-CP5) | `tests/zc_proof/checkpoints.md`, raw output in `tests/zc_proof/results/` |
| Benchmark A raw data (24 runs) and summary | `tests/zc_proof/results/benchmark/campaign-onvm-compat/` (`summary.json`, `run-log.txt`) |
| Benchmark B raw data, outcomes, frame audits | `tests/zc_proof/results/benchmark/ipc-bidir/` (`run-outcomes.txt`, `zero-copy-frame-audits.txt`, `run-log.txt`) |
| Benchmark driver scripts | `tests/zc_proof/bench/zc_ab_run.sh` (A), `tests/zc_proof/bench/zc_ipc_ab.sh` (B) |
| DUT cleanup after a crash | `tests/zc_proof/hw_cleanup.sh` |

To rerun on the DUT:

1. Make two checkouts: `~/zc_bench` at `be49d2e` or later (zero copy) and
   `~/zc_bench_base` at `cc8b53a` (copy design). Build each with
   `scripts/build_combined_release.sh` as the normal user. The driver scripts
   call the cleanup script as `~/zc_impl/tests/zc_proof/hw_cleanup.sh`, so
   either keep a checkout at `~/zc_impl` or change that path.
2. Benchmark A: run `tests/zc_proof/bench/zc_ab_run.sh`. It runs
   `bench/paper/run_point.py` with `BENCH_CAPACITY_MODE=1` and the published
   `single-queue-limit.env`, at the published offered rate for each size,
   alternating builds.
3. Benchmark B: stop irqbalance, pin the two DUT queue-0 interrupts (here
   IRQ 334 -> core 31, IRQ 337 -> core 26; the numbers differ per boot), then
   run `tests/zc_proof/bench/zc_ipc_ab.sh`. Restart irqbalance afterwards.
4. Both scripts call `hw_cleanup.sh` after every run: it stops stray manager
   and NF processes, detaches XDP and removes the harness's hugepage mounts.
   When done, check that no XDP program is attached, both ports are back to
   32 channels, hugepages are back to their original values, and irqbalance
   is running.

## Appendix: per-run values

Benchmark A, forwarded Mpps per run (r1 / r2 / r3):

| Frame | Copy design | Zero copy |
|---:|---|---|
| 64 B | 2.946 / 2.952 / 2.947 | 4.015 / 3.847 / 3.771 |
| 128 B | 2.962 / 2.963 / 2.955 | 3.776 / 3.810 / 3.740 |
| 512 B | 2.940 / 2.938 / 2.939 | 3.842 / 3.888 / 3.958 |
| 1024 B | 2.518 / 2.517 / 2.517 | 3.792 / 3.853 / 3.899 |

Benchmark B, zero copy, Mpps per run (A2O handoffs / O2A handoffs / Port 1
TX / Port 0 TX):

| Frame | r1 | r2 | r3 |
|---:|---|---|---|
| 64 B | 0.811 / 2.022 / 0.597 / 2.022 | 0.750 / 1.854 / 0.738 / 1.854 | 0.810 / 1.773 / 0.607 / 1.773 |
| 1024 B | 0.793 / 2.018 / 0.597 / 2.018 | 0.766 / 1.457 / 0.594 / 1.457 | 0.749 / 1.785 / 0.740 / 1.785 |

Benchmark B, copy design, `invalid_frame_returns` on Port 0 per run:

| Frame | r1 | r2 | r3 |
|---:|---|---|---|
| 64 B | 1,622,985 | 1,589,606 | 1,728,312 |
| 1024 B | 1,156,419 | 1,210,255 | 644,276 |
