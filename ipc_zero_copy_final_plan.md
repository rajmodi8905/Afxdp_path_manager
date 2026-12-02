# Final plan: remove every payload copy from the AF_XDP <-> ONVM/DPDK boundary

Branch: `cross-chain-communication` @ 11c24dc. DPDK 20.05 (submodule), kernel 6.8, mlx5 (enp129s0f0np0 / enp129s0f1np1).
Status: **implemented** (phases 1-6, commits `0e71e57`..`be49d2e`), tested and benchmarked; see `docs/zero-copy-implementation-results.md`. Feasibility evidence: `tests/zc_proof/checkpoints.md`.
Supersedes: `ipc_manager_owned_umem_implementation_plan.md` (needs a custom NF adapter; dropped). Longer rationale and the Phase 0 evidence are in `ipc_zero_copy_extbuf_plan.md` on the `benchmarking` branch (commit cf57f4b, local only until pushed).

## 1. Scope and decisions

1. **Goal:** after a packet is admitted into UMEM by the NIC, its payload bytes are never copied again in userspace, on all four routes:
   `Port0 -> native -> TX0`, `Port1 -> ONVM NFs -> TX1`, `Port0 -> native -> A2O -> ONVM NFs -> TX1`, `Port1 -> ONVM NFs -> O2A -> native -> TX0`.
2. **All four copies are in scope** (user decision): A2O, O2A, and the Port 1 ingress and egress copies.
3. **Mechanism ("mbuf stacking", confirmed reading):** a direct mbuf whose data buffer is a UMEM frame, built as DPDK 20.05 *pinned external-buffer* mbufs. Indirect/clone/chain mbufs are rejected (section 4.3 of the guards).
4. **NFs stay unmodified stock ONVM secondary processes** (`simple_forward`, `bridge`).
5. Metadata copies (holder, mbuf header fields, ONVM meta) are allowed. Payload copies are not.

## 2. Verified baseline on this branch

| Copy | Location (this branch) |
|---|---|
| A2O frame -> mbuf | `onvm_crosschain_ipc.c:472` (`combined_copy_frame_to_mbuf`), in `crosschain_import_a2o` |
| O2A mbuf -> frame | `onvm_crosschain_ipc.c:553` (`combined_copy_mbuf_to_frame`), in `crosschain_export_o2a` |
| Port 1 RX frame -> mbuf | `onvm_combined_dpdk.c:159` |
| Port 1 TX mbuf -> frame | `onvm_combined_dpdk.c:281` |

Why an offset alone cannot work (verified here):
- UMEM is `MAP_PRIVATE|MAP_ANONYMOUS|MAP_HUGETLB` (`onvm_afxdp.c:648`), allocated before `rte_eal_init()` (`afxdp_preallocate_hugepages`, `onvm_afxdp.c:682`; called from `main.c` argument prep). Exec'd NF secondaries cannot see it.
- Frames come from a per-slice `rte_ring` (`umem_frame_ring`, `onvm_afxdp.c:1327`), with per-socket slice ownership checks in `onvm_afxdp_frames.c`.
- NFs use stock mbuf semantics (pool lookup by `PKTMBUF_POOL_NAME`, `rte_pktmbuf_free`).
- No frame has ever been transmitted on the other port's socket in the current design.

Not on this branch: the `handoff_copy_*` benchmark counters, `bench/`, and the audit scripts. They live on `benchmarking`. Reconcile by merging `benchmarking` into this branch (or porting the counters) before Phase 6. See section 8, item 1.

## 3. Feasibility already proven (Phase 0, run on this host)

| Gate | Result |
|---|---|
| G0.1 pinned-extbuf pool over a DPDK memzone, mbuf handed to a DPDK secondary: same VA, bijection, in-place edits visible, NF-side free returns the frame, no leak | PASS |
| G0.2 `xsk_umem__create` over a DPDK memzone; `XDP_ZEROCOPY` bind on both ports (second as shared-UMEM socket); RX lands in the memzone inside each port's own slice | PASS (port-0-first socket order = the manager's order) |
| G0.3 Slice-A frame transmitted on the port-1 socket and Slice-B frame on the port-0 socket, exact completion on the transmitting socket's CQ, `tx_invalid_descs=0`, frames captured on the generator | PASS |

Test code: `tests/zc_feasibility/` (`main.c`, `xsk_gate.c`, `Makefile`; compiled binaries are not tracked).

Carried-forward findings:
1. Never copy `struct xsk_ring_*`. One ring struct per ring, always.
2. Unexplained, must be understood before relying on it: with the socket order swapped (port 1 owning the UMEM-level fq/cq) one port-1 RX frame landed in the same Slice-A frame port 0 had just received into. Do not use that order. The frame-state table in Phase 1 must flag any double-owned frame.
3. Gates ran with 4096 frames (16 MiB). Full-size UMEM (65536 frames, 256 MiB) and 2 x 32768-mbuf pools are untested.

## 3a. Design

