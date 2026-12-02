# Zero-payload-copy AF_XDP <-> ONVM/DPDK IPC via pinned external-buffer mbufs

Status: proposed design. Nothing here is implemented or hardware-validated.
Basis: `benchmarking` branch @ c00ac66 (= `cross-chain-communication` @ 11c24dc + 20 bench commits), DPDK 20.05, kernel 6.8.
Supersedes the direction of `ipc_manager_owned_umem_implementation_plan.md` (memfd UMEM + custom NF adapter, no mbufs). Its frame-state, conservation and shutdown ideas are reused; its NF-adapter requirement is dropped.

## 0. Assumptions to confirm (flagged, not silently decided)

1. "mbuf stacking" is read as DPDK **external-buffer mbufs**: an `rte_mbuf` header whose `buf_addr` points at memory it does not own (here a UMEM frame). `rte_pktmbuf_pool_create_extbuf()` (pinned extbuf, present in DPDK 20.05 at `dpdk/lib/librte_mbuf/rte_mbuf.c:288`, marked experimental) is the recommended form. Indirect mbufs (`rte_pktmbuf_attach`/clone) are the sibling mechanism and are used only as a guard (section 6). **Confirm this is what the professor means.**
1b. **Update after professor clarification:** "stacking" means mbuf chaining (`m->next`) and direct/indirect mbufs (`rte_pktmbuf_attach/detach/clone`). Analysis against DPDK 20.05 (`rte_mbuf.h:1128-1178`):
   - A "direct" mbuf must own the buffer, so the UMEM-backed direct mbuf is still the pinned-extbuf mbuf of section 3.2. The pinned mbuf is the base layer of the stack; this plan keeps it.
   - Optional upper layer ("Option B"): an indirect header from a stock pool attached to the pinned mbuf. It keeps the NF-visible pool stock and ties the frame lifetime to a refcount. **Hazard:** when the target is an extbuf mbuf, `rte_pktmbuf_attach` does not use mbuf indirection; it copies `shinfo` and bumps the ext refcount. The last free then calls `shinfo->free_cb` (a function address from the primary) in whichever process frees last. An NF secondary freeing last would jump to an invalid address. `rte_mbuf_from_indirect()` also assumes the data sits right after the header, which is false for UMEM. Option B is therefore rejected unless the manager is guaranteed to be the last freer (it is not, NFs call `rte_pktmbuf_free`).
   - Chaining (`m->next`) cannot carry a packet in AF_XDP: TX needs one contiguous frame (no multi-buffer in this build), so multi-segment mbufs are rejected (section 4) or must be treated as unsupported. Frames are 4096 B and the max packet is 1024 B, so chaining is never needed for size.
   - Consequence: clone/attach inside an NF produces shared-extbuf mbufs. The section 4 guard (`refcnt != 1` / cloned / extbuf-attached non-pinned) must reject them at the manager boundary.
2. Stock ONVM NF binaries (`simple_forward`, `bridge`) stay unmodified DPDK secondary processes.
3. Metadata copies (descriptor, holder, mbuf header fields) are allowed. Only payload bytes must never be copied after the frame is first admitted into UMEM.

## 1. Verified current state (the two copies to remove)

| Copy | Location | What it does |
|---|---|---|
| A2O | `crosschain_import_a2o()` in `onvm/onvm_mgr/afxdp/onvm_crosschain_ipc.c:558-593` | `rte_pktmbuf_alloc` + `combined_copy_frame_to_mbuf`, then frees the Slice-A frame |
| O2A | `crosschain_export_o2a()` same file `:668-683` | `afxdp_alloc_umem_frame` (Slice A) + `combined_copy_mbuf_to_frame`, then frees the mbuf |
| Port 1 RX (not IPC, same root cause) | `combined_dpdk_rx()` `onvm_combined_dpdk.c:159` | frame -> standard mbuf copy |
| Port 1 TX (not IPC) | `combined_dpdk_tx()` `onvm_combined_dpdk.c:281` | mbuf -> Slice-B frame copy |

