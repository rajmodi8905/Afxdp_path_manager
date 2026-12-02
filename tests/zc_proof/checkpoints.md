# Zero-copy proof experiments: checkpoints

Question: can the AF_XDP <-> ONVM/DPDK boundary be made zero copy, as planned in
`ipc_zero_copy_final_plan.md`? These experiments are meant to answer that with
evidence before any manager code is changed. None of them modify the manager.

Each checkpoint below is committed and pushed when it is done. Raw output is in
`results/`.

## Setup (common to all checkpoints)

| Item | Value |
|---|---|
| Host | `amma`, kernel 6.8.0-138-generic, gcc 11.4.0 |
| NICs | mlx5_core, firmware 24.41.1000; DUT `enp129s0f0np0` (port 0), `enp129s0f1np1` (port 1); generators `enp193s0f0np0`, `enp193s0f1np1` |
| DPDK | 20.05 (repo submodule, `v20.05-1-g51e8337092`), legacy make, `-DALLOW_EXPERIMENTAL_API` in the test build only |
| libxdp / libbpf | 1.6.3 / 0.5.0 |
| Scale | Production values: 65536 frames x 4096 B = 256 MiB UMEM, two pools of 32768 mbufs (one per slice) |
| Memory | 1024 x 2 MiB hugepages on NUMA node 3 (reserved for the runs; node 3 was at 0 before and is restored to 0 after) |
| Cores | NUMA-3 cores 24-31 (same node as the DUT NICs) |

Sources (in this directory):

| File | Role |
|---|---|
| `zc_common.h` | Shared layout, frame ownership states, boundary guard (plan section 3.8) |
| `zc_nf.c` | Stand-in ONVM NF: separate binary, runs as a DPDK secondary process, stock mbuf APIs only |
| `zc_mech.c` | E1 (mechanism at scale, no NIC) and the guard and clone experiments |
| `zc_dp.c` | E2/E3 (NIC experiments), added in checkpoint 2 |
| `Makefile`, `app.mk`, `sync.sh` | Build on the DUT (`make RTE_SDK=$HOME/Afxdp_path_manager/dpdk`), copy sources to `~/zc_proof` on the DUT |

## Checkpoint 1: mechanism at full scale, across processes (E1) — PASS

Command (`results/e1_all.txt`):

```bash
sudo ZC_NF=$PWD/build/zc_nf/zc_nf ./build/zc_mech/zc_mech -l 24,25,26 --file-prefix=zcproof \
     --socket-mem=0,0,0,700 --no-pci -- all 20 100000
```

What was tested and what happened:

1. **Full-size setup.** A 256 MiB memzone on NUMA 3 and two pinned-extbuf pools of
   32768 mbufs each. Every one of the 65536 frames has exactly one mbuf, and each
   mbuf is in the pool of its own slice (bijection check over all frames). The
   mbuf headers cost 10 MiB per pool. Setup takes 0.02 s.
2. **Same address in the NF process.** The NF (a separate binary, started as a
   DPDK secondary) sees the UMEM at the same virtual address as the primary
   (`0x311d400000` in both).
3. **Stress across processes, 20 s.** Producer (lcore 25) allocates frames from
   both pools and stamps each packet in place. The NF process (lcore 31) checks
   every mbuf, writes a marker into the packet in place, and frees 10% of them
   itself (NF drop path). A consumer on a third lcore (26) frees the rest, so
   frames are freed by a different thread than the one that allocated them,
   which is what CQ reclaim on the other port will do. Mempool per-lcore caches
   are on (256).
   - 183,438,399 handoffs in 20 s (9.1 M per second through one NF).
   - The NF saw every mbuf as a pinned UMEM frame at the expected address with
     the producer's stamp: 0 bad shape, 0 bad stamp, 0 bad state, 0 bad address.
   - Every NF marker was visible to the primary: the two processes really
     share the packet bytes, nothing was copied.
   - 18,348,402 frames freed inside the NF all went back to their home pool.
   - Global ownership table: 0 illegal transitions (no frame ever had two owners).
   - After stopping: all 65536 frames FREE, pool A 32768/32768, pool B
     32768/32768, and a full drain saw every frame exactly once in its home pool.