**3.1 UMEM from DPDK memory.** Reserve `AFXDP_UMEM_HUGEPAGE_ALIGNED` bytes with `rte_memzone_reserve_aligned("combined_umem", size, numa_node, RTE_MEMZONE_2MB, 2MB)` after `rte_eal_init()` and before NF launch; register it with `xsk_umem__create()` (`onvm_afxdp.c:1136`). Secondaries map it at the same VA, so `m->buf_addr` is valid in NFs with no NF changes. Remove the pre-EAL mmap path for combined mode (`onvm_afxdp.c:641-702`, call at `:3507`); raise `AFXDP_DPDK_SOCKET_MEM_MB` (`onvm_afxdp_config.h:272`, now 128) by UMEM + mbuf-header pools, and keep `AFXDP_HUGEPAGES_2M` in `config/paper-combined.env` consistent.

**3.2 Two pinned-extbuf pools (one per slice).** `rte_pktmbuf_pool_create_extbuf`, `n = 32768`, `data_room_size = 4096`, `priv_size = 0`, `buf_iova = RTE_BAD_IOVA`, `ext_mem` = that slice's byte range, `elt_size = 4096`. Pool B takes `PKTMBUF_POOL_NAME`; Pool A a new name. Needs `-DALLOW_EXPERIMENTAL_API` in the manager build only (no definition exists today). Build `frame_mbuf[frame_index]` once with `rte_mempool_obj_iter`; assert a bijection at startup; read-only afterwards.

**3.3 Frame allocator = mbuf pool.** `afxdp_alloc_umem_frames` -> `rte_pktmbuf_alloc_bulk(slice_pool)`; frame address = `buf_addr - umem_base`; free -> `rte_pktmbuf_free(frame_mbuf[idx])`. Behind a switch `AFXDP_FRAME_ALLOC={ring,mbuf}` so native-only baselines can be reproduced and compared. Small per-lcore cache on the pools (strand bound accounted in conservation). Frame state: add `AFXDP_FRAME_DPDK_OWNED`, remove `AFXDP_FRAME_MBUF_COPY_SOURCE`, and make `frame_validation[]` one global table indexed by `addr / AFXDP_FRAME_SIZE` (frames now cross sockets).

**3.4 A2O (zero copy).** At the configured native position, validate the holder frame, take `M = frame_mbuf[idx]`, set `data_off = addr - frame_base`, `data_len = pkt_len = len`, `nb_segs = 1`, `next = NULL`, `port`, ONVM meta (`NEXT`, `chain_index`, `CROSSCHAIN_DONE`); enqueue `M` on the A2O ring (ring entries become `struct rte_mbuf *`; `crosschain_desc` and `desc_pool` are removed). `crosschain_import_a2o` shrinks to validation + `combined_onvm_enqueue_service`. No mbuf alloc, no copy, no frame free. NF ring full -> `rte_pktmbuf_free(M)` returns the frame to Pool A (counted drop).

**3.5 O2A (zero copy).** In `combined_onvm_dequeue_egress` (`onvm_combined_control.c:567`), after guard checks, derive `addr = (buf_addr - umem_base) + data_off`, `len = data_len`; allocate only a native holder (metadata); state DPDK_OWNED -> NATIVE_NF; inject at the target stage. No Slice-A allocation, so `AFXDP_IPC_SLICE_A_FREE_RESERVE` gating is replaced by holder-pool and native-ring capacity checks. Cap the NF `tx_q` dequeue by that capacity so backpressure stays in the NF queue.

**3.6 Port 1 RX/TX (zero copy).** RX: `combined_dpdk_rx` binds each RX frame to `frame_mbuf[idx]`; debt-based fill refill on every loop pass (frames stay leased during NF processing). TX: `combined_dpdk_tx` submits the mbuf's own frame (address recomputed from `buf_addr` + `data_off` + validation), final MAC reflection in place, free on CQ completion.

**3.7 TX/CQ across sockets.** CQ completion arrives on the transmitting socket, whatever the frame's home slice. Replace the "belongs to this socket's slice" logic in `afxdp_complete_tx` (`onvm_afxdp.c:1445`) with global-table + `m->pool` home resolution.

**3.8 Boundary guards (counted `unsupported_mbuf` drops, never transmitted or crossed):** `nb_segs != 1`, `next != NULL`, `refcnt != 1`, indirect/cloned or non-pinned extbuf-attached mbuf, `m->pool` not one of the two pinned pools, `buf_addr` outside UMEM, `data_off + data_len > buf_len`, `data_len != pkt_len`, `len > COMBINED_MAX_PACKET_SIZE`. (Reason: attaching to an extbuf mbuf copies `shinfo`; the last free would call a `free_cb` pointer valid only in the primary.)