Why an offset alone is insufficient (all verified in code):
- UMEM is a private anonymous mapping: `afxdp_alloc_hugepage_buffer()` in `onvm_afxdp.c:733-741` (`MAP_PRIVATE|MAP_ANONYMOUS|MAP_HUGETLB`), created before `rte_eal_init()`. NF processes are forked/exec'd DPDK secondaries (`onvm_combined_control.c:374-415`) and cannot see it.
- NFs expect stock mbuf semantics: they look up `PKTMBUF_POOL_NAME` (`onvm_nflib.c:919`) and call `rte_pktmbuf_free` (`onvm_nflib.c:657`, `onvm_pkt_common.c:249,317`).
- Frames are allocated from a per-slice `rte_ring` of addresses (`onvm_afxdp.c:1437-1462`, `onvm_afxdp_frames.c:afxdp_alloc_umem_frames`), with per-socket slice checks (`afxdp_frame_belongs_to_slice`) and per-socket `frame_validation[]` indexed relative to the slice. O2A currently needs Slice-A free frames above `AFXDP_IPC_SLICE_A_FREE_RESERVE`, hence the "frame/descriptor/mbuf exhaustion" under pressure.
- Frames never cross sockets for TX today. Zero-copy IPC requires a Slice-A frame to be sent on XSK1 and a Slice-B frame on XSK0.

## 2. Core idea

Each UMEM frame gets exactly one permanent mbuf header (pinned external buffer). The frame and its mbuf are one allocatable unit. Crossing chains means handing the **same mbuf pointer** across; the payload never moves.

```
 native chain: holder{addr,len}   --A2O-->   mbuf M(F){buf_addr=UMEM+F, data_off, data_len}   --> NF rx_q
 NF tx_q --> mbuf M(F)  --O2A-->  holder{addr = (M->buf_addr - UMEM) + M->data_off, len}      --> native stage
```

## 3. Design

### 3.1 UMEM backing: DPDK hugepage memzone
- Reserve UMEM from the DPDK heap in the primary, after `rte_eal_init()` and before NF launch: `rte_memzone_reserve_aligned("combined_umem", AFXDP_UMEM_HUGEPAGE_ALIGNED, numa_node, RTE_MEMZONE_2MB, 2MB)`. Register that VA with `xsk_umem__create()` (same as today, new pointer).
- DPDK secondaries map primary hugepage memory at the same virtual address, so `m->buf_addr` is valid in NF processes with no NF-side code. Pool/ring memory already relies on this.
- Precedent: DPDK's own AF_XDP PMD registers mempool memory as UMEM. Still a Phase-0 gate on this kernel/mlx5 (section 5).
- Remove the pre-EAL `afxdp_preallocate_hugepages()` mmap for combined mode (keep legacy path for native-only builds behind the existing flag). Raise `AFXDP_DPDK_SOCKET_MEM_MB` (`onvm_afxdp_config.h:272`, currently 128) by the UMEM size plus mbuf-header pools; keep `AFXDP_HUGEPAGES_2M` in `config/paper-combined.env` consistent. Node 3 currently has 1012 free 2 MiB pages; do not change system hugepage counts without asking.
- Rejected alternative: memfd + `MAP_FIXED_NOREPLACE` at the primary's VA inside nflib. Needs NF-side changes and VA-collision handling; keep only as fallback if G0.1 fails.

### 3.2 Two pinned-extbuf mbuf pools (one per slice)
- Pool B (Slice B, 32768 frames) takes the name `PKTMBUF_POOL_NAME` so stock NF lookups succeed. Pool A (Slice A) uses a new name. Each: `n = 32768`, `data_room_size = AFXDP_FRAME_SIZE (4096)`, `priv_size = 0` (ONVM meta lives in `udata64`, `onvm_get_pkt_meta`), ext_mem = the slice's byte range with `elt_size = 4096`, `buf_iova = RTE_BAD_IOVA` (memzone IOVA is not guaranteed contiguous, and nothing DMAs through DPDK).
- The experimental API needs `-DALLOW_EXPERIMENTAL_API` in the manager build only (called in the primary only; secondaries just use mbufs). Check `onvm/onvm_mgr/Makefile`; no definition exists today.
- Pinned semantics verified in 20.05: `rte_pktmbuf_free` on a pinned mbuf keeps `buf_addr` and returns the header to its pool (`rte_pktmbuf_detach` returns early, `rte_mbuf.h:~1215`); `rte_pktmbuf_reset` preserves `EXT_ATTACHED_MBUF` (`rte_mbuf.h:872`). The `free_cb` stored in `shinfo` is DPDK's own function and runs only when an indirect mbuf detaches from a pinned one, so there is no cross-process function-pointer hazard (that hazard would exist with non-pinned `attach_extbuf` + a custom callback, which is why that variant is rejected).
- Build `frame_mbuf[frame_index]` once at init with `rte_mempool_obj_iter`, deriving the index from `buf_addr`. Assert it is a bijection (every frame exactly once). The table is read-only afterwards.

