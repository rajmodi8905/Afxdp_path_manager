# IPC implementation plan: manager-owned UMEM and borrowed packet views

Status: proposed design, not implemented or validated on hardware.

This plan replaces the DPDK memzone/pinned-pool proposal. It applies to the combined manager, its native chain, its ONVM NF child processes, and the IPC crossings between those chains. Benchmarking modules are outside scope.

## 1. Contract

The combined manager exclusively creates, sizes, registers, allocates from, recycles, and destroys the packet-data region. NFs receive temporary access to packet bytes and return processing results. They never allocate or free UMEM frames, operate AF_XDP rings, or decide when storage can be reused.

The copy boundary is physical ingress or an optional upstream normalization step. Once a packet resides in a UMEM frame, it stays in that frame through native processing, NF processes, IPC, and physical TX. Metadata can be copied and rewritten freely.

No DPDK memzone, DPDK packet mempool, or DPDK external-buffer pool backs UMEM. DPDK ring primitives can still be used between manager threads; this gives NFs no allocator access.

The proposed fast path performs no per-packet heap allocation, mapping, descriptor-pool checkout, mbuf-pool checkout, or holder-pool checkout. Bounded queue operations and manager frame recycling remain necessary.

Assumption: NFs are cooperating programs allowed to inspect and, when required, modify packet bytes. Exclusive manager control of allocation/lifecycle is distinct from enforcing byte-level isolation against hostile NF code. Section 12 states the protection boundary precisely.

## 2. What must change in the current code

The current anonymous private hugepage UMEM in `afxdp_alloc_hugepage_buffer()` cannot serve as shared packet storage for NFs after `execv()`. Sharing an offset alone will not make its pages available in the child.

`combined_dpdk_rx()` currently copies a Slice-B frame into an allocated mbuf, while `combined_dpdk_tx()` copies it back. Both must be replaced.

`crosschain_import_a2o()` currently allocates an mbuf and copies into it. `crosschain_export_o2a()` allocates a Slice-A frame and copies into it. These become metadata/ownership transitions on the original frame.

The existing `onvm_nflib_lookup_shared_structs()` requires `PKTMBUF_POOL_NAME` and shared ONVM registry/control memzones. `onvm_nflib_return_pkt_bulk()`, `onvm_pkt_enqueue_tx_thread()`, and other failure paths call `rte_pktmbuf_free()`. Preserving the full stock NF runtime would therefore conflict with manager-only memory management.

Use a combined-mode NF runtime adapter and rebuild the NF programs against it. Keep packet-handler logic where its operations are compatible; do not promise unchanged NF binaries.

The NFs remain separate supervised secondary processes in the architectural sense. The strict variant does not retain the stock `--proc-type=secondary` attachment to the manager's complete DPDK EAL shared state. Replace that launch/initialization path with the combined adapter. DPDK header/parser helpers may still be used where they do not require EAL-owned pools. Retaining a literal EAL secondary process would require a separately reviewed metadata-sharing contract and would not, by itself, provide exclusive manager control over that shared metadata.

## 3. Architecture

```text
                     Combined manager
       creates/owns UMEM + frame table + free lists + XSKs
                              |
             manager gives an NF a processing lease
                              |
                 descriptor {frame handle, offset, length}
                              v
          NF process: payload mapping + private packet metadata
              reads/writes original UMEM packet in place
                              |
            result {same handle, action, optional length/offset}
                              v
        manager validates -> routes/crosses/transmits/recycles
```

A mapping in an NF is a view of the manager's existing backing pages. Mapping them does not copy payload data or create a second packet-data pool.

## 4. Manager-created shareable UMEM

Replace `MAP_PRIVATE | MAP_ANONYMOUS` with a manager-created hugepage memfd and `MAP_SHARED`:

```c
memfd_create("combined_umem",
             MFD_CLOEXEC | MFD_ALLOW_SEALING |
             MFD_HUGETLB | MFD_HUGE_2MB);
```

The manager sizes the file once to the hugepage-aligned UMEM size, binds/touches its pages on the selected NUMA node, maps it, and registers that mapping with `xsk_umem__create()`.

