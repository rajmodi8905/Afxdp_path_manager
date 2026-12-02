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
