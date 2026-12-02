# Zero-copy AF_XDP <-> ONVM/DPDK: implementation and benchmark results

Branch `cross-chain-communication`. Design: `ipc_zero_copy_final_plan.md`;
feasibility evidence: `tests/zc_proof/checkpoints.md`. This page records what
was implemented, how each phase was tested, and the before/after benchmarks.

## 1. What changed

After the NIC writes a packet into UMEM, no payload byte is copied again in
user space, on every route of the combined manager:

| Route | Before (copy design) | After (zero copy) |
|---|---|---|
| Port 1 RX -> ONVM NFs | frame copied into a heap mbuf | the frame's own pinned mbuf |
| ONVM NFs -> Port 1 TX | mbuf copied into a new Slice-B frame | the mbuf's own frame is transmitted |
| A2O (native -> ONVM) | frame copied into a heap mbuf | the frame's own pinned mbuf |
| O2A (ONVM -> native) | mbuf copied into a borrowed Slice-A frame | the mbuf's frame becomes the native holder |

How: the UMEM is a DPDK memzone (ONVM secondaries see it at the same
address); each slice's frame allocator is a pinned-external-buffer mbuf pool
with one permanent mbuf per frame (Slice B's pool is the ONVM packet pool);
sockets route foreign-slice frames to their home pool; a guard refuses any
mbuf that is not exactly one UMEM frame's own mbuf (counted
`unsupported_mbuf`, never copied). The copy helpers were deleted and a strict
check in the release build rejects their return. Native-only mode keeps its
original allocator.

| Commit | Phase |
|---|---|
| `0e71e57` | 1: UMEM memzone, pinned-mbuf frame allocator, peer routing |
| `6615740` | 2: zero-copy A2O |
| `8845aae` | 3: zero-copy O2A, zero-copy guard |
| `ebe6ec7` | 4: zero-copy Port 1 RX/TX, debt-bounded Port-1 refill, Pool B = ONVM pool |
| `18c4450` | 5: shutdown frame audit, NF SIGKILL restart testing |
| `be49d2e` | 6: copy paths and helpers removed, strict check, docs |
| `f3b7364` | bench audits updated to the zero-copy contract |

## 2. Verification per phase (amma, mlx5, kernel 6.8)

Every phase ran: release build with unit tests, validation build (ownership
state machine on every frame transition), traffic gates and saturation tests
on the NICs. Final state:

- Unit tests: AF_XDP helpers, frame allocator (zero-copy pools, peer routing,
  NF-side free, duplicate/foreign returns), cross-chain IPC (A2O/O2A identity:
  same mbuf, same address, no copy counters; guard refuses refcnt 2, live
  clones, chains, length mismatches, heap mbufs), all 103 bench tests.
- Validation-build gates off / a2o / o2a / bidir: pass, 0 illegal frame
  transitions, 0 duplicate returns, 0 unsupported mbufs, copy deltas 0.
- Release saturation, bidirectional cross-chain: 66.4 M zero-copy handoffs in
  30 s of traffic, `handoff_copy_packets` 0.
- NF restarts under saturation: 3 x SIGTERM, 3 x SIGKILL of the real `bridge`
  NF; the manager survives and every run's shutdown `frame_audit` accounts for
  all 65,536 frames (0 lost).

## 3. Benchmark A: ONVM compatibility path (the repo's capacity campaign)

Same harness, generator and settings as the published campaign
(`bench/published/capacity-2026-12-01`): variant
`combined_manager_onvm_only` (Port 1 -> stock `simple_forward` -> stock
`bridge` -> Port 1), custom sequenced DPDK generator with 11 queues and 56
flows, `single-queue-limit.env`, 30 s measured after 5 s warmup, 3 runs per
size, PAUSE disabled, IRQ/steering/restoration enforced by the harness. Both
builds were run back to back, interleaved per run, at the published campaign's
offered rate for each size (far above capacity, so the result is the forwarding
ceiling under overload). Copy design = commit `cc8b53a`; zero copy =
`be49d2e`. All 24 runs passed the harness's correctness, generator-rate and
cleanup checks.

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

Reading the table:

- The copy design's cost grows with packet size (cache misses per packet rise
  from 31 to 85, and 1024 B throughput drops to 2.52 Mpps); zero copy is flat:
  about 12.8 misses and 4300 cycles per packet at every size, so throughput no
  longer depends on packet size. That is the signature of the two copies being
  gone.