### 3.3 Frame allocator becomes the mbuf pool
- `afxdp_alloc_umem_frames()` -> `rte_pktmbuf_alloc_bulk(slice_pool)`; frame address = `m->buf_addr - umem_base`. `afxdp_free_umem_frame()` and CQ reclaim -> `rte_pktmbuf_free(frame_mbuf[idx])`.
- Why: NFs free mbufs straight into the home pool, the manager frees the same way, and `m->pool` records the immutable home slice. No separate "return to ring" path, no race between an NF freeing and the manager reclaiming.
- Implement behind `AFXDP_FRAME_ALLOC={ring,mbuf}` so the native-only paper baselines can still be reproduced with the old allocator and A/B compared. Default `mbuf` in combined mode.
- Per-lcore mempool caches can strand frames (up to ~1.5 x cache_size per NF lcore). Use a small cache (e.g. 32; manager threads are not EAL lcores and bypass it), and include the bound in the conservation check and in pool sizing.
- Frame state: add `AFXDP_FRAME_DPDK_OWNED` (in A2O/O2A rings or NF queues). NF frees are implicit returns to FREE, so the allocator accepts FREE or DPDK_OWNED -> ALLOCATED. Move `frame_validation[]` to a single global table indexed by `addr / AFXDP_FRAME_SIZE`, because frames now cross sockets.

### 3.4 A2O (native -> ONVM), zero copy
1. At the configured native position, validate the holder frame (slice A, state NATIVE_NF).
2. `M = frame_mbuf[idx]`; set `data_off = addr - frame_base` (0 or `XDP_PACKET_HEADROOM`), `data_len = pkt_len = len`, `nb_segs = 1`, `next = NULL`, `port`, and `onvm_pkt_meta {action NEXT, chain_index = target-1, flags CROSSCHAIN_DONE}`. Refcnt stays 1.
3. State NATIVE_NF -> IPC_A2O; enqueue `M` on the A2O ring (ring entries become `struct rte_mbuf *`; the 32-byte `crosschain_desc` and `desc_pool` go away). Free only the holder (metadata).
4. `crosschain_import_a2o()` shrinks to validation + `combined_onvm_enqueue_service()`. No `rte_pktmbuf_alloc`, no `combined_copy_*`, no frame free. State IPC_A2O -> DPDK_OWNED. If the NF ring is full, `rte_pktmbuf_free(M)` returns the frame to Pool A, counted as a drop (as today).

### 3.5 O2A (ONVM -> native), zero copy
1. `combined_onvm_dequeue_egress()` finds `crosschain_should_o2a()`. Validate `M` (section 6 guards), derive `addr = (M->buf_addr - umem_base) + M->data_off`, `len = M->data_len`.
2. Allocate only a native **holder** (metadata); set `holder.desc = {addr, len}`, meta `NEXT/CROSSCHAIN_DONE`; state DPDK_OWNED -> NATIVE_NF; inject at the target stage (`afxdp_native_inject_holders`).
3. No Slice-A allocation, so `AFXDP_IPC_SLICE_A_FREE_RESERVE` gating is replaced by holder-pool and native-ring capacity checks. Cap the NF `tx_q` dequeue by that capacity so back-pressure stays in the NF queue (today it dequeues first and then drops).
4. The frame keeps its Slice-B home. Final TX on XSK0 and CQ reclaim return it via `frame_mbuf[idx]->pool`.

### 3.6 TX/CQ across sockets
- TX descriptor address is always recomputed from the mbuf (`buf_addr`, `data_off`), never cached, so NF headroom changes are honored.
- CQ completion arrives on the socket that transmitted, whatever the frame's home slice. Replace the "belongs to this socket's slice" check in `afxdp_complete_tx`/reclaim with global-table + `m->pool` home resolution.
- Final MAC reflection at physical egress is unchanged (in place).

### 3.7 Port 1 ingress/egress (same mechanism, separate phase)
- RX: `combined_dpdk_rx()` binds the RX frame to `frame_mbuf[idx]` instead of copying; refill uses debt-based fill on every loop pass (frames stay leased during NF processing).
- TX: submit the egress mbuf's own frame; free it on CQ completion.
- This removes `copy_rx_*`/`copy_tx_*` from Port 1, which otherwise would remain as copy counters in the paper.