## 4. Call-site inventory to re-audit first (Phase 1 step 0)
Every site that touches frame allocation, ownership or the copy helpers must be listed and classified before any edit:
- `afxdp_alloc_umem_frame(s)` / `afxdp_free_umem_frame` / `umem_frame_ring` / slice-ownership checks: `onvm_afxdp.c` (about 25 sites), `onvm_afxdp_chain.c` (363, 375), `onvm_combined_dpdk.c` (143-304), `onvm_crosschain_ipc.c` (about 25 sites), headers `onvm_afxdp.h`, `onvm_afxdp_chain.h`, `onvm_afxdp_types.h`.
- mbuf alloc/free and pool references: `onvm_combined_dpdk.c`, `onvm_combined_control.c` (87, 530, 585, 594, 610-613), `onvm_crosschain_ipc.c`.
- Native-chain crossing hooks: `onvm_afxdp.c:1703`, `:3059` (`crosschain_export_a2o`), `:2032`, `:2036` (`crosschain_import_o2a`).
- `frame_validation` / slice byte ranges / `AFXDP_FRAME_MBUF_COPY_SOURCE`: `onvm_afxdp_frames.c`, `onvm_afxdp.c` (1189-1427, 3905-3946), `onvm_afxdp_types.h`.
Output of this step: a table of site, current behavior, replacement, and risk, committed with the plan.

## 5. Phases and exit gates

- **Phase 0:** done (section 3). Open: explain finding 2 (low priority, off the production order).
- **Phase 1, infrastructure:** step 0 inventory; memzone UMEM; two pinned pools; `frame_mbuf` table + bijection assert; global frame-state table with double-ownership detection; allocator switch. Exit: native-only run conserves frames, 65536-frame/256 MiB scale works, allocator A/B shows no meaningful native regression (threshold agreed before measuring).
- **Phase 2, A2O.** Exit: pointer-identity test A->O passes; no `combined_copy_*` call in the A2O path.
- **Phase 3, O2A.** Exit: identity passes O->A; the Slice-B frame TX'd on XSK0 reclaims to Pool B exactly once.
- **Phase 4, Port 1 RX/TX.** Exit: no copy in `combined_dpdk_rx/tx`; Port1 -> NFs -> Port1 preserves frame identity under saturation.
- **Phase 5, hardening:** NF crash/restart under load (the existing restart test must still pass), duplicate/stale handling, ring-full/drop paths, shutdown ordering, quiescent leak audit (drain the pool into a bitmap; the complement is leaked frames).
- **Phase 6, claims:** strict build that fails to link if `combined_copy_*` is referenced; remove the helpers from IPC and Port-1 paths; reconcile counters/audit/docs with the `benchmarking` branch.

Run hardware steps only on idle NICs and with the hugepage pool restored by the user; the feasibility runs already needed this.

## 6. Validation
- **Pointer identity:** native NF stamps a cookie; the ONVM NF asserts `m->buf_addr + m->data_off == umem_va + addr` and the cookie, mutates a byte; the manager sees it after O2A; the TX descriptor address equals the original. All four routes, separately and together.
- **Copy-freedom evidence, strongest first:** strict link-failure build; source grep for `memcpy|rte_memcpy|combined_copy` in the IPC and Port-1 paths; runtime counters (`copy_*` and `handoff_copy_*` equal 0, new `payload_copy_bytes_after_umem_admission`); the identity test.
- **Driver-level zero copy** is a separate statement: bind-time evidence per socket (zero-copy bind succeeded in G0.2), not a throughput claim.
- **Conservation per slice:** `free + fill + rx + native + rings + NF queues + TX/CQ + stranded in caches == 32768`, checked at idle and under load.
- **Mbuf-specific tests:** every guard in 3.8, NF free then manager realloc, ring-full drops return the frame, restart under load.
- Update `tests/combined_mbuf` and `tests/crosschain_ipc` accordingly.

## 7. Files expected to change
`onvm_afxdp.c`, `onvm_afxdp_frames.c`, `onvm_afxdp_types.h`, `onvm_afxdp_config.h`, `onvm_afxdp_chain.c/.h`, `onvm_combined_dpdk.c/.h`, `onvm_crosschain_ipc.c/.h`, `onvm_combined_control.c`, `onvm/onvm_mgr/main.c` and `Makefile`, `onvm_combined_copy.h` (removed from the datapath), `tests/combined_mbuf`, `tests/crosschain_ipc`, `onvm/onvm_mgr/afxdp/README.md` (it documents the two deliberate compatibility copies), `config/paper-combined.env`.

## 8. Risks and open items
1. **Branch reconciliation:** this branch lacks the 21 `benchmarking` commits (bench harness, counters, manager changes of about 740 lines in `onvm/onvm_mgr`). Implement here, then merge with `benchmarking`, or merge `benchmarking` first. Decide before Phase 1 to avoid conflicts in `onvm_afxdp.c` and `onvm_crosschain_ipc.c`.
2. Native-only paper numbers may shift with the allocator change (mitigated by the switch and an A/B gate).
3. NF crash can leak frames held privately by the NF until the quiescent audit runs.
4. Experimental DPDK API; fixed by the 20.05 submodule pin, state it in the artifact notes.
5. NFs can address all UMEM through the shared VA; this design targets cooperating stock NFs, not hostile ones.
6. Unexplained socket-order finding (section 3, finding 2).
7. Local commit cf57f4b on `benchmarking` is not yet pushed (GitHub credentials are not available in this environment).