4. **Boundary guard (plan section 3.8).** Each unsupported shape is caught:
   refcnt 2, the original of a live clone, the clone itself, a 2-segment chain,
   an ordinary non-UMEM mbuf, data running past the frame, `data_len != pkt_len`.
   A fresh mbuf, and one after the clone is freed, pass.
5. **In-frame header edits stay zero copy.** `prepend` (14 B), `adj`, `append`
   move the data pointer inside the same frame. Prepending more than the 256 B
   headroom fails with NULL. It does not silently reallocate or copy. The
   biggest packet that fits a frame is 3840 B (4096 - 256 headroom), so the
   current 1024 B limit is a manager choice, not a zero-copy limit.

### Clone experiment: one NF rule found (`results/e1_clone2.txt`)

- **clone1** (NF clones a packet and frees the clone before forwarding the
  original): safe. NF exits normally, all 64 frames come back guard-clean,
  audit clean.
- **clone2** (NF frees the original while a clone is still alive, then frees
  the clone): **the NF crashes with SIGSEGV** on the first packet, and the
  frames are lost. Reason: freeing the last reference calls
  `shinfo->free_cb`, a function pointer written by the primary process
  (`rte_pktmbuf_free_pinned_extmem` is at a different address in each PIE
  binary). This is a DPDK 20.05 property, not a bug in the plan.