- Latency is generator round-trip under heavy overload (offered load is 3x to
  20x capacity), so it is dominated by queueing; it is lower with zero copy at
  every size.
- CPU budget used is the same (about 5.0 busy-polling cores of the 8); the
  gain is per-cycle efficiency.
- Ordering: one out-of-order packet in one run per build (copy 128 B, zero
  copy 512 B) out of about 115 M; both builds behave alike.

## 4. Benchmark B: cross-chain IPC (bidirectional A2O + O2A)

The published campaign excludes direct IPC, so this uses the repo's capacity
harness (`scripts/run_combined_capacity_test.sh`): both ports driven at once
by kernel pktgen (4 threads per link), `AFXDP_CROSSCHAIN_MODE=bidir` (Port 0
-> native NF -> A2O -> ONVM `bridge` -> Port 1 TX; Port 1 -> ONVM
`simple_forward` -> O2A -> native NF -> Port 0 TX), two native NFs (cores
26, 27), ONVM NFs on 30, 31, manager on 23, 20 s per run, 3 runs per size,
builds interleaved. irqbalance was stopped and the two DUT queue-0 interrupts
pinned (Port 0 -> core 31, Port 1 -> core 26) for both builds, then
irqbalance was restarted. (A first attempt with irqbalance running moved Port
1's interrupt onto the Port 0 RX core and cut every result by about 3x; it is
not used.) Evidence: `tests/zc_proof/results/benchmark/ipc-bidir/`.

| Frame | Build | Offered P0 / P1 (Mpps) | A2O handoffs (Mpps) | O2A handoffs (Mpps) | Valid runs |
|---:|---|---:|---:|---:|---:|
| 64 B | zero copy | 6.64 / 4.80 | **0.81** [0.75-0.81] | **1.85** [1.77-2.02] | 3/3 |
| 1024 B | zero copy | 5.87 / 5.32 | **0.77** [0.75-0.79] | **1.79** [1.46-2.02] | 3/3 |
| 64 B | copy design | same harness | - | - | **0/3** |
| 1024 B | copy design | same harness | - | - | **0/3** |

- **Zero copy:** about 2.6 M cross-chain handoffs per second at saturation, 0
  copies, 0 boundary drops, 0 kernel RX-ring overflows, and every run's
  shutdown frame audit accounts for all 65,536 frames.
- **Copy design (commit `cc8b53a`):** every run failed the harness's
  frame-ownership check: Port 0 reported 0.64 M - 1.73 M
  `invalid_frame_returns` per run ("Slice A frame allocator overflow"), i.e.
  more Slice-A frames were freed than exist (double frees). It also failed at
  a quarter of the load (1 pktgen thread per port, 3.5 M invalid returns). It
  passes only the low-rate (20 kpps) traffic gate. This was not debugged
  further: zero copy replaced the whole O2A/A2O frame-borrowing path where
  the duplicate frees occur. At that lower load zero copy forwarded 1.34 Mpps
  O2A (Port 0 TX) and 1.05 Mpps A2O (Port 1 TX), again with 0 frames lost.

So for bidirectional cross-chain traffic under load there is no valid
copy-design throughput to compare: zero copy is the first version that runs
it correctly, at about 2.6 M handoffs/s.

## 5. Summary

| Path | Copy design | Zero copy |
|---|---|---|
| ONVM compatibility (Port 1, 2 stock NFs), 64 B | 2.95 Mpps | **3.85 Mpps (+30%)** |
| ONVM compatibility, 1024 B | 2.52 Mpps | **3.85 Mpps (+53%)** |
| CPU cycles per packet (all sizes) | 5590-6580 | **4260-4390** |
| Cache misses per packet | 31 (64 B) to 85 (1024 B) | **~12.8 at every size** |
| Bidirectional cross-chain at saturation | fails ownership check (double frees) | **~2.6 M handoffs/s, 0 frames lost** |
| Payload copies after UMEM admission | 2 per Port-1 packet, 1 per crossing | **0** |

## 6. What these numbers do not show

- Benchmark A drives the ONVM path into overload; it measures the forwarding
  ceiling, not a zero-loss rate.
- Port 1's NIC interrupt core runs the kernel's AF_XDP RX and TX for that port
  and is saturated in both builds; that, not the manager, caps both designs
  near 4 Mpps on one queue.
- Native-only mode is unchanged by design (it keeps its own allocator), so it
  was not re-measured.
- One NIC/driver/kernel combination (mlx5, 6.8.0-138).