## 4. NF-side contract (no NF source changes)
Allowed: read/write payload, change `data_off`/`data_len` within `[0, buf_len]`, return via `tx_q` with any action, call `rte_pktmbuf_free` (frame returns to its home pool), allocate from Pool B (generator-style NFs get a UMEM frame).
Rejected at the manager boundary and counted as `unsupported_mbuf` drops (never TX'd or crossed): `nb_segs != 1`, `next != NULL`, `refcnt != 1`, indirect/cloned mbuf (`RTE_MBUF_CLONED` or `IND_ATTACHED_MBUF`), `m->pool` not one of the two pinned pools, `buf_addr` outside UMEM, `data_off + data_len > buf_len`, `data_len != pkt_len`, `len > COMBINED_MAX_PACKET_SIZE`.

## 5. Phases and exit gates (CPU-light; no downloads)

**Phase 0: feasibility, before touching production code** (small standalone program under `tests/zc_feasibility/`, plus a short hardware run you approve)
- G0.1 (no NIC): primary reserves memzone, builds pinned pool, hands an mbuf to a secondary process through a ring; secondary writes the payload; primary sees it; secondary `rte_pktmbuf_free`s; primary re-allocs and gets the same frame; bijection holds; buf_addr equal in both processes.
- G0.2 (NIC): `xsk_umem__create` over the memzone succeeds and binds both XSKs in zero-copy mode on mlx5 (enp129s0f0np0 / enp129s0f1np1); RX works.
- G0.3 (NIC): a Slice-A frame transmits on XSK1 and a Slice-B frame on XSK0, with exact CQ completion. **If this fails there is no zero-copy fallback; stop and re-plan the topology rather than silently copying.**

**Phase 1: infrastructure.** Memzone UMEM, two pinned pools, `frame_mbuf` table, global frame-state table, allocator switch (`ring|mbuf`). Exit: native-only run conserves frames; allocator A/B shows no meaningful native regression (threshold agreed before measuring).

**Phase 2: A2O zero copy.** Exit: pointer-identity test (below) passes A->O; `a2o_*` copy counters stay 0.

**Phase 3: O2A zero copy.** Exit: identity passes O->A; Slice-B frame TX'd on XSK0 reclaims to Pool B exactly once.

**Phase 4: Port 1 RX/TX copy removal.** Exit: `copy_rx_*`/`copy_tx_*` are 0; Port1 -> NFs -> Port1 preserves frame identity under saturation.

**Phase 5: hardening.** NF crash/restart (existing restart-under-load test must still pass), duplicate/stale handling, drop/ring-full paths, shutdown ordering, and a quiescent leak audit: after NF death, frames held privately by that NF are not in any ring or pool; at quiescence drain the pool into a bitmap and free the complement. Bounded leak per crash (<= NF burst) is accepted until the audit runs.

**Phase 6: claims and cleanup.** Remove `combined_copy_*` from the IPC and Port-1 paths, update counters/audit/docs (section 7).

## 6. Validation

Pointer-identity test (the key proof, not payload equality): a native NF stamps a unique cookie into the frame; the ONVM NF asserts `m->buf_addr + m->data_off == UMEM_VA + addr` and the same cookie; it mutates a byte; the manager sees that byte after O2A; egress TX descriptor address equals the original. All four routes, also both directions together:
`Port0 -> native -> TX0`, `Port1 -> NFs -> TX1`, `Port0 -> native -> A2O -> NFs -> TX1`, `Port1 -> NFs -> O2A -> native -> TX0`.

Copy-freedom evidence, in order of strength: (1) strict build where `combined_copy_*` is excluded so any remaining call fails to link; (2) source audit grep for `memcpy|rte_memcpy|combined_copy` in the IPC and Port-1 paths; (3) runtime counters `handoff_copy_packets/bytes == 0`, `handoff_zero_copy_packets == handoffs`, plus a new `payload_copy_bytes_after_umem_admission`; (4) identity test above. State separately that kernel/driver TX zero-copy is a different claim and must be verified per socket (bind flags), since AF_XDP copy-mode TX would still copy in the kernel.

Mbuf-specific tests: reject cases in section 4, NF free then manager re-alloc, ring-full drops return the frame, conservation (`free + fill + rx + native + rings + NF queues + TX/CQ + stranded-in-cache == 32768` per slice) at idle and under load, A/B allocator regression, restart under load.

## 7. Files expected to change (to be re-audited by grep of every alloc/free/`belongs_to_slice`/`umem_frame_ring` call site before editing)
`onvm_afxdp.c` (UMEM creation, ring init at ~1437, CQ), `onvm_afxdp_frames.c` (alloc/free/slice checks/validation), `onvm_afxdp_types.h` (states, pool and table fields), `onvm_afxdp_config.h` (socket-mem, cache size), `onvm_afxdp_chain.c` (holder/drain paths), `onvm_combined_dpdk.c/.h` (pools, Port-1 RX/TX), `onvm_crosschain_ipc.c/.h` (mbuf-pointer rings, no desc pool, no copies), `onvm_combined_control.c` (egress/O2A back-pressure), `onvm/onvm_mgr/main.c` and `Makefile` (EAL memory sizing, experimental API), `tests/crosschain_ipc`, `tests/combined_mbuf`, `bench/manager/crosschain/audit.py` and its test (they read the `handoff_copy_*`, `a2o_desc_exhausted`, `o2a_frame_exhausted` counters; keep those names, report 0 or deprecated), `docs/combined-claim-ledger.md` and `onvm/onvm_mgr/afxdp/README.md` (currently documents "two deliberate compatibility copies").

## 8. Risks and open questions
1. Cross-slice TX and UMEM-over-DPDK-memory on mlx5 are unproven here (G0.2/G0.3).
2. Moving the native allocator to the mbuf pool can change native-only numbers already in the paper; hence the `ring|mbuf` switch and A/B gate.
3. Frame loss on NF crash (section 5, Phase 5).
4. Experimental DPDK API (`rte_pktmbuf_pool_create_extbuf`); pinned to the repo's DPDK 20.05 submodule, so acceptable, but state it in the paper's artifact notes.
5. The manager-only-isolation goal of the older plan is not met: NFs see all UMEM through the same VA. This design targets cooperating stock NFs.
6. Branch choice: work needs a branch off `benchmarking` (it contains `cross-chain-communication` plus the bench harness). The working tree has uncommitted changes, so nothing has been switched or stashed.

## 9. Phase 0 results (run 2026-12-01/02 on this host; tests in `tests/zc_feasibility/`)

| Gate | Result | Evidence |
|---|---|---|
| G0.1 pinned-extbuf pool over DPDK memzone, shared with a secondary process | PASS | same VA in both processes; 1024 mbufs <-> 1024 frames bijection; in-place mutation by the secondary visible to the primary; secondary-freed frames returned to the pool with pinned buffers intact; no leak (`main.c`) |
| G0.2 UMEM over DPDK memzone, zero-copy bind on both DUT ports, RX into that memory | PASS | `xsk_umem__create` ok on the memzone; `XDP_ZEROCOPY` bind ok on enp129s0f0np0 and, as shared-UMEM socket, enp129s0f1np1; generator frames arrived at addresses inside each port's own slice (`xsk_gate.c`, `ZC_FIRST=0`, which is the manager's socket order) |
| G0.3 cross-slice TX with completion | PASS | Slice-A frame sent on the port-1 socket and Slice-B frame on the port-0 socket, each completed on the transmitting socket's CQ with the exact address, `tx_invalid_descs=0`, and the frame was captured on the generator side; home-slice controls also pass |

Findings that change the implementation:
1. **Never copy `struct xsk_ring_*`.** An early test copied the umem's cq struct after socket creation and read zeroed completions on port 0. Using the umem's own ring structs (as `onvm_afxdp.c` does with `umem->cq`) fixed it. Keep one ring struct per ring in Phase 1.
2. **Open item, not explained:** with the socket order swapped (`ZC_FIRST=1`, port 1 owning the UMEM-level fq/cq) one RX frame on port 1 arrived at address 0x100, the same slice-A frame port 0 had just received into. The production order (port 0 first) did not show this, so it does not block Phase 1, but Phase 1's global frame-state table must detect any double-owned frame and the swapped order must not be used until explained.
3. Zero-copy bind succeeded on both ports, so driver-level zero-copy TX/RX is available on this NIC/kernel combination. State it as bind-time evidence, not as a throughput claim.
4. The gate ran with 4096 frames (16 MiB). Full-size UMEM (65536 frames, 256 MiB) and the two 32768-mbuf pools are not yet exercised.