**Consequence for the design:** NFs must not let a clone of a UMEM mbuf outlive
the original. `simple_forward` and `bridge` never clone (checked: the only mbuf
call in nflib's datapath is `rte_pktmbuf_free`), so the paper setup is not
affected. It goes in the NF contract.

### Checkpoint 1 verdict

The memory mechanism the plan depends on works at production scale, across
processes, with caches on and frees on foreign threads: no copies, no
double ownership, no leaks.

## Checkpoint 2: UMEM in DPDK memory on the real NICs, zero-copy bind, cross-slice TX (E2) — PASS

Program `zc_dp` (mode `xfwd`), runner `run_dp.sh`, wire checker `check_pcap.py`.
For each run, `run_dp.sh` sets both DUT ports to 1 combined channel (so queue 0
gets all traffic). Afterwards it restores 32 channels and checks no XDP program
is left. Traffic: kernel pktgen on the generator ports, 64 B wire frames, one
UDP flow per port.

Mode `xfwd`: every frame received on port 0 is transmitted on port 1 and vice
versa. So **every** packet is a Slice-A frame sent on the port-1 socket or a
Slice-B frame sent on the port-0 socket. This is the hardest case for the
shared-UMEM ownership rules (plan sections 3.3 and 3.7). The frame allocator is
the mbuf pool, as planned: fill rings are refilled with
`rte_pktmbuf_alloc_bulk(slice pool)`, and a completion frees the frame's
permanent mbuf to its home pool, whichever port sent it.

| Run | Socket order | Traffic | Result |
|---|---|---|---|
| `e2_xfwd_first0_exact` | port 0 first (manager order) | 1 M packets per port, ~0.4-0.5 Mpps | PASS: 1,996,137 TX submitted = completed; wire capture 20,000 + 20,000 packets all carry the in-place RX stamp, gen0 sees only Slice-B frames, gen1 only Slice-A frames |
| `e2_xfwd_first0_sat` | port 0 first | 20 s, max rate | PASS: 35,236,384 cross-slice TX, all completed exactly once; port 1 received 34.7 M at 1.74 Mpps with zero loss on the DUT |
| `e2_xfwd_first1_exact` | port 1 first (swapped) | 1 M per port | PASS, wire check as above |
| `e2_xfwd_first1_sat` | port 1 first | 20 s, max rate | PASS: 33,765,829 cross-slice TX, all completed exactly once |

What every passing run checks (in `zc_dp.log`):

- `xsk_umem__create` accepts the 256 MiB DPDK memzone; both sockets bind with
  `XDP_ZEROCOPY`, and the kernel reports `XDP_OPTIONS_ZEROCOPY` on both
  (driver-level zero copy, item 6).
- Every RX frame is one this port posted on its own fill ring, in its own slice.
- Every TX descriptor completed exactly once, on the socket that sent it, and
  the frame went back to its home pool.
- Identity: every transmitted packet left from the same UMEM address it was
  received at, with its stamp.
- Zero illegal ownership transitions in the global frame table. After
  quiesce, per-slice conservation is exact
  (pool + frames still posted = 32768 per slice). After teardown, a full
  drain sees every frame exactly once.

Packet accounting: every packet that reached the DUT PHY was redirected into
the socket and transmitted (`rx_packets_phy` = `rx_xsk_xdp_redirect` + a few
multicast). The ~0.2% of pktgen packets "missing" in the exact runs never left
the **generator** (its `tx_packets_phy` < its driver `tx_packets`), and the
generator's own RX drops (`rx_out_of_buffer`) explain why it counts fewer
returns. Neither is a DUT loss. Saturation is generator-limited: one pktgen
core reaches ~1.7 Mpps, and the other generator port is starved by receiving
the forwarded traffic. The DUT dropped nothing in those runs.

### Phase 0 anomaly (open item 7): explained and reproduced

Root cause: **libxdp 1.6.3 does not initialise all cached ring indexes.**
`xsk_create_umem_rings()` (xdp-tools `lib/libxdp/xsk.c:264-285`) sets
`fill->cached_cons` but leaves `fill->cached_prod`, `comp->cached_prod` and
`comp->cached_cons` untouched. A caller that passes `struct xsk_ring_prod` /
`struct xsk_ring_cons` that are not zeroed (stack variables, as the Phase 0
`xsk_gate.c` did with `ufq`/`ucq`) gets garbage indexes:

- the fill-ring producer jumps by ~10^9, so the kernel consumes stale ring
  slots (mostly address 0 = Slice-A frame 0...), and the socket that owns the
  UMEM rings receives into frames it never posted;
- the completion ring returns phantom completions.

Reproduction (`e2_anomaly_repro_first1_dirty`, `ZC_DIRTY_RINGS=1 ZC_FIRST=1`,
the structs filled with `0x41` before `xsk_umem__create`): port 1 (owner of the
UMEM rings) received **321 Slice-A frames it had never posted**, which is the
Phase 0 symptom, plus 394 M phantom completions (debug line: completion ring
`cached_cons` = 1094795841 = 0x41414141 + 256). With the structs zeroed, both
socket orders pass with zero violations (four runs above). My own first
runs hit this too, before the fix (stack-allocated `ufq`/`ucq`).

Manager status: safe. `afxdp_configure_umem()` and `afxdp_configure_socket()`
allocate the ring structs with `calloc` (`onvm_afxdp.c:1237`, `:1294`). Rule
for the implementation: ring structs passed to libxdp must be zeroed.

### Checkpoint 2 verdict

UMEM can live in DPDK hugepage memory. mlx5 runs true zero copy on both ports
over it at full scale. Frames of either slice can be transmitted on either
socket at line-rate-class load and completed exactly once, with the
mbuf-pool frame allocator. The swapped-order anomaly was a harness bug, not a
kernel or NIC limit.

## Checkpoint 3: the four zero-copy routes through a separate NF process, under load and NF crashes (E3) — PASS, with two required rules

Same program `zc_dp`, now with the stand-in NF (`zc_nf`, a separate binary
started as a DPDK secondary on lcore 27). The routes are exactly the plan's:

| Mode | Port 0 traffic | Port 1 traffic |
|---|---|---|
| `off` | RX -> native holder -> TX0 | RX -> frame's own mbuf -> NF -> TX1 |
| `a2o` | RX -> native -> **A2O** (frame's own mbuf) -> NF -> TX1 | RX -> NF -> TX1 |
| `o2a` | RX -> native -> TX0 | RX -> NF -> **O2A** (TX address from `buf_addr - umem + data_off`) -> native -> TX0 |
| `bidir` | RX -> A2O -> NF -> TX1 | RX -> NF -> O2A -> TX0 |

No mbuf is allocated at a boundary, no payload byte is copied, and no frame is
freed at a boundary. Per packet, the NF checks that it got the pinned mbuf of
the frame the stamp names, at the expected address, and writes a marker in
place. The transmitting worker checks that the TX address equals the RX
address and that the NF marker is in the bytes it is about to send.

### Exact runs (1 M packets per port, wire capture): all PASS

| Run | Internal checks | Wire check (generator captures, 20,000 packets each) |
|---|---|---|
| `e3_off_exact` | PASS; NF saw 1,000,000, bad 0 | gen0: stamped, no NF marker, Slice A only; gen1: stamped **and NF-marked**, Slice B only |
| `e3_a2o_exact` | PASS; 1,999,840 through the NF, all TX on port 1 | gen1: all stamped and NF-marked, frames from **both** slices (Slice A = A2O traffic); gen0: nothing, as expected |
| `e3_o2a_exact` | PASS | gen0: 16,392 NF-marked (O2A, Slice B) + 3,608 unmarked (native, Slice A); gen1: nothing, as expected |
| `e3_bidir_exact` | PASS | gen0: all NF-marked Slice-B frames (O2A); gen1: all NF-marked Slice-A frames (A2O) |

The wire check is the strongest copy-freedom evidence in this set: the bytes
on the wire carry a marker that the NF process wrote into the UMEM frame the
NIC received into, and the frames leave from the same UMEM address. A
copy anywhere in between could not produce that.

### Saturation (30 s, max generator rate): all PASS

| Run | Through the NF | Notes |
|---|---|---|
| `e3_bidir_sat` (NF drops 10%) | 50.4 M packets, 5.04 M freed inside the NF | 0 violations, exact completion, conservation exact |
| `e3_a2o_sat` | 94.9 M packets (3.2 Mpps aggregate, native -> A2O -> NF -> TX1) | 82.1 M of them entered on port 0 at 2.75 Mpps; zero DUT drops |
| `e3_o2a_sat` | 49.9 M packets via O2A | zero DUT drops |

These runs are generator-limited (no DUT drops), so they show correctness at
up to ~3.2 Mpps through one NF core, not the DUT's maximum.

### NF crash under load (`ZC_NF_WORK=2000` makes the NF hold a burst almost all the time)

- `e3_bidir_nfkill`: one SIGKILL at t=10 s, restart 1 s later: PASS.
- `e3_bidir_robust_run1..3` and `e3_bidir_kill_caponly_run1..2`: NF SIGKILLed
  **6 times per run** (30 kills in total) at 1.4-1.7 Mpps with 10% NF drops:
  all PASS. Per run, ~180 frames were held privately by the killed NFs (about
  30 per kill). The quiescent reclaim audit returned them, and after that every
  frame was back in its home pool exactly once.
- Also tried, as defensive measures from reading the DPDK code: discarding
  the dead NF's per-lcore mempool caches (shared memory that a kill can tear)
  and repairing half-done ring operations (head != tail on the NF's side of
  its rings). In 30 kills, ring repair never found anything to repair, and the
  runs pass without either measure (`caponly` runs). They stay
  as recommendations, not observed requirements.

### Finding: RX ring overflow on mlx5 zero copy recycles frames user space still owns (E4)

While running the kill tests, 3 of 5 early runs showed bursts of **double
delivery**: port 1 received a frame that was not on its fill ring (it was in
the NF, or already free). The NF saw packet bytes change under it.
Diagnostics (`results/_debug/dbg_dd1`): e.g. frame 60033, posted 74 times,
received 74 times, received **again 10 us later** with no repost. A run of
consecutive descriptors from the last ~10-90 us was replayed.

Correlation over all runs: this happens **if and only if** the XSK RX ring
overflowed (`xdp_statistics.rx_ring_full` > 0, mlx5 `rx_xsk_xdp_drop` > 0).
Trigger on this host: the DUT port-1 queue-0 interrupt is pinned to CPU 26,
the same core as the port-1 worker, and irqbalance is active, so NAPI work
sometimes starves the busy-polling worker long enough for the RX ring to fill.

Deterministic reproduction **without any NF or mbuf handoff** (plain `xfwd`,
RX ring 2048, worker stalled 10 ms every 2 s):

| Run | Frames outstanding in the kernel | Result |
|---|---|---|
| `e4_rxfull_xfwd_rx2048_nocap` | up to fill ring (8192) + driver | **FAIL**: `rx_xsk_xdp_drop` 18,688, frames received again 116-384 us after their first delivery (already freed), completion accounting broken |
| `e4_rxfull_xfwd_rx2048_cap1792` | capped at 1792 (< RX ring) | **PASS**: zero violations; the overload became clean NIC drops (`rx_out_of_buffer` 83,557) |

So this is an AF_XDP zero-copy problem on this mlx5 driver and kernel
(6.8.0-138), independent of the mbuf design. Zero copy makes it more visible,
because user space holds frames longer (while the NF works). The prototype hit
it because its refill topped the fill ring up from free ring space.

**Required rule (verified):** never give the kernel more frames than the RX
ring can hold: `posted - received <= RX ring size`. The robust
runs used a cap of 7680 for an 8192 RX ring. With it, every overload is a NIC
drop, never a recycled frame. Also keep NIC interrupts off the worker cores
(and stop irqbalance from moving them back).

**The current manager already follows this rule** (corrected after checking;
an earlier version of this file said it was exposed). Both refill paths only
replace frames that came back on the RX ring: `fill_refill_debt` in
`afxdp_refill_fill_ring` (Port 0) and `stock = rcvd` in `combined_dpdk_rx`
(Port 1). Each socket bootstraps `AFXDP_FILL_RING_SIZE` = 8192 frames, which
equals `AFXDP_RX_RING_SIZE`, so the kernel never holds more frames than the RX
ring can take. Evidence: the saturated manager runs in checkpoint 4 show kernel
`rx_ring_full` = 0 on both ports next to millions of NIC `rx_out_of_buffer`
drops. Because both sizes can be overridden at build time,
`onvm_afxdp_config.h` now has `_Static_assert(AFXDP_FILL_RING_SIZE <=
AFXDP_RX_RING_SIZE)`. A build with a 16384-entry fill ring fails on it, while
the release build, the `VALIDATION=1` build and the unit tests pass. The
zero-copy implementation must keep this received-only refill.

### Checkpoint 3 verdict

All four routes work zero copy end to end on the real NICs with a separate NF
process: identity on the wire, exact accounting, clean conservation. This
holds under load, under NF drops, and across 30 NF kills with reclaim.
Two rules are required, and both are cheap: the fill-ring cap (RX-overflow
recycling) and a reclaim audit after an NF dies.

## Checkpoint 4: real NF binaries on UMEM-style mbufs, and the copy audit (E5) — PASS

### Real `simple_forward` and `bridge` on pinned-extbuf mbufs (`results/e5_real_nfs/`)

`mgr_wrap/build_wrapped.sh` makes a throwaway copy of the repo (`git archive`,
the real checkout is not touched) and links the combined manager with
`-Wl,--wrap=rte_pktmbuf_pool_create` (`mgr_wrap/zc_pool_wrap.c`). In that build
the ONVM packet pool `MProc_pktmbuf_pool` becomes a **pinned-extbuf pool of
32767 mbufs whose 4 KiB buffers live in a DPDK memzone**: the same kind of mbuf
the zero-copy design hands to NFs. Everything else is stock: the manager,
nflib, and the `simple_forward` and `bridge` binaries. The repo's own harness
was run unchanged from the copy:

| Run | Result |
|---|---|
| `scripts/run_combined_traffic_gate.sh` | PASS: both chains, 20,014 packets through `simple_forward` -> `bridge`, all error/drop/ownership checks pass |
| `scripts/run_combined_capacity_test.sh`, 64 B and 1024 B, 15 s each, 4 pktgen threads per link | PASS: Port 1 (real NF chain) saturated at 1.944 Mpps (64 B) and 1.384 Mpps / 11.3 Gb/s (1024 B); earlier published numbers with stock mbufs were 1.742 and 1.351 Mpps |
| same, with `AFXDP_CAP_RESTART_SERVICE=2` (the real `bridge` is SIGKILLed and restarted under load) | PASS: manager alive, ownership counters unchanged, 1.529 Mpps on Port 1 including the outage |

So nflib, both example NFs and the manager's own free paths work on pinned
extbuf mbufs from a memzone, at saturation and across an NF restart (open
item 2). The packet still enters and leaves these mbufs through the
manager's existing two copies. What this run tests is the NF side of the
contract, not copy removal, which checkpoints 2-3 cover.

### Copy audit (open item 8)

1. **Source.** `zc_dp.c` and `zc_nf.c` contain no payload copy. The only
   `memcpy` calls on the datapath are the 6-byte MAC address writes at final
   egress.
2. **Binary.** The disassembled `zc_dp` worker loop has no `rep movs` and no
   wide vector stores. The `memcpy@plt` call sites in `zc_nf` are inside
   DPDK's inlined ring/mempool code.
3. **Runtime, independent of the code.** A uprobe on the libc `memcpy`
   implementation actually selected at runtime (IFUNC resolved with `dlsym`,
   checked first with a test program: 1000 calls -> 1000 hits), attached to
   both the datapath and NF processes for 5 s of bidirectional traffic (NF
   dropping 10%), test packets 60 B:
   - 8,165 calls in 5 s, against millions of packets per second, so nothing
     is per-packet;
   - **0 calls of packet size (60 B)**. Every datapath/NF call is a
     multiple of 8 bytes, and the call-graph sample puts all of them in
     `__rte_ring_do_enqueue` / `__rte_ring_do_dequeue`, i.e. copying arrays
     of mbuf pointers (`results/e5_memcpy_audit_*`). The only other sizes
     (1-14 B) come from `printf` in the monitor thread.
4. **Wire identity (checkpoint 3)**: the strongest evidence: transmitted
   bytes carry the NF's in-place marker and leave from the receive address.

DPDK's inlined `rte_memcpy` cannot be uprobed. It is covered by steps 1, 2
and 4: a payload copy would break the TX-address = RX-address check and the
wire marker check.

## Final verdict

**Yes: zero copy across the AF_XDP <-> ONVM/DPDK boundary works on this
system**, on all four routes. That means mlx5 ConnectX (firmware 24.41.1000),
kernel 6.8.0-138, libxdp 1.6.3, DPDK 20.05, stock ONVM NFs, 256 MiB UMEM. After
the NIC writes a packet into UMEM, its payload is never copied again in
user space; the bytes on the wire come from the same frame, modified in
place by the NF. Every open item from
`docs/zero-copy-ipc-architecture-and-verification.md` section 6 was tested:

| # | Open item | Outcome |
|---|---|---|
| 1 | Full scale | PASS at 65536 frames / 256 MiB and 2 x 32768 mbufs (CP1-CP3) |
| 2 | Real NF binaries | PASS: `simple_forward`, `bridge`, nflib on pinned-extbuf mbufs, including saturation and restart (CP4) |
| 3 | Unsupported packet shapes | Guards catch every one (CP1). Frames fit 3840 B, so the 1024 B limit is a manager choice |
| 4 | Other NFs | NF contract found: a clone must not outlive its original (the NF crashes otherwise, CP1); no chains, refcnt 1 |
| 5 | Races under load | PASS: global ownership table, 0 illegal transitions in all valid runs, exact per-slice conservation (CP1-CP3) |
| 6 | Kernel/driver zero copy | `XDP_OPTIONS_ZEROCOPY` reported on both sockets over the memzone UMEM (CP2) |
| 7 | Unexplained anomaly | Explained and reproduced: uninitialised libxdp ring structs in the Phase 0 harness (CP2). The manager is not affected |
| 8 | Missed copy sites | Runtime memcpy audit: 0 packet-sized copies (CP4) |
| 9 | Frame identity | PASS on all four routes, per packet and on the wire (CP3) |
| 10 | Failure paths | PASS: 30 NF SIGKILLs under load with reclaim, plus a real `bridge` restart (CP3, CP4) |
| 11 | Performance | Not measured as an A/B. The prototype moved up to 3.2 Mpps through one NF core with zero DUT drops (generator-limited), and the real NF chain on pinned mbufs matched earlier stock-mbuf numbers |

### Conditions the implementation must keep (the "guarantee" depends on them)

1. **Cap frames outstanding in the kernel at the XSK RX ring size**
   (`posted - received <= RX ring`). Without it, an RX-ring overflow on
   this mlx5 driver recycles frames that user space still owns (CP3, E4). The
   current manager already does this (refill only what was received, 8192
   bootstrap = 8192 RX ring), now enforced by a `_Static_assert` in
   `onvm_afxdp_config.h`. The zero-copy allocator must keep the same rule.
2. **Zero the `xsk_ring_prod`/`xsk_ring_cons` structs** passed to libxdp
   (the manager already `calloc`s them).
3. **Boundary guards** from plan section 3.8, as implemented in
   `zc_common.h:zc_guard`: reject, never copy.
4. **NF contract:** no clone that outlives the original, no multi-segment
   chains, refcnt 1, no re-attaching buffers. `simple_forward` and `bridge`
   comply.
5. **NF death:** run a reclaim audit (frames owned by the dead NF, and frames
   missing from both pools). Defensive and cheap: discard the dead NF's
   mempool caches and use fresh rings per NF instance, as stock ONVM does.
6. **One process per lcore id** on the frame pools (mempool caches are
   per-lcore shared memory).
7. **Keep NIC interrupts off the worker cores** (irqbalance moved the DUT
   port-1 interrupt onto a worker core here; that is what made the RX ring
   overflow).

### What this does not prove

- That the future manager code will be correct: the experiments prove the
  mechanism and the rules, using a standalone prototype with the plan's exact
  design. Phases 1-6 still need to be implemented and re-checked with the same
  tests.
- Throughput or latency gains: no copy-vs-zero-copy A/B was run.
- Other NICs, drivers, kernels, copy-mode AF_XDP, or multi-queue setups.
- The upstream kernel fix for the mlx5 RX-overflow recycling. It is
  characterised and avoided here, not matched to a specific kernel commit.

## Checkpoint 5: zero copy implemented in the manager and benchmarked

The experiments above were followed by the implementation itself, in six
phases, each tested on amma and committed separately (`0e71e57`, `6615740`,
`8845aae`, `ebe6ec7`, `18c4450`, `be49d2e`; bench audits `f3b7364`). The
conditions this file says the implementation must keep are all in place:
debt-bounded refill on both ports (frames held by the kernel never exceed the
RX ring), zeroed ring structs, the boundary guard (refuse, never copy), pool
cache size 0, fresh rings per restarted NF (already ONVM's behavior), and a
shutdown frame audit.

Benchmarks (full tables and method: `docs/zero-copy-implementation-results.md`):

- ONVM compatibility path, the repo's capacity campaign settings, 3 x 30 s per
  size, both builds interleaved: **+30% / +28% / +32% / +53%** forwarding at
  64 / 128 / 512 / 1024 B (3.85 Mpps flat vs 2.95-2.52 Mpps), 22-35% fewer
  cycles per packet, cache misses per packet flat at ~12.8 instead of rising
  with size (31 -> 85). All 24 runs passed the harness's correctness checks.
- Bidirectional cross-chain under saturation: zero copy sustains ~2.6 M
  handoffs/s with 0 frames lost in all runs; the copy design fails every run
  with Slice-A double frees.

Raw evidence: `results/benchmark/`.