Hugepage memfds and descriptor sharing are supported by Linux; the exact target driver/UMEM combination still needs a bring-up test. [Linux memfd documentation](https://man7.org/linux/man-pages/man2/memfd_create.2.html).

Before providing access to NFs, apply `F_SEAL_GROW | F_SEAL_SHRINK | F_SEAL_SEAL`. These fix the backing size and prevent a recipient from adding seals. Do not apply `F_SEAL_WRITE`: mutable NFs require shared writable mappings. Do not use `F_SEAL_FUTURE_WRITE` for a mutable/restartable NF population, since it blocks future writable mappings. [Linux sealing documentation](https://man7.org/linux/man-pages/man2/F_GET_SEALS.2const.html).

The manager launches an NF with only a bootstrap Unix socket available across `exec`. During initialization, it passes the payload and transport descriptors over that socket. The adapter maps them once and closes the received payload descriptor before invoking user packet handlers. The manager keeps its backing descriptor and authoritative state.

The NF can map the payload at a different virtual address. Every interprocess descriptor contains offsets and handles, never a manager pointer:

```text
manager packet pointer = manager_umem_base + frame_offset + data_offset
NF packet pointer      = nf_umem_base      + frame_offset + data_offset
```

Do not call `rte_extmem_register()`, `rte_extmem_attach()`, or memzone reserve for this packet backing. The manager's AF_XDP registration is the relevant registration.

Pre-EAL hugepage reservation can remain in the manager, as it is today. DPDK EAL continues to account only for manager metadata/rings rather than acquiring the UMEM backing itself.

## 5. Private authoritative frame records

Allocate one record and one native holder per frame at manager initialization. Keep the records, free lists, state table, and lease lists entirely out of NF mappings.

Each record contains:

- frame index, base offset, and immutable home slice;
- packet data offset and length;
- packet lifetime generation;
- current processing lease identifier and NF process incarnation;
- current execution state and expected TX socket;
- source/target chain position and crossing count;
- persistent native holder.

Use 64-bit generations/lease identifiers and fail or quiesce on wrap rather than allowing an old token to become valid again.

The manager can resolve a frame in O(1) from its index. An NF result never supplies an authoritative frame base or free-list pointer.

The original A/B split can remain as immutable home allocation pools for RX reserves. Execution may move through either runtime and TX socket. CQ reclamation returns the frame to its home allocator, independent of the socket that completed TX.

## 6. Packet descriptor and result ABI

Version the combined NF protocol independently of the stock ONVM shared-pointer ABI.

Suggested input fields:

```text
protocol_version
frame_index
packet_generation
lease_id
nf_incarnation
frame_offset
data_offset
packet_length
ingress_port
chain_position
allowed_operations
```

Suggested result fields:

```text
frame_index
packet_generation
lease_id
nf_incarnation
action
requested_destination
data_offset
packet_length
NF-specific metadata
```

The manager validates the frame is currently leased to that NF incarnation, all identifiers match, and requested metadata stays within the frame and routing policy. A DROP result is a request for the manager to release the frame; it does not release storage by itself.

A repeated, stale, foreign-frame, or wrong-NF result must never release a frame currently used by another owner. Keep any ambiguous frame quarantined until the owning NF is quiescent.

Input-ring consumption is not lease completion. Only an accepted result or confirmed process termination completes a lease.

## 7. Per-NF transport and local packet views

For the strict manager-control design, use two manager-created shared descriptor queues per NF: manager-to-NF input and NF-to-manager results. They contain metadata only.

A small SPSC transport can use ordinary-page memfd backing. Give the NF access only to its endpoint. Place producer and consumer control fields on separate pages/cache lines if mapping protections are used. Producer entries must be fully written before release publication; consumers must acquire publication before reading. Define full/empty behavior and index wrap explicitly.

Permission separation must cover backing descriptors too; a read-only mapping alone is insufficient if the NF retains a writable descriptor from which it can remap. Close startup descriptors after setup. Application protocol validation remains necessary even when mappings have different permissions.

Existing manager-internal `rte_ring`s remain suitable for native routing and A2O/O2A. Their entries may contain stable manager record pointers because those rings stay inside the manager.

The NF adapter preallocates local packet views at initialization. A simple implementation uses one local view per frame index, so a buffered packet retains a stable metadata object without allocation. All local views point into the same shared UMEM pages.

Two API choices are possible:

1. Preferred ownership API: a packet view with data pointer, length, headroom, token, and result metadata. Packet creation/release operations explicitly request manager action.
2. Migration adapter: local `rte_mbuf`-shaped metadata for existing handlers and header helpers. `buf_addr` points into the NF's UMEM mapping, and `data_off`, `data_len`, `pkt_len`, `port`, and `udata64` describe that packet. It is not allocated from a DPDK pool and must never reach `rte_pktmbuf_free()`, clone, attach/detach, or pool sanity paths.

Initially support one contiguous packet per frame, refcount-free borrowed views, and in-place modifications. The adapter reads local fields back into result metadata. Local pointers and structs never cross a process boundary.

The second choice preserves much of the current `simple_forward`/`bridge` handler source. It is not full DPDK mbuf compatibility. Audit each retained helper for hidden pool/free/refcount assumptions and route unsupported operations to an explicit error.

The adapter returns every processed packet, including DROP, to the manager. Disable direct NF-to-NF forwarding in combined mode so the manager observes each stage and controls inter-chain decisions. Retained packets stay leased until the adapter publishes a result; buffering uses preallocated views and bounded credits.

## 8. Datapath changes

### Physical ingress

The manager receives the AF_XDP descriptor, finds its record, records the real data offset and length, and initializes its persistent native holder or publishes NF input metadata. It does not allocate an mbuf or copy packet bytes.

Fill replenishment runs on every RX-loop pass using refill debt, including when no new RX descriptors arrive. This is essential on Port 1 now that its frames remain leased during NF processing rather than being freed immediately after a copy.

### A2O: native chain to NF processes

```text
native persistent holder -> same frame record -> A2O ring
 -> manager NF dispatcher -> input descriptor -> NF local view
```

No descriptor-pool get, mbuf allocation, payload copy, or frame return occurs at the crossing. The manager creates a processing lease when publishing to the target NF, not merely when an internal A2O entry is consumed.

### O2A: NF processes to native chain

```text
NF result -> manager validates lease -> same frame record -> O2A ring
 -> persistent native holder -> target native stage
```

The O2A path never allocates a Slice-A replacement frame. Home-B payload stays in its Home-B frame while native processing runs.

Keep the current manager-configured crossing positions and at-most-one-crossing rule. Put the authoritative crossing count in the manager record rather than relying on mutable NF flags.

### Physical TX and completion

The manager submits the existing frame's actual data address and current length to the selected XSK. It retains the record until the matching CQ returns ownership.

Refactor CQ handling to resolve global frame ownership and expected TX socket before returning storage to its immutable home pool. Reject duplicate or unexpected completions. CQ completion returns buffer ownership; it does not by itself prove successful wire transmission.

AF_XDP supports shared UMEM and frame-offset descriptors, but the two actual port/driver TX paths still require validation before allowing cross-port egress. [AF_XDP documentation](https://docs.kernel.org/networking/af_xdp.html).

## 9. Copy policy

The primary deliverable is `zero userspace payload copies after UMEM admission`.

To make the stronger literal claim that packet bytes are never copied again, including on egress, require kernel/driver zero-copy TX. AF_XDP copy mode can also copy on TX; it is not a valid fallback for that stronger claim.

An optional upstream path may copy a packet into a manager-selected UMEM frame once before admission. This is useful for inputs that cannot DMA into UMEM. Everything after admission then follows the same lease protocol. The current combined sockets should continue requesting and verifying zero-copy when supported.

If cross-port TX from the shared UMEM is unsupported, do not copy to another frame. Report the unsupported route and stop its activation; a revised egress topology would be required.

In-place protocol/header edits are permitted. Moving the packet to another buffer or linearizing several segments is not. Initially reject multi-segment packets, foreign buffers, and growth outside the frame.

## 10. Allocation and backpressure

At initialization preallocate manager frame records/holders, both directional IPC rings, all per-NF queues, local NF packet views, lease bookkeeping, and bounded pending-result storage.

The handoff path only publishes a record/descriptor and changes metadata. There are no per-packet heap, mbuf, holder, or descriptor allocations.

The manager free-frame queues remain the only allocators. NF adapters have no reference to them. A result grants no right to choose the next free frame.

Use per-NF credits to bound outstanding leases by available queue/pending-result capacity. An NF must be able to return every accepted packet even if downstream processing stalls. If its result ring is full, keep the results in bounded preallocated storage and stop consuming inputs.

Manager dispatch must limit work to target credits. Internal IPC consumers also limit dequeue by target admission capacity. Continue servicing CQ and pending-result queues under input saturation.

Promise allocation-free steady-state packet processing. NF launch/restart, mappings, logging setup, and administrative operations remain control-plane work and may allocate; count them separately if the user later requires a completely frozen runtime.

## 11. Crash, restart, and shutdown

Keep manager-owned lease lists per NF incarnation. Register a lease before making the descriptor visible to the NF, and complete it once after accepting the result.

On an NF timeout, stop sending work and quarantine its leases. A timeout alone does not make its memory safe to reuse: the process may still write to it.

For restart, synchronize manager dispatch/control workers, terminate the old NF if necessary, and confirm process exit before reclaiming its outstanding frames. Prohibit untracked NF children that could retain mappings; otherwise reap the full tracked process group first. Replace or clear its transport endpoint under quiescence and increment its incarnation.

Do not drain result entries into newly launched NF state without checking incarnation. Do not free an NF ring while a manager dispatcher still references it.

Shutdown order:

1. stop new physical ingress and NF dispatch;
2. accept/drain already completed results while continuing TX/CQ progress;
3. stop/reap NF processes and reclaim outstanding leases after quiescence;
4. drain native and IPC records;
5. finish bounded TX draining, then delete XSKs to quiesce remaining kernel ownership;
6. after XSK teardown, reconcile/reclaim Fill/RX and any cancelled kernel-held records without racing DMA;
7. verify conservation and unregister/delete UMEM;
8. unmap NF transport, manager metadata, and payload backing, and close manager backing descriptors.

Closing an NF's own mapping never frees a live manager frame. Final backing release requires all processes/mappings/kernel references to be gone.

## 12. What manager-only control does and does not mean

The manager exclusively controls allocator state, registration, routing, leases, and lifecycle. NF writable mappings expose only packet bytes and their transport endpoint, not the manager state table or free lists.

Mapping all UMEM once means a faulty or hostile NF can still address packet bytes outside its current lease. Tokens validate returned metadata; they do not enforce which bytes a process can load/store. File size seals do not provide packet access isolation, and descriptor closure is not a complete sandbox against same-UID privileged peers.

This implementation therefore provides manager-only memory management with cooperating NF access. It does not claim hostile-NF per-frame isolation.

If the requirement instead includes hardware-enforced access only to the currently leased frame, select a protection design before implementation: restricted mapping windows with per-handoff permission changes, a compartment/runtime that enforces bounds, or another isolation mechanism. These add overhead and cannot be inferred from a whole-region writable mapping. If an NF must have no access to packet memory at all, it cannot process arbitrary payload in place; payload processing would have to move into the manager or use a different RPC contract.

## 13. File-by-file implementation map

| File/area | Planned change |
|---|---|
| `onvm/onvm_mgr/afxdp/onvm_afxdp.c` | Create/map manager memfd; keep XSK authority; persistent holder ingress; debt-based refill for both sockets; global CQ reclaim |
| `onvm/onvm_mgr/afxdp/onvm_afxdp_frames.c` | Manager-private global records; bounds/handle validation; home free lists and legal state transitions |
| `onvm/onvm_mgr/afxdp/onvm_afxdp_types.h` | Frame records, lease/incarnation state, manager shared-backing descriptor and mapping context |
| `onvm/onvm_mgr/afxdp/onvm_afxdp_chain.c/.h` | Persistent per-frame native holders; remove combined holder checkout/free; record-aware drains |
| `onvm/onvm_mgr/afxdp/onvm_combined_dpdk.c/.h` | Replace copying mbuf bridge with descriptor dispatch/results and original-frame TX |
| `onvm/onvm_mgr/afxdp/onvm_crosschain_ipc.c/.h` | Stable record ring entries; no descriptor mempool, payload copy, mbuf allocation, or replacement frame |
| `onvm/onvm_mgr/afxdp/onvm_combined_control.c` | Bootstrap descriptors; manager-only registration/routing; incarnation readiness; lease-safe restart |
| `onvm/onvm_nflib` | Add/select combined NF adapter; local views; results for all actions/errors; no packet-pool lookup/free or direct forwarding in this mode |
| `examples/simple_forward`, `examples/bridge` | Rebuild combined variants against the adapter; retain compatible handlers/header helpers |
| Build files | Select adapter for combined NF binaries and preserve ordinary ONVM build separately |
| `tests/crosschain_ipc`, `tests/combined_mbuf` | Test frame identity, metadata views, stale results, ownership and conservation |

New helper modules should separate manager buffer/lease logic, shared descriptor ABI, and the NF-side adapter. Use one definition of offsets/bounds and transport version across both processes.

## 14. Implementation phases and exit criteria

### Phase 0: prove backing and execution feasibility

Create hugepage memfd UMEM, register both XSKs, and launch an adapter NF with a deliberately different mapping address. Confirm an NF modification is observed in the original manager frame. Validate original-frame TX through both ports and exact CQ reclamation.

Exit: shared pages, NF visibility, and cross-port TX work on the target driver. No performance claim follows from this test.

### Phase 1: establish the manager-owned allocator and records

Move ownership accounting to global manager records, embed native holders, and retain home allocation reserves. Keep backing and free lists unavailable to NFs.

Exit: native receive/process/drop/TX cycles conserve frames without holder allocation.

### Phase 2: add the combined NF adapter

Implement bootstrap/version/readiness, input/results transport, local views, and credits. Remove stock packet-pool lookup/free/direct-routing dependencies from this mode. Audit the two launched NF handlers and their helpers.

Exit: two NF processes can mutate one original frame in sequence and return DROP safely through the manager.

### Phase 3: replace Port 1 copies

Bind RX frames to descriptors, route results through the manager, submit existing frames for TX, and replenish FQ independently of new RX.

Exit: Port1 -> NF processes -> Port1 keeps the frame identity and recovers from congestion without copy/allocation.

### Phase 4: replace both IPC conversions

Convert A2O and O2A rings to persistent manager records. Publish borrowed views at A2O; restore the persistent native holder at O2A. Keep one crossing per packet.

Exit: both crossing routes preserve frame index/generation/data location, including Home A on TX1 and Home B on TX0.

### Phase 5: harden failures and remove obsolete paths

Exercise saturation, malformed returns, stale incarnations, NF crashes, and shutdown. Remove combined copy helpers, packet pool, descriptor pool, and handoff allocation counters/callers. Update reporting only after the new paths are active.

Exit: all invariants below hold in local and hardware validation.

## 15. Validation and definition of done

Required invariants:

- An NF cannot invoke any supported API to allocate/recycle/register/destroy manager packet storage.
- Every active frame appears in exactly one execution/lease/kernel ownership state.
- Every NF return is matched against a current manager lease before routing/recycle.
- A frame in a live NF mapping lease is not reused until valid completion or process quiescence.
- After UMEM admission, all runtime stages use the same frame; metadata copies are allowed.
- TX completion recycles through the immutable home allocator exactly once.
- Packet dispatch/handoff has no heap, packet-pool, descriptor-pool, holder-pool or mapping calls.

Test different process mapping addresses, real frame headroom, legal in-place offset/length changes, malformed bounds, duplicate results, stale tokens, wrong-NF tokens, ring-full retries, DROP, NF buffering, NF restart, and every shutdown ownership state. Add a mutation test that checks visibility through both mappings and frame identity rather than relying only on payload equality.

Validate all four paths independently and together:

```text
Port0 -> native -> TX0
Port1 -> NF processes -> TX1
Port0 -> native -> A2O -> NF processes -> TX1
Port1 -> NF processes -> O2A -> native -> TX0
```

Report `payload_copy_bytes_after_umem_admission=0` and `handoff_dynamic_allocations=0` only after source-path audits, identity tests, and runtime counters pass. Keep ingress-copy accounting distinct when an upstream admission adapter is used. Report driver TX zero-copy separately.

Frame conservation must include free pools, kernel Fill/RX ownership, native records, active NF leases, IPC rings, pending results, TX/CQ, and quarantined frames. Account for queued descriptors as references to those states, not as additional copies of the same frame.

The implementation is complete when the manager retains sole lifecycle/allocation authority and all four routes preserve the admitted payload frame through validated return and completion, including restart and shutdown.
