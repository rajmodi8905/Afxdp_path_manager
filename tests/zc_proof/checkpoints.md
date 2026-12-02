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
