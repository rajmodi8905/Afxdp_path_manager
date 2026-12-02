# AF_XDP ↔ ONVM/DPDK Cross-Chain IPC Ring
## End-to-End Implementation Plan for `Combined-Architecture`

**Repository:** `rajmodi8905/Afxdp_path_manager`  
**Target branch:** `Combined-Architecture`  
**Branch head inspected:** `47fb33583abfa5cb680b6ca795d9ac5a1671c848`  
**Purpose:** Add bidirectional cross-chain packet handoff between the native AF_XDP NF chain and the ONVM/DPDK compatibility chain, using DPDK `rte_ring` IPC queues that carry packet descriptors/control objects rather than packet payloads.

---

# 1. Implementation contract

The implementation must satisfy all of the following:

1. Preserve the existing two independent datapaths when cross-chain IPC is disabled.
2. Support:
   - native AF_XDP chain → ONVM chain;
   - ONVM chain → native AF_XDP chain;
   - both directions simultaneously.
3. Permit the handoff point to be **in the middle of either chain**, not only at the chain tail.
4. Transfer packet ownership exactly once at every IPC enqueue/dequeue boundary.
5. Never return a UMEM frame to the wrong slice allocator.
6. Never expose one UMEM frame to two active owners simultaneously.
7. Never free a source object after a successful ownership transfer except where this plan explicitly says its ownership has been replaced by another representation.
8. Keep the existing ONVM secondary-process NFs unmodified for the first implementation.
9. Preserve the existing packet copy semantics of the current branch:
   - native AF_XDP processing stays zero-copy within UMEM;
   - ONVM still processes ordinary `rte_mbuf`s;
   - the IPC ring itself never copies packet payload bytes.
10. Reflect/swap Ethernet MAC addresses **only at final physical egress**, never at a cross-chain handoff.
11. Under `AFXDP_VALIDATION`, all ownership violations must be detectable.
12. Shutdown under load must drain the IPC rings without leaking or double-returning any frame.

Do not implement the feature by allowing arbitrary Slice-A/Slice-B frames to move between XSK TX/Completion paths. Keep the physical XSK ownership rules intact.

---

# 2. What the current code actually does

The current branch already has one shared AF_XDP UMEM registration, but it divides the frame space into two fixed ownership slices:

```text
Unified UMEM
┌───────────────────────────────────────────────┐
│ Slice A: frames 0 .. 32767                   │
│ owner: Port 0 native AF_XDP socket           │
├───────────────────────────────────────────────┤
│ Slice B: frames 32768 .. 65535               │
│ owner: Port 1 shared-UMEM AF_XDP socket      │
└───────────────────────────────────────────────┘
```

Relevant constants are currently in:

`onvm/onvm_mgr/afxdp/onvm_afxdp_config.h`

```c
#define AFXDP_NUM_FRAMES      65536
#define AFXDP_SLICE_A_START   0
#define AFXDP_SLICE_A_FRAMES  (AFXDP_NUM_FRAMES / 2)
#define AFXDP_SLICE_B_START   (AFXDP_NUM_FRAMES / 2)
#define AFXDP_SLICE_B_FRAMES  (AFXDP_NUM_FRAMES / 2)
```

The current Port 0 path is:

```text
Port 0 NIC
  -> XDP
  -> Port 0 AF_XDP RX
  -> Slice-A frame
  -> afxdp_pkt_holder
  -> native NF0
  -> native NF1
  -> ...
  -> Port 0 AF_XDP TX
  -> Port 0 CQ
  -> Slice-A free-frame ring
```

The packet remains in the same Slice-A UMEM frame throughout the native chain.

The current Port 1 path is:

```text
Port 1 NIC
  -> XDP
  -> Port 1 AF_XDP RX / Slice-B frame
  -> copy Slice-B payload into standard rte_mbuf
  -> ONVM NF0
  -> ONVM NF1
  -> ...
  -> allocate Slice-B frame
  -> copy rte_mbuf payload into Slice-B frame
  -> Port 1 AF_XDP TX
  -> Port 1 CQ
  -> Slice-B free-frame ring
```

This distinction is critical.

`combined_dpdk_init()` currently creates an ordinary DPDK packet mempool:

```c
ctx->dpdk_mempool = rte_pktmbuf_pool_create(...);
```

and `combined_dpdk_rx()` / `combined_dpdk_tx()` deliberately copy between UMEM and those mbufs.

Also, the UMEM backing in `onvm_afxdp.c` is currently created with anonymous private hugepage mapping:

```c
mmap(...,
     MAP_PRIVATE | MAP_ANONYMOUS | MAP_HUGETLB | MAP_HUGE_2MB,
     ...);
```

The ONVM NFs are later `fork()`ed and then `execv()`ed as DPDK secondary processes. The anonymous UMEM mapping is therefore not a stable userspace pointer mapping that those post-`exec` NFs can safely dereference.

**Consequence:** the first correct IPC implementation must not pretend that the existing ONVM secondary processes can directly process an arbitrary UMEM pointer. Cross-chain IPC can carry a UMEM descriptor between the manager-side chains, but the ONVM compatibility boundary still requires conversion to/from an `rte_mbuf`.

A future project may redesign the ONVM mbuf pool to use a process-shared UMEM/external-buffer mapping. That is a separate optimization and is explicitly outside this implementation.

---

# 3. Core design decision: all IPC-owned UMEM frames are Slice A

This is the most important ownership decision in the design.

For version 1:

> **Every packet represented by an IPC descriptor owns a Slice-A UMEM frame.**

That yields these two transfer paths.

## 3.1 AF_XDP → ONVM

The packet is already in a Slice-A frame.

```text
native NF
  -> IPC A2O descriptor references original Slice-A frame
  -> A2O ring
  -> Port 1 compatibility-side importer
  -> copy Slice-A bytes into rte_mbuf
  -> return Slice-A frame to Port 0/Slice-A allocator
  -> enqueue rte_mbuf to configured ONVM service
```

No new frame is allocated for the handoff.

The frame remains unavailable to Port 0 while it is waiting in the IPC ring. This is intentional and is how ownership/backpressure is represented.

## 3.2 ONVM → AF_XDP

The packet currently lives in an ordinary ONVM `rte_mbuf`, so first materialize it in a Slice-A UMEM frame:

```text
ONVM NF
  -> manager dequeues rte_mbuf
  -> allocate Slice-A frame
  -> copy rte_mbuf payload into Slice-A frame
  -> IPC O2A descriptor references that Slice-A frame
  -> O2A ring
  -> Port 0 native-side importer
  -> create native holder for same Slice-A frame
  -> native NF target
  -> ...
  -> Port 0 AF_XDP TX
  -> Port 0 CQ
  -> Slice-A free-frame ring
```

After a successful IPC enqueue, the source mbuf is freed exactly once because the Slice-A frame becomes the new packet representation.

## 3.3 Why not pass Slice B into the native chain?

Do **not** do this:

```text
Slice-B frame -> native chain -> Port-0 TX -> Port-0 Completion
```

Current completion handling calls:

```c
afxdp_frame_transition(xsk, ...);
afxdp_free_umem_frames(xsk, ...);
```

using the XSK whose Completion ring produced the address. The frame allocator and validation state are slice-specific.

A Slice-B frame transmitted through Port 0 would either:

- be returned to the wrong allocator;
- trigger `wrong_slice_returns`;
- break frame-state validation;
- or, without validation, silently corrupt the ownership model.

Keeping every IPC-owned UMEM packet in Slice A avoids this entire class of bugs and requires no cross-socket Completion ownership redesign.

---

# 4. Desired runtime topology

The cross-chain layer must support configurable handoff positions.

Example 1:

```text
Port 0 RX
  -> native NF0
  -> [A2O IPC]
  -> ONVM service 1
  -> ONVM service 2
  -> Port 1 TX
```

Example 2:

```text
Port 1 RX
  -> ONVM service 1
  -> [O2A IPC]
  -> native NF1
  -> native NF2
  -> Port 0 TX
```

Example 3: simultaneous bidirectional traffic:

```text
Port 0 ingress:
native NF0 -> IPC -> ONVM service 2 -> ... -> Port 1

Port 1 ingress:
ONVM service 1 -> IPC -> native NF1 -> ... -> Port 0
```

The handoff is a manager routing decision. Existing NFs do not need a new packet action.

---

# 5. Do not add an `ONVM_NF_ACTION_IPC` in version 1

The manager already observes packets after every ONVM NF by draining each NF's `tx_q`.

It also observes packets after every native NF in `afxdp_tx_thread_main()`.

Therefore the manager already knows:

- which source chain is processing the packet;
- which exact NF/service just completed;
- what the NF's normal action would have been.

Use a manager-side handoff rule:

```text
"after native chain position X, hand off to ONVM service Y"
```

or:

```text
"after ONVM service X, hand off to native chain position Y"
```

This has important benefits:

- stock `simple_forward` stays untouched;
- stock `bridge` stays untouched;
- no ONVM ABI action-number change;
- no requirement that secondary NFs understand IPC;
- handoff topology is under manager control;
- the baseline path remains unchanged when IPC is off.

For a configured handoff stage:

1. `DROP` still means drop.
2. If the packet has not crossed before and the handoff rule matches the current stage, cross-chain routing overrides the ordinary `NEXT`, `TONF`, or `OUT` routing decision.
3. If the packet has already crossed once, do not trigger another v1 handoff; continue normal routing.

---

# 6. Prevent cross-chain loops

A bidirectional configuration can otherwise create:

```text
AF_XDP -> ONVM -> AF_XDP -> ONVM -> ...
```

Version 1 should allow **at most one cross-chain handoff per packet**.

Reserve one manager-owned metadata bit in each packet representation.

Native metadata:

```c
#define AFXDP_PKT_FLAG_CROSSCHAIN_DONE (1u << 31)
```

ONVM metadata:

```c
#define ONVM_PKT_FLAG_CROSSCHAIN_DONE (1u << 7)
```

The current stock ONVM `simple_forward` and `bridge` handlers change `action`/`destination` but do not clear `meta->flags`, so this bit survives those NFs.

Rules:

```text
new packet from physical NIC:
    CROSSCHAIN_DONE = 0

after A2O import into an rte_mbuf:
    ONVM CROSSCHAIN_DONE = 1

after O2A import into native holder:
    AFXDP CROSSCHAIN_DONE = 1

handoff policy:
    only eligible if CROSSCHAIN_DONE == 0
```

Also store `hop_count` in the transient IPC descriptor for validation/debugging.

This means bidirectional mode is safe:

```text
Port0-origin packet:
native -> A2O -> ONVM -> physical Port1 egress

Port1-origin packet:
ONVM -> O2A -> native -> physical Port0 egress
```

Neither packet can bounce back a second time.

---

# 7. New cross-chain IPC module

Add:

```text
onvm/onvm_mgr/afxdp/onvm_crosschain_ipc.h
onvm/onvm_mgr/afxdp/onvm_crosschain_ipc.c
```

Add `onvm_crosschain_ipc.c` to the combined-mode `SRCS-y` in:

`onvm/onvm_mgr/Makefile`

Do not compile this module into the ordinary DPDK-only manager.

---

# 8. IPC descriptor format

Do not place raw `afxdp_pkt_holder *` or raw `rte_mbuf *` on the cross-chain rings.

Those are representation-specific objects with different lifetime rules.

Create a dedicated transport descriptor.

Recommended definition:

```c
enum crosschain_direction {
    CROSSCHAIN_AFXDP_TO_ONVM = 0,
    CROSSCHAIN_ONVM_TO_AFXDP = 1,
};

enum crosschain_owner_slice {
    CROSSCHAIN_OWNER_SLICE_A = 0,
};

struct crosschain_desc {
    uint64_t data_addr;        /* exact UMEM data address used to access packet */
    uint32_t len;

    uint16_t source_stage;     /* native chain position or ONVM service ID */
    uint16_t target_stage;     /* ONVM service ID or native chain position */

    uint8_t direction;
    uint8_t origin_port;       /* original physical ingress port: 0 or 1 */
    uint8_t hop_count;         /* must be 1 in v1 */
    uint8_t owner_slice;       /* must be CROSSCHAIN_OWNER_SLICE_A */

    uint32_t flags;            /* transport/debug flags */
    uint32_t reserved;
};
```

Keep the struct fixed-size and cache-friendly. A 32-byte object is a good target.

### Important: `data_addr` is not always the frame base

AF_XDP RX descriptors may contain an address including `XDP_PACKET_HEADROOM`.

Current `onvm_afxdp_frames.c` already canonicalizes this internally before ownership accounting.

Do not assume:

```c
data_addr % AFXDP_FRAME_SIZE == 0
```

for every received native packet.

Expose/refactor the existing canonicalization routine so IPC code can safely validate descriptors:

```c
bool afxdp_umem_addr_to_frame(uint64_t data_addr,
                              uint64_t *frame_base);

bool afxdp_addr_belongs_to_socket(const struct afxdp_socket_info *xsk,
                                  uint64_t data_addr);
```

Implementation should reuse the exact logic currently in the static `afxdp_frame_base()` helper.

Do not duplicate slightly different frame-address arithmetic in the IPC module.

---

# 9. IPC context

Add a context such as:

```c
struct crosschain_ipc_ctx {
    struct rte_ring *afxdp_to_onvm;
    struct rte_ring *onvm_to_afxdp;

    struct rte_mempool *desc_pool;

    int a2o_eventfd;
    int o2a_eventfd;

    struct crosschain_rule a2o_rule;
    struct crosschain_rule o2a_rule;

    struct crosschain_stats stats;
};
```

Then add to `struct afxdp_manager_ctx` under `USE_COMBINED`:

```c
struct crosschain_ipc_ctx *crosschain;
```

---

# 10. Ring concurrency model

Use two directional rings, not one bidirectional ring.

```text
A2O ring:
producer = native manager side
consumer = Port 1 compatibility RX/import side

O2A ring:
producer = Port 1 ONVM TX/routing side
consumer = Port 0 native RX/import side
```

Under the current threading model, each directional ring has one producer and one consumer.

Create each ring with:

```c
RING_F_SP_ENQ | RING_F_SC_DEQ | RING_F_EXACT_SZ
```

Suggested initial capacity:

```c
#define AFXDP_IPC_RING_SIZE 8192
#define AFXDP_IPC_BURST     256
```

The two rings must not contain packet bytes. Each element is:

```c
struct crosschain_desc *
```

The `rte_ring` memory-ordering guarantees are sufficient for descriptor field publication: initialize the descriptor completely before enqueue, and never modify it again after successful enqueue.

---

# 11. Descriptor pool

Do not `malloc()`/`free()` one descriptor per packet.

Create a fixed DPDK mempool:

```c
ctx->crosschain->desc_pool = rte_mempool_create(...);
```

The pool must contain enough objects for:

```text
both IPC rings at maximum occupancy
+ producer bursts currently being prepared
+ safety margin
```

A simple initial value is:

```c
#define AFXDP_IPC_DESC_POOL_SIZE 32767
```

or derive a value satisfying:

```text
pool_size >= 2 * IPC_RING_SIZE + 2 * IPC_BURST
```

The descriptor pool is shared by both directions, so leave it in the normal thread-safe mode.

Ownership rule:

```text
before IPC enqueue:
    producer owns descriptor

after successful enqueue:
    ring owns descriptor

after dequeue:
    consumer owns descriptor

after conversion/injection/drop:
    consumer returns descriptor to mempool
```

A producer must never return a descriptor to the mempool after a successful enqueue.

---

# 12. New frame states

Extend `enum afxdp_frame_state` in `onvm_afxdp_types.h`:

```c
AFXDP_FRAME_IPC_A2O,
AFXDP_FRAME_IPC_O2A,
```

Recommended relevant state transitions:

## AF_XDP → ONVM

```text
FILL
 -> RX
 -> NATIVE_NF
 -> IPC_A2O
 -> MBUF_COPY_SOURCE
 -> FREE
```

## ONVM → AF_XDP

```text
FREE
 -> ALLOCATED
 -> IPC_O2A
 -> NATIVE_NF
 -> TX
 -> COMPLETION
 -> FREE
```

For an IPC enqueue failure:

```text
IPC_A2O -> FREE
IPC_O2A -> FREE
```

is a drop/reclaim path.

Do not ever return an IPC frame while it is still `FILL` or `TX`.

---

# 13. Ownership truth table

This table is the implementation's primary correctness contract.

| Location | Packet representation | Owner | May free Slice-A frame? |
|---|---|---|---|
| native NF RX/TX ring | `afxdp_pkt_holder *` | native chain | yes, on final drop |
| native manager before A2O enqueue | holder + Slice-A frame | native manager | yes |
| successful A2O IPC enqueue | `crosschain_desc *` + Slice-A frame | A2O ring | no other owner |
| A2O consumer after dequeue | descriptor + Slice-A frame | Port1 importer | yes, after copy/drop |
| ONVM service RX/TX ring | `rte_mbuf *` | ONVM chain | no UMEM frame exists for this packet |
| ONVM manager before O2A transfer | `rte_mbuf *` | Port1 router | no Slice-A frame yet |
| O2A export while preparing | mbuf + newly allocated Slice-A frame | Port1 router | yes |
| successful O2A IPC enqueue | descriptor + Slice-A frame | O2A ring | no other owner; mbuf must be freed |
| O2A consumer after dequeue | descriptor + Slice-A frame | Port0 importer | yes |
| native target after O2A import | holder + Slice-A frame | native chain | yes, on final drop |
| Port0 XSK TX | Slice-A frame | kernel/XSK TX | **no** |
| Port0 CQ completion | Slice-A frame | completion consumer | yes, after CQ completion |

There must never be a state in which both a live IPC descriptor and a live native holder independently claim ownership of the same frame.

The replacement sequence must be atomic at the software-ownership level:

```text
descriptor owner
    -> create/populate holder
    -> transition state
    -> ownership becomes holder
    -> return descriptor
```

not:

```text
return descriptor/frame
    -> later create holder
```

---

# 14. Handoff configuration

Use manager configuration, defaulting to IPC disabled.

The least invasive integration with the current codebase is environment-driven configuration because the branch already uses environment variables for combined-mode CPU layout.

Recommended variables:

```bash
AFXDP_CROSSCHAIN_MODE=off|a2o|o2a|bidir

# AF_XDP -> ONVM
AFXDP_A2O_AFTER_NATIVE=0
AFXDP_A2O_TARGET_SERVICE=2

# ONVM -> AF_XDP
AFXDP_O2A_AFTER_SERVICE=1
AFXDP_O2A_TARGET_NATIVE=1
```

Definitions:

- `AFXDP_A2O_AFTER_NATIVE`: **0-based native chain position**, not arbitrary NF ID.
- `AFXDP_A2O_TARGET_SERVICE`: ONVM service ID.
- `AFXDP_O2A_AFTER_SERVICE`: ONVM service ID whose completed packets are intercepted.
- `AFXDP_O2A_TARGET_NATIVE`: **0-based native chain position**.

Add validated configuration fields to `struct afxdp_config`.

Fail initialization if:

- cross-chain mode is enabled outside combined mode;
- a native position is `>= chain_length`;
- a service ID is zero or outside the configured ONVM chain;
- target NF/service does not exist;
- IPC resource initialization fails.

Default must be:

```text
AFXDP_CROSSCHAIN_MODE=off
```

so every current benchmark remains behaviorally identical unless the feature is explicitly enabled.

---

# 15. Native NF RX ring flag change for mid-chain injection

Today native NF RX rings are created as SPSC:

```c
RING_F_SP_ENQ | RING_F_SC_DEQ
```

This is only safe because each NF currently has exactly one upstream producer.

With arbitrary O2A insertion:

```text
Port0 IPC importer -> NF k RX
native NF k-1 router -> NF k RX
```

NF `k` can have two producers.

Therefore, when cross-chain IPC can target arbitrary native stages, native **RX** rings must permit multi-producer enqueue.

Change native RX ring creation to:

```c
RING_F_SC_DEQ
```

which keeps a single NF consumer but permits multiple manager-side producers.

The native NF **TX** ring still has one producer and one consumer, so it can remain:

```c
RING_F_SP_ENQ | RING_F_SC_DEQ
```

If desired, this change may be made conditionally only for possible IPC target rings, but the simpler and safer first implementation is MP/SC for every native RX ring.

Document the small concurrency-cost tradeoff.

---

# 16. AF_XDP → ONVM handoff: exact algorithm

The handoff is performed immediately after the configured native NF has completed.

The manager sees those packets in:

- `afxdp_process_endpoint_nf()` for a one-NF direct chain; or
- `afxdp_tx_thread_main()` when draining that NF's `tx_ring` for a multi-NF chain.

## 16.1 Eligibility

A packet crosses if:

```c
a2o_rule.enabled
&& current_native_position == a2o_rule.after_native
&& !(pkt->meta.flags & AFXDP_PKT_FLAG_CROSSCHAIN_DONE)
&& pkt->meta.action != AFXDP_NF_ACTION_DROP
```

At that point the configured service graph overrides the packet's ordinary native `NEXT`, `TONF`, or `OUT` action.

A `DROP` must remain a drop.

## 16.2 Export sequence

For each eligible holder:

1. Validate packet length:
   - nonzero;
   - `<= COMBINED_MAX_PACKET_SIZE`;
   - `<= AFXDP_FRAME_SIZE`.
2. Allocate one `crosschain_desc` from `desc_pool`.
3. Fill every descriptor field.
4. Set:
   ```c
   desc->data_addr = holder->desc.umem_addr;
   desc->len = holder->desc.len;
   desc->direction = CROSSCHAIN_AFXDP_TO_ONVM;
   desc->source_stage = current_native_position;
   desc->target_stage = configured_service;
   desc->origin_port = 0;
   desc->hop_count = 1;
   desc->owner_slice = CROSSCHAIN_OWNER_SLICE_A;
   ```
5. Validate/canonicalize `data_addr` and prove it belongs to Port0/Slice A.
6. Transition:
   ```text
   NATIVE_NF -> IPC_A2O
   ```
7. Enqueue the descriptor onto `afxdp_to_onvm`.
8. If enqueue succeeds:
   - the A2O ring now owns descriptor + frame;
   - return the **native holder only** to `holder_free_ring`;
   - do not free the frame;
   - do not submit that frame to Port0 TX;
   - do not touch descriptor/frame again from the producer.
9. If enqueue fails:
   - return descriptor to `desc_pool`;
   - reclaim the Slice-A frame exactly once;
   - return holder exactly once;
   - increment IPC ring-full/drop counters.

For burst mode, pre-bound the amount of work by ring capacity and descriptor availability so ring-full drops are exceptional rather than normal.

---

# 17. AF_XDP → ONVM import: exact algorithm

The consumer should run in the **existing Port 1 compatibility RX thread**, not a new dedicated worker.

That thread is already the natural ingress producer for the ONVM side.

Add a bounded function such as:

```c
unsigned crosschain_import_a2o(struct afxdp_manager_ctx *ctx,
                               unsigned budget);
```

Before dequeueing:

1. Find configured target service.
2. If service is unavailable/restarting, do not dequeue descriptors yet.
3. Determine:
   - A2O ring count;
   - target service `rx_q` free slots;
   - `dpdk_mempool` available mbufs;
   - maximum IPC burst.
4. Set:
   ```text
   budget = min(all capacities)
   ```
5. If budget is zero, leave ownership in the IPC ring.

For each dequeued descriptor:

1. Validate:
   - direction is A2O;
   - owner slice is Slice A;
   - hop count is 1;
   - target service matches a legal configured service;
   - length is valid;
   - UMEM address canonicalizes and belongs to `ctx->xsk_socket` Slice A.
2. Transition:
   ```text
   IPC_A2O -> MBUF_COPY_SOURCE
   ```
3. Allocate an `rte_mbuf`.
4. Copy:
   ```c
   xsk_umem__get_data(ctx->umem->buffer, desc->data_addr)
       -> rte_mbuf
   ```
   using the existing validated copy helper.
5. Initialize ONVM metadata.
6. Set:
   ```c
   m->port = desc->origin_port;  /* normally 0 for A2O */
   meta->flags |= ONVM_PKT_FLAG_CROSSCHAIN_DONE;
   ```
7. Initialize the ONVM chain position consistently for the target service.
8. The bytes are now safely represented by the mbuf:
   - return the Slice-A frame to **Port0/Slice-A** allocator;
   - return the IPC descriptor to `desc_pool`.
9. Enqueue the mbuf to the configured ONVM service.
10. If the target service enqueue unexpectedly fails:
    - free the mbuf;
    - the UMEM frame has already been correctly reclaimed;
    - count the drop.

Do **not** free the Slice-A frame through `xsk_socket_dpdk`.

The frame's home allocator remains:

```c
ctx->xsk_socket
```

even though the consumer code executes on the Port 1 thread.

---

# 18. Generalize ONVM ingress helper

Current code only exposes:

```c
combined_onvm_enqueue_ingress(ctx, pkts, count)
```

which targets service 1.

Add:

```c
unsigned combined_onvm_enqueue_service(struct afxdp_manager_ctx *ctx,
                                       uint16_t service_id,
                                       struct rte_mbuf **pkts,
                                       unsigned count);

unsigned combined_onvm_service_capacity(struct afxdp_manager_ctx *ctx,
                                        uint16_t service_id);

bool combined_onvm_service_ready(struct afxdp_manager_ctx *ctx,
                                 uint16_t service_id);
```

Then implement the current ingress helper as:

```c
return combined_onvm_enqueue_service(ctx, 1, pkts, count);
```

This removes duplicated service lookup/ring logic and permits A2O insertion in the middle of the ONVM chain.

Do not expose internal `struct combined_onvm_control` details outside its module unnecessarily.

---

# 19. ONVM → AF_XDP handoff: exact algorithm

The correct interception point is `combined_onvm_dequeue_egress()` / the Port 1 TX-routing path, because the manager sees every mbuf after every ONVM NF.

For each dequeued NF TX packet, determine the source service from:

```c
nf->service_id
```

Eligibility:

```c
o2a_rule.enabled
&& nf->service_id == o2a_rule.after_service
&& !(meta->flags & ONVM_PKT_FLAG_CROSSCHAIN_DONE)
&& meta->action != ONVM_NF_ACTION_DROP
```

If eligible, the configured cross-chain route overrides normal `TONF`, `NEXT`, or `OUT`.

## 19.1 Resource protection before allocating Slice-A frames

O2A competes with native Port 0 ingress for Slice-A frames.

Do not allow O2A traffic to exhaust every free Slice-A frame and starve the Port0 Fill ring.

Define a low-water reserve, initially:

```c
#define AFXDP_IPC_SLICE_A_FREE_RESERVE AFXDP_FILL_RING_SIZE
```

Before allocating a Slice-A frame for O2A, require approximately:

```text
rte_ring_count(port0->umem_frame_ring)
    > AFXDP_IPC_SLICE_A_FREE_RESERVE
```

For batched allocation, only use frames above the reserve.

This intentionally prioritizes preserving the Port0 hardware RX buffer supply over accepting unlimited O2A transfers.

Record a dedicated:

```text
o2a_frame_reserve_blocked
```

counter rather than reporting it as a generic allocator corruption.

## 19.2 Export sequence

For each eligible ONVM mbuf:

1. Validate/linearize using the existing compatibility helper.
2. Allocate a `crosschain_desc`.
3. Allocate **one Slice-A frame from `ctx->xsk_socket`**.
4. Copy mbuf payload into that Slice-A frame.
5. Do **not** call `afxdp_reflect_eth_frame()`.
6. Fill descriptor:
   ```c
   desc->data_addr = slice_a_frame;
   desc->len = packet_len;
   desc->direction = CROSSCHAIN_ONVM_TO_AFXDP;
   desc->source_stage = nf->service_id;
   desc->target_stage = configured_native_position;
   desc->origin_port = m->port;  /* normally 1 */
   desc->hop_count = 1;
   desc->owner_slice = CROSSCHAIN_OWNER_SLICE_A;
   ```
7. Transition:
   ```text
   ALLOCATED -> IPC_O2A
   ```
8. Enqueue descriptor onto `onvm_to_afxdp`.
9. If enqueue succeeds:
   - ring owns descriptor + Slice-A frame;
   - free the source mbuf exactly once;
   - producer must no longer access the frame/descriptor/mbuf.
10. If enqueue fails:
    - reclaim the Slice-A frame to Port0 allocator;
    - return descriptor;
    - free mbuf;
    - count IPC drop.

The exporter should follow the same clear API convention as `combined_dpdk_tx()`:

> the export routine consumes every input mbuf exactly once, whether it successfully transfers or drops it.

That removes ambiguous partial ownership from callers.

---

# 20. ONVM → AF_XDP import: exact algorithm

The O2A consumer should run in the **Port 0 RX/native-ingress thread**.

Do not create a new producer thread feeding native NF RX rings unless necessary.

This gives two benefits:

- the Port 0 RX thread remains the centralized native ingress insertion point;
- a one-NF endpoint-direct chain can be supported without inventing another worker.

Add a bounded function such as:

```c
unsigned crosschain_import_o2a(struct afxdp_manager_ctx *ctx,
                               unsigned budget);
```

## 20.1 Before dequeue

Determine the target native chain position from the descriptor/config.

For a multi-NF chain:

```text
budget <= target NF RX ring free slots
budget <= available native holders
budget <= O2A IPC ring entries
budget <= AFXDP_IPC_BURST
```

Prefer to allocate holder objects **before** removing descriptors from the IPC ring:

1. calculate budget;
2. allocate that many holders;
3. dequeue up to that many descriptors;
4. return any excess preallocated holders if fewer descriptors were dequeued.

This avoids taking a descriptor/frame out of the IPC ring when there is no native holder available.

## 20.2 Convert descriptor to native holder

For each descriptor:

1. Validate direction/owner/length/address.
2. Validate target native position.
3. Populate:
   ```c
   holder->desc.umem_addr = desc->data_addr;
   holder->desc.len = desc->len;

   holder->meta.action = AFXDP_NF_ACTION_NEXT;
   holder->meta.chain_index = target_position;
   holder->meta.destination = 0;
   holder->meta.flags = AFXDP_PKT_FLAG_CROSSCHAIN_DONE;
   ```
4. Transition:
   ```text
   IPC_O2A -> NATIVE_NF
   ```
5. The holder now owns the frame.
6. Return the IPC descriptor to `desc_pool`.
7. Inject the holder into the configured native target.

If target injection unexpectedly fails:

- return Slice-A frame through `ctx->xsk_socket`;
- return holder;
- descriptor has already been returned;
- count the drop.

---

# 21. Refactor native ingress so IPC works with one or multiple NFs

The current branch has two different native modes:

- chain length 1: endpoint-direct processing on Port0 RX thread;
- chain length >1: holder is enqueued to first NF RX ring.

Do not duplicate those semantics in the IPC module.

Refactor a shared helper, conceptually:

```c
uint32_t afxdp_native_inject_holders(
        struct afxdp_manager_ctx *ctx,
        struct afxdp_pkt_holder **holders,
        uint32_t count,
        uint16_t target_position);
```

Semantics:

### If chain length > 1

Enqueue holders to:

```c
chain->nfs[chain->chain_order[target_position]].rx_ring
```

with `meta.chain_index = target_position`.

### If chain length == 1

The only valid target is position 0.

Run the existing endpoint handler directly and then route its results through the same post-NF decision function used by ordinary Port0 packets.

Do not force a one-NF chain to create fake NF RX/TX rings merely for IPC.

---

# 22. Refactor native post-NF routing

The existing native TX thread includes a fast path for `afxdp_simple_forward_handler`.

Cross-chain routing must not be bypassed by that optimization.

Factor a logical post-NF decision:

```c
enum native_post_nf_result {
    NATIVE_ROUTE_DROP,
    NATIVE_ROUTE_LOCAL_NEXT,
    NATIVE_ROUTE_LOCAL_TARGET,
    NATIVE_ROUTE_PHYSICAL_OUT,
    NATIVE_ROUTE_IPC_A2O,
};
```

or an equivalent batch-oriented implementation.

Processing order:

```text
1. DROP?
   -> drop

2. matching A2O rule and packet has not crossed?
   -> A2O IPC

3. otherwise ordinary native NEXT/TONF/OUT
   -> existing local routing/egress
```

The `simple_forward` burst optimization may remain, but:

```text
if this NF position is an A2O handoff point:
    do not blindly enqueue batch to next native NF
```

Instead route it to A2O.

This is required for a handoff in the middle of a multi-NF native chain.

---

# 23. Refactor ONVM post-NF routing

Likewise, in `combined_onvm_dequeue_egress()`:

```text
1. DROP?
   -> free mbuf

2. matching O2A rule and packet has not crossed?
   -> collect for O2A exporter

3. otherwise:
   TONF -> existing target service
   NEXT -> existing default chain routing
   OUT  -> existing physical Port1 egress
```

No stock NF modifications are necessary.

The current `simple_forward` sets `TONF` and the current `bridge` sets `OUT`. A manager-side configured O2A boundary must therefore be checked **before** ordinary `TONF`/`OUT` forwarding if the intent is to hand off after that service.

---

# 24. Preserve original ingress port on conversion

For A2O:

```c
m->port = desc->origin_port;
```

For a packet originally arriving on Port 0, this should be 0.

This matters because the existing ONVM `bridge` handler checks:

```c
if (pkt->port == 0)
    meta->destination = 1;
else
    meta->destination = 0;
```

Do not blindly set every A2O-imported packet to `m->port = 1`.

For O2A, store `m->port` in the cross-chain descriptor as `origin_port` for diagnostics and future routing, even though current native NFs do not use a separate port field.

---

# 25. Final Ethernet reflection rule

The current code swaps Ethernet source/destination before final physical transmission.

For a crossed packet, this must happen exactly once.

## A2O

```text
native frame
 -> IPC
 -> mbuf
 -> ONVM
 -> combined_dpdk_tx()
 -> reflect Ethernet once
 -> Port1 physical TX
```

Therefore:

**Do not reflect before A2O enqueue.**

## O2A

```text
ONVM mbuf
 -> copy into Slice-A frame
 -> IPC
 -> native
 -> afxdp_submit_egress()
 -> reflect Ethernet once
 -> Port0 physical TX
```

Therefore:

**Do not reflect while copying mbuf into the O2A Slice-A frame.**

This rule should be tested explicitly because a double MAC swap can make a broken path look superficially plausible.

---

# 26. Poll-mode wakeup

The IPC ring itself has no file descriptor.

Current Port0/Port1 ingress threads can sleep in `poll()` on their XSK fds. If an IPC packet arrives while there is no NIC RX event, a consumer can otherwise sleep until the poll timeout.

Add one nonblocking `eventfd` per direction:

```text
A2O eventfd wakes Port1 RX/import thread
O2A eventfd wakes Port0 RX/import thread
```

Only use eventfd notification when poll mode is enabled; busy-poll mode should not add a syscall per burst.

Producer:

```text
enqueue one or more descriptors
if poll mode:
    eventfd_write(direction_eventfd, 1)
```

Consumer poll set:

```text
Port0: [Port0 XSK fd, O2A eventfd]
Port1: [Port1 XSK fd, A2O eventfd]
```

Important rule:

> `eventfd` is only a wakeup hint. The `rte_ring` is the source of truth.

Before sleeping again, check/drain the IPC ring. If a bounded drain leaves descriptors in the ring, immediately continue processing rather than waiting for another eventfd signal.

This prevents a lost-wakeup-style stall when one eventfd notification covers more descriptors than the consumer processes in one burst.

---

# 27. Fairness between NIC traffic and IPC traffic

Both ingress workers now have two possible sources.

Port 0 RX thread:

```text
physical Port0 AF_XDP RX
O2A IPC ring
```

Port 1 RX thread:

```text
physical Port1 AF_XDP RX
A2O IPC ring
```

Do not completely drain one source before servicing the other under sustained load.

Use a bounded policy such as:

```text
per loop:
    process <= IPC_BURST IPC packets
    process <= RX_BATCH physical packets
```

and alternate which source is serviced first each iteration.

The goal is:

- no starvation;
- bounded latency;
- no unbounded manager-worker spin added solely by IPC.

---

# 28. Backpressure rules

The ring should represent real ownership/backpressure rather than become a silent packet sink.

## A2O producer

For multi-NF native mode, before dequeuing a source NF's TX ring at a configured handoff point, bound the dequeue budget by:

```text
A2O ring free slots
descriptor pool availability
```

For endpoint-direct mode, bound Port0 RX consumption when practical by the same downstream capacity.

If an unexpected enqueue still fails, drop safely and account it.

## A2O consumer

Do not dequeue more than:

```text
target ONVM RX ring free slots
available mbufs
IPC burst
```

If target service is restarting, leave packets in the IPC ring rather than prematurely converting and dropping them.

## O2A producer

Before creating new Slice-A frames, respect:

```text
O2A IPC ring capacity
descriptor availability
Slice-A free-frame reserve
```

Once an mbuf has been dequeued from an ONVM NF, an unexpected resource failure may result in a controlled drop. It must never result in a leaked mbuf or frame.

## O2A consumer

Do not dequeue more than:

```text
native holder availability
target native RX capacity
IPC burst
```

---

# 29. Cross-chain API ownership conventions

Every exported API needs explicit ownership documentation in its header.

Recommended convention:

```c
/*
 * Consumes every holder passed in.
 *
 * Success for an element:
 *   - IPC owns its Slice-A frame.
 *   - native holder is returned to holder pool.
 *
 * Failure for an element:
 *   - frame is reclaimed.
 *   - holder is returned.
 *
 * Caller must never use any input holder after this function returns.
 */
unsigned crosschain_export_a2o(...);
```

and:

```c
/*
 * Consumes every mbuf passed in.
 *
 * Success:
 *   - payload now exists in an IPC-owned Slice-A frame.
 *   - source mbuf is freed.
 *
 * Failure:
 *   - any temporary Slice-A frame/descriptor is reclaimed.
 *   - source mbuf is freed.
 *
 * Caller must never use any input mbuf after this function returns.
 */
unsigned crosschain_export_o2a(...);
```

This is preferable to a vague API returning a partial count while leaving the caller to guess which elements are still owned.

---

# 30. Statistics

Add a dedicated statistics struct with relaxed atomic counters consistent with the existing code style.

At minimum:

```c
struct crosschain_stats {
    uint64_t a2o_enqueued;
    uint64_t a2o_dequeued;
    uint64_t a2o_bytes;
    uint64_t a2o_ring_full;
    uint64_t a2o_desc_exhausted;
    uint64_t a2o_mbuf_exhausted;
    uint64_t a2o_import_drops;

    uint64_t o2a_enqueued;
    uint64_t o2a_dequeued;
    uint64_t o2a_bytes;
    uint64_t o2a_ring_full;
    uint64_t o2a_desc_exhausted;
    uint64_t o2a_frame_exhausted;
    uint64_t o2a_frame_reserve_blocked;
    uint64_t o2a_import_drops;

    uint64_t malformed_desc;
    uint64_t wrong_owner_slice;
    uint64_t hop_guard_rejects;

    uint64_t a2o_ring_high_water;
    uint64_t o2a_ring_high_water;
    uint64_t shutdown_desc_drained;
};
```

Print both human-readable and machine-readable JSON status, for example:

```json
{
  "crosschain_ready": true,
  "mode": "bidir",
  "a2o_depth": 0,
  "o2a_depth": 0,
  "a2o_enqueued": 123,
  "a2o_dequeued": 123,
  "o2a_enqueued": 456,
  "o2a_dequeued": 456
}
```

Keep these counters separate from physical Port0/Port1 RX/TX counters. An IPC handoff is not a physical transmit.

---

# 31. Initialization order

Current combined startup is:

```text
afxdp_early_init
rte_eal_init
afxdp_init
combined_dpdk_init
combined_onvm_control_init
combined_onvm_launch_and_wait
afxdp_run
```

Recommended new order:

```text
afxdp_early_init
rte_eal_init
afxdp_init
combined_dpdk_init
combined_onvm_control_init
combined_onvm_launch_and_wait
crosschain_ipc_init          <-- new
afxdp_run
```

Reasons for placing IPC init after ONVM readiness:

- both native chain topology and ONVM service topology are known;
- configured source/target stages can be fully validated;
- no packet can reach IPC before both sides are ready.

If IPC mode is `off`, `crosschain_ipc_init()` should be a no-op returning success and `ctx->crosschain` may remain `NULL`.

---

# 32. Cleanup order

Worker threads are joined by `afxdp_run()` before `afxdp_cleanup()`.

In `afxdp_cleanup()` use:

```text
1. crosschain_ipc_cleanup()
2. combined_onvm_control_cleanup()
3. afxdp_chain_teardown()
4. Port1 XSK/rings/mempool cleanup
5. Port0 XSK/rings
6. UMEM
7. hugepage mapping
```

IPC cleanup must occur while:

- Port0 Slice-A allocator still exists;
- native frame-validation table still exists;
- UMEM still exists.

## 32.1 Drain residual A2O descriptors

Each residual A2O descriptor owns one Slice-A frame.

For every descriptor still in `afxdp_to_onvm`:

```text
dequeue descriptor
validate Slice-A ownership
return frame through ctx->xsk_socket
return descriptor to desc_pool
increment shutdown drain counter
```

There is no native holder attached after a successful A2O enqueue, so do not attempt to free one.

## 32.2 Drain residual O2A descriptors

Same rule:

```text
dequeue descriptor
return its Slice-A frame through ctx->xsk_socket
return descriptor
```

The source mbuf was already freed on successful O2A enqueue.

## 32.3 Validation cleanup assertions

After both IPC rings are drained:

```text
rte_ring_count(a2o) == 0
rte_ring_count(o2a) == 0
rte_mempool_avail_count(desc_pool) == desc_pool_size
```

Under `AFXDP_VALIDATION`, scan Port0 frame-validation state and assert/report:

```text
no frame remains in AFXDP_FRAME_IPC_A2O
no frame remains in AFXDP_FRAME_IPC_O2A
```

Do **not** incorrectly require all Slice-A frames to be `FREE` at this point; some frames legitimately remain published on the AF_XDP Fill ring until XSK teardown.

---

# 33. Existing native chain teardown

Current `afxdp_chain_teardown()` drains native NF rings and reclaims holder frames via:

```c
afxdp_free_umem_frame(chain->xsk, holder->desc.umem_addr);
```

That remains correct because every O2A-imported native frame is deliberately allocated from Slice A.

This is another reason not to import a Slice-B frame directly into the native chain.

---

# 34. Files to modify

## `onvm/onvm_mgr/afxdp/onvm_afxdp_config.h`

Add:

- IPC ring/burst/pool sizing;
- Slice-A reserve;
- manager-reserved cross-chain flag constants if kept here.

## `onvm/onvm_mgr/afxdp/onvm_afxdp_types.h`

Add:

- `AFXDP_FRAME_IPC_A2O`;
- `AFXDP_FRAME_IPC_O2A`;
- forward declaration of `struct crosschain_ipc_ctx`;
- `ctx->crosschain`;
- cross-chain config fields.

## `onvm/onvm_mgr/afxdp/onvm_afxdp_frames.c`

Refactor/export the existing address canonicalization helper.

Do not change the fundamental per-slice free-ring ownership.

## `onvm/onvm_mgr/afxdp/onvm_afxdp.h`

Expose only the minimal frame-address validation helper needed by the IPC module.

## `onvm/onvm_mgr/afxdp/onvm_afxdp_chain.c`

Change native RX ring producer mode to MP/SC for arbitrary mid-chain IPC injection.

Keep native TX ring SP/SC.

## `onvm/onvm_mgr/afxdp/onvm_afxdp.c`

Add:

- O2A drain to Port0 ingress loop;
- poll-mode O2A eventfd;
- shared native-holder injection helper;
- A2O interception after configured native NF;
- cross-chain-aware simple-forward fast path;
- statistics;
- cleanup call.

Do not place cross-chain-specific payload-copy code directly into the main native hot path; keep it in the IPC module/helpers.

## `onvm/onvm_mgr/afxdp/onvm_combined_control.h/.c`

Add:

- enqueue-to-specific-service helper;
- target-service readiness/capacity helper;
- O2A interception in post-NF routing, or provide hooks used by the Port1 TX router.

Keep existing `combined_onvm_enqueue_ingress()` as service-1 wrapper.

## `onvm/onvm_mgr/afxdp/onvm_combined_dpdk.c`

Add:

- A2O importer execution to Port1 RX thread;
- A2O eventfd in poll set;
- O2A export path from Port1 manager routing;
- preserve existing physical Port1 TX for non-crossed packets.

## `onvm/onvm_mgr/main.c`

Initialize IPC after ONVM readiness and before `afxdp_run()`.

## `onvm/onvm_mgr/Makefile`

Add:

```text
afxdp/onvm_crosschain_ipc.c
```

to combined-mode sources.

## `onvm/onvm_nflib/onvm_common.h`

Reserve/document one manager-owned `onvm_pkt_meta.flags` bit for `CROSSCHAIN_DONE`.

Do not add a new action code in v1.

## `config/paper-combined.env`

Add disabled-by-default IPC settings, with test scripts overriding them.

## `onvm/onvm_mgr/afxdp/README.md`

Replace the statement that there is no runtime packet handoff with a description of:

- two IPC rings;
- descriptor ownership;
- Slice-A rule;
- one-hop guard;
- copy boundaries;
- configurable crossing points.

---

# 35. Suggested internal API

The exact names may differ, but keep responsibilities this narrow:

```c
int crosschain_ipc_init(struct afxdp_manager_ctx *ctx);
void crosschain_ipc_cleanup(struct afxdp_manager_ctx *ctx);

bool crosschain_should_a2o(const struct afxdp_manager_ctx *ctx,
                           uint16_t native_position,
                           const struct afxdp_pkt_holder *pkt);

bool crosschain_should_o2a(const struct afxdp_manager_ctx *ctx,
                           uint16_t service_id,
                           const struct rte_mbuf *pkt);

unsigned crosschain_export_a2o(
        struct afxdp_manager_ctx *ctx,
        uint16_t source_position,
        struct afxdp_pkt_holder **pkts,
        unsigned count);

unsigned crosschain_import_a2o(
        struct afxdp_manager_ctx *ctx,
        unsigned budget);

unsigned crosschain_export_o2a(
        struct afxdp_manager_ctx *ctx,
        uint16_t source_service,
        struct rte_mbuf **pkts,
        unsigned count);

unsigned crosschain_import_o2a(
        struct afxdp_manager_ctx *ctx,
        unsigned budget);

void crosschain_print_stats(const struct afxdp_manager_ctx *ctx,
                            bool json);
```

Avoid an API that lets arbitrary callers directly manipulate the directional rings without enforcing the ownership transitions.

---

# 36. Failure-path matrix

Codex must implement and test every row.

| Failure | Object(s) currently owned | Required action |
|---|---|---|
| A2O descriptor alloc fails | native holder + Slice-A frame | free frame, return holder |
| A2O ring full | descriptor + native holder + Slice-A frame | return descriptor, free frame, return holder |
| A2O malformed descriptor at consumer | descriptor + Slice-A frame | safely reclaim frame if owner/address valid; return desc; count error |
| A2O mbuf alloc fails after dequeue | descriptor + Slice-A frame | free Slice-A frame, return desc |
| A2O frame→mbuf copy fails | descriptor + Slice-A frame + mbuf | free mbuf, free frame, return desc |
| A2O target service disappears | descriptor remains in ring if detected before dequeue | leave queued; otherwise controlled drop/reclaim |
| O2A descriptor alloc fails | source mbuf | free mbuf/drop |
| O2A Slice-A reserve reached | source mbuf | free mbuf/drop or avoid dequeue where possible; count reserve block |
| O2A frame alloc fails | desc + mbuf | return desc, free mbuf |
| O2A mbuf→frame copy fails | desc + allocated Slice-A frame + mbuf | free frame, return desc, free mbuf |
| O2A ring full | desc + Slice-A frame + mbuf | free frame, return desc, free mbuf |
| O2A holder unavailable before dequeue | descriptor still in ring | leave queued |
| O2A bad descriptor after dequeue | desc + Slice-A frame | reclaim valid home frame, return desc |
| O2A target NF ring unexpectedly full | holder + Slice-A frame | free frame, return holder |
| shutdown with descriptor in either ring | desc + Slice-A frame | drain, free frame to Slice A, return desc |

Every failure branch must have one clear final owner or destroy every owned object exactly once.

---

# 37. Unit tests

Add a dedicated test target, preferably:

```text
tests/crosschain_ipc/
    Makefile
    main.c

scripts/test_crosschain_ipc.sh
```

Add the script to `scripts/validate_combined.sh`.

The test should create:

- fake/shared UMEM byte buffer;
- a small fake Slice-A `afxdp_socket_info`;
- Slice-A free-frame `rte_ring`;
- validation state array;
- DPDK mbuf pool;
- native holder pool/ring;
- IPC descriptor mempool;
- A2O and O2A rings.

No NIC is required for these tests.

## Test 1: A2O happy path

```text
native holder owns Slice-A frame
 -> export A2O
 -> holder is returned
 -> frame is NOT free yet
 -> descriptor exists on A2O ring
 -> import
 -> payload exactly matches generated bytes in mbuf
 -> Slice-A frame is returned
 -> descriptor pool restored
```

Verify state:

```text
NATIVE_NF -> IPC_A2O -> MBUF_COPY_SOURCE -> FREE
```

## Test 2: A2O ring full

Force zero ring capacity for new enqueue.

Verify:

- holder returned exactly once;
- frame returned exactly once;
- descriptor returned exactly once;
- no duplicate-return counter;
- no IPC frame remains.

## Test 3: A2O mbuf exhaustion

Exhaust `dpdk_mempool`.

Verify controlled drop and Slice-A reclaim.

## Test 4: O2A happy path

```text
mbuf
 -> allocate Slice-A frame
 -> copy
 -> O2A enqueue
 -> mbuf freed
 -> O2A import
 -> holder references same Slice-A address
 -> frame remains allocated/native-owned
```

Then simulate native drop and verify one frame return.

## Test 5: O2A ring full

Verify temporary frame and descriptor are both reclaimed and source mbuf is consumed once.

## Test 6: O2A frame exhaustion / reserve

Verify no descriptor leak and no mbuf leak.

## Test 7: wrong-slice descriptor

Construct a descriptor referencing Slice B.

Consumer must reject it and increment error accounting without returning the frame through the wrong allocator.

Do not "fix" this test by accepting Slice B.

## Test 8: RX address with `XDP_PACKET_HEADROOM`

Use:

```text
frame_base + XDP_PACKET_HEADROOM
```

Verify canonicalization and correct reclaim.

## Test 9: one-hop guard

A packet imported from the opposite chain must have `CROSSCHAIN_DONE`.

Verify that reaching the opposite handoff rule routes locally/physically instead of entering the IPC ring a second time.

## Test 10: mid-chain target

Use a 3-NF native chain and inject O2A into native position 1.

Verify it goes:

```text
target NF1 -> NF2
```

and does not run NF0.

Similarly inject A2O into ONVM service 2 and verify service 1 is skipped.

## Test 11: shutdown drain

Place descriptors on both IPC rings without consumers.

Call cleanup.

Verify:

```text
both ring depths == 0
descriptor pool full
no frame state IPC_A2O
no frame state IPC_O2A
no duplicate returns
no wrong-slice returns
```

## Test 12: concurrency stress

Run one producer and one consumer per directional ring for a large descriptor count.

Include a monotonically increasing validation sequence/cookie in test-only metadata.

Verify:

- no duplicate descriptor;
- no missing descriptor except intentionally injected drops;
- final pool counts restore;
- no invalid ownership transition.

---

# 38. Integration tests on the real host

All existing baseline validation must pass with:

```bash
AFXDP_CROSSCHAIN_MODE=off
```

before enabling the new path.

Then test four modes separately.

## A. A2O only

Example:

```text
Port0 generator
 -> Port0 RX
 -> native NF0
 -> A2O IPC
 -> ONVM service2
 -> Port1 TX
 -> generator-side Port1 link
```

Validate:

- packet observed on expected physical egress;
- native source NF counter increments;
- configured ONVM target NF counter increments;
- A2O enqueue/dequeue counts match;
- Port0 physical TX does not count that packet;
- Port1 physical TX does;
- payload is unchanged except final Ethernet reflection.

## B. O2A only

```text
Port1 generator
 -> ONVM service1
 -> O2A IPC
 -> native NF1
 -> Port0 TX
```

Validate the symmetric counters.

## C. Bidirectional simultaneous

Generate traffic on both physical links at the same time.

Verify both crossing paths make progress and neither direction starves.

## D. Saturation/backpressure

Drive enough traffic to fill an IPC ring.

Expected result:

- ring-full/backpressure counter rises;
- no wrong-slice returns;
- no duplicate returns;
- no illegal transitions;
- no process crash;
- no permanently lost descriptor pool capacity.

---

# 39. Validation under NF restart

The combined manager already supervises/restarts ONVM children.

Test an ONVM NF restart while A2O traffic is active.

Correct behavior:

1. `combined_onvm_service_ready()` becomes false.
2. A2O importer stops dequeueing for that unavailable target.
3. A2O descriptors remain ring-owned.
4. Once target service is ready again, import resumes.
5. If producers eventually fill the IPC ring, backpressure/drop occurs at the producer with correct frame reclaim.
6. No Slice-A frame is returned while a queued A2O descriptor still owns it.

Do not dequeue a descriptor, free its frame, and then attempt to "retry later" with the same descriptor.

---

# 40. Build gates

The implementation is not complete until all of these succeed:

```bash
# existing helper/unit gates
scripts/test_afxdp_units.sh
scripts/test_combined_mbuf.sh

# new gate
scripts/test_crosschain_ipc.sh

# current full validation
scripts/validate_combined.sh build
```

Build both:

```text
MODE=COMBINED
MODE=COMBINED VALIDATION=1
```

with the repository's existing `-Wall -Wextra -Werror`.

Do not weaken warnings to get the feature to compile.

---

# 41. Required validation counters after a clean run

For a correct normal run, these existing counters must remain zero:

```text
invalid_frame_returns
duplicate_frame_returns
wrong_slice_returns
illegal_frame_transitions
```

The new equivalent counters must also remain zero:

```text
malformed_desc
wrong_owner_slice
hop_guard_rejects   # unless deliberately fault-tested
```

Ring-full/resource counters are allowed to rise under an intentional saturation test, but the system must remain ownership-correct.

---

# 42. Packet-data-copy accounting

The resulting implementation should be described accurately.

## Native → ONVM cross

```text
native Slice-A frame
 -> descriptor-only IPC handoff
 -> one Slice-A -> rte_mbuf copy
 -> ONVM chain
```

The IPC ring itself is zero-copy.

## ONVM → native cross

```text
ONVM rte_mbuf
 -> one rte_mbuf -> Slice-A copy
 -> descriptor-only IPC handoff
 -> native chain zero-copy thereafter
```

Do not claim end-to-end zero-copy through the ONVM chain in this branch.

That would only become true after a separate redesign of the ONVM packet backing memory.

---

# 43. Important invariants to put directly in code comments

Codex should add comments near the implementation for these invariants:

```text
INVARIANT 1:
An IPC descriptor always owns exactly one Slice-A UMEM frame.

INVARIANT 2:
After successful rte_ring enqueue, the producer no longer owns the
descriptor or its frame.

INVARIANT 3:
A2O returns its Slice-A frame only after the payload has either been
successfully copied into an mbuf or the packet is intentionally dropped.

INVARIANT 4:
O2A frees the source mbuf only after the packet bytes have been copied
into a valid Slice-A frame; after successful ring enqueue, the IPC
descriptor is the sole owner of that frame.

INVARIANT 5:
A frame on an XSK TX ring is never returned by IPC code.

INVARIANT 6:
Cross-chain code never frees a Slice-A frame through the Port1/Slice-B
allocator.

INVARIANT 7:
Ethernet reflection occurs only at final physical egress.

INVARIANT 8:
Version 1 permits at most one cross-chain hop per packet.
```

---

# 44. Recommended implementation sequence for Codex

Implement in this order. Do not attempt the entire feature in one edit.

## Phase 1 — Types and ownership primitives

1. Add cross-chain config constants/types.
2. Add new frame states.
3. Refactor/export UMEM address canonicalization.
4. Add manager-reserved crossed flags.
5. Change native RX ring flags to MP/SC where required.
6. Build both release and validation binaries.

No packet routing changes yet.

## Phase 2 — IPC module

1. Add `onvm_crosschain_ipc.[ch]`.
2. Create descriptor pool.
3. Create A2O/O2A rings.
4. Add eventfds.
5. Add stats.
6. Implement cleanup/drain.
7. Add standalone unit tests for descriptor/frame ownership.

Do not connect it to live datapath yet.

## Phase 3 — O2A conversion

1. Implement mbuf → Slice-A → descriptor exporter.
2. Implement descriptor → native holder importer.
3. Add shared native injection helper.
4. Connect O2A importer to Port0 RX loop.
5. Add O2A eventfd to Port0 poll set.
6. Add ONVM source-stage interception.
7. Validate O2A only.

## Phase 4 — A2O conversion

1. Implement native holder → descriptor exporter.
2. Implement descriptor → mbuf importer.
3. Add enqueue-to-specific-ONVM-service helper.
4. Connect A2O importer to Port1 RX loop.
5. Add A2O eventfd to Port1 poll set.
6. Add native source-stage interception.
7. Make the native simple-forward fast path cross-chain aware.
8. Validate A2O only.

## Phase 5 — Bidirectional + one-hop guard

1. Preserve crossed flag across both representations.
2. Enable both rules simultaneously.
3. Run simultaneous traffic.
4. Verify there is no ping-pong loop.

## Phase 6 — Failure and shutdown validation

1. forced ring full;
2. descriptor exhaustion;
3. mbuf exhaustion;
4. Slice-A reserve;
5. wrong-slice descriptor;
6. NF restart;
7. shutdown with rings nonempty;
8. long-run validation.

## Phase 7 — Documentation and benchmark scripts

1. Update `README.md`.
2. Extend `paper-combined.env`.
3. Extend the traffic/capacity scripts with IPC mode and stage settings.
4. Emit cross-chain stats in result artifacts.
5. Keep legacy tests with IPC explicitly off.

---

# 45. Explicit "do not do this" list

Codex must not implement any of the following shortcuts:

### Do not pass a Slice-B frame into Port0 TX/CQ lifecycle

That violates the current socket-local ownership model.

### Do not call `afxdp_free_umem_frame(ctx->xsk_socket_dpdk, slice_a_addr)`

A cross-chain frame is Slice A in v1.

### Do not put an `rte_mbuf *` on the O2A IPC ring

That defeats the descriptor-based UMEM handoff and ties the native chain to ONVM representation.

### Do not put `afxdp_pkt_holder *` on the A2O IPC ring

The holder belongs to the native holder pool and must be returned immediately after successful A2O ownership transfer.

### Do not dereference UMEM directly in the existing post-`exec` ONVM secondary NFs

The current anonymous UMEM mapping is not a stable shared virtual mapping for them.

### Do not reflect Ethernet headers at IPC export

Reflection belongs to final physical egress only.

### Do not add a second producer to an SPSC native NF RX ring without changing the ring flags

Mid-chain O2A insertion requires MP-safe RX enqueue.

### Do not free an object merely because it was dequeued from the source chain

Ownership only changes after the destination representation/ring has safely accepted it.

### Do not silently fall back to ordinary physical egress when a mandatory configured IPC handoff fails

That changes service-chain semantics. Apply backpressure where practical; otherwise count and drop safely.

### Do not make IPC enabled by default

The existing branch must retain its baseline behavior unless explicitly configured.

---

# 46. End-to-end ownership walkthrough: A2O

Assume:

```text
handoff after native position 0
target ONVM service 2
```

Step by step:

```text
1. Port0 Fill owns Slice-A frame F.
2. NIC writes packet into F.
3. RX consumes descriptor.
4. FILL -> RX.
5. Native holder H is allocated.
6. H references F.
7. RX -> NATIVE_NF.
8. native NF0 processes H.
9. manager sees configured A2O boundary.
10. descriptor D is allocated.
11. D references F.
12. NATIVE_NF -> IPC_A2O.
13. D is successfully enqueued.
14. H is returned to holder pool.
15. A2O ring is sole software owner of F.
16. Port1 importer dequeues D.
17. IPC_A2O -> MBUF_COPY_SOURCE.
18. mbuf M is allocated.
19. packet bytes are copied F -> M.
20. M is now a complete independent packet representation.
21. F is returned to Port0/Slice-A free allocator.
22. D is returned to descriptor pool.
23. M is enqueued to ONVM service 2.
24. ONVM service 2 processes M.
25. packet eventually reaches ordinary Port1 physical egress.
26. combined_dpdk_tx allocates a Slice-B TX frame and copies M to it.
27. final Ethernet reflection occurs.
28. M is freed.
29. Slice-B frame is submitted to Port1 TX.
30. Port1 CQ returns Slice-B frame to Slice-B allocator.
```

At no point do Slice A and Slice B ownership rules mix.

---

# 47. End-to-end ownership walkthrough: O2A

Assume:

```text
handoff after ONVM service 1
target native position 1
```

Step by step:

```text
1. Port1 NIC receives into Slice-B frame B.
2. combined_dpdk_rx copies B -> mbuf M.
3. B is returned to Slice-B allocator.
4. M enters ONVM service 1.
5. service 1 returns M to manager.
6. manager sees configured O2A boundary.
7. descriptor D is allocated.
8. Slice-A frame A is allocated from Port0 allocator.
9. packet bytes are copied M -> A.
10. ALLOCATED -> IPC_O2A.
11. D references A.
12. D is successfully enqueued to O2A ring.
13. M is freed.
14. O2A ring is sole owner of A.
15. Port0 importer allocates holder H.
16. importer dequeues D.
17. H is populated with A address/length.
18. IPC_O2A -> NATIVE_NF.
19. D is returned to descriptor pool.
20. H is enqueued directly to native target position 1.
21. native NF1 processes H.
22. remaining native chain executes.
23. final native egress calls afxdp_submit_egress.
24. Ethernet reflection occurs exactly once.
25. NATIVE_NF -> TX.
26. H is returned to holder pool after TX descriptor submission.
27. kernel owns A while TX is outstanding.
28. Port0 CQ reports A.
29. TX -> COMPLETION.
30. A returns to Slice-A free allocator.
```

The mbuf and Slice-A frame overlap in lifetime only while the exporter is copying/preparing the new representation. After successful enqueue, only the Slice-A representation survives.

---

# 48. Definition of done

The feature is complete only when all of the following are true:

- [ ] Existing `Combined-Architecture` mode behaves exactly as before with IPC off.
- [ ] A2O can hand off after an arbitrary configured native NF position.
- [ ] A2O can enter an arbitrary configured ONVM service.
- [ ] O2A can hand off after an arbitrary configured ONVM service.
- [ ] O2A can enter an arbitrary configured native NF position.
- [ ] Bidirectional simultaneous transfer works.
- [ ] A packet cannot cross more than once in v1.
- [ ] IPC rings carry descriptors only.
- [ ] Every IPC-owned UMEM frame is Slice A.
- [ ] No Slice-A frame is ever freed through Slice-B allocator.
- [ ] No Slice-B frame enters Port0 native TX/CQ ownership.
- [ ] A2O returns the native holder immediately after successful IPC transfer.
- [ ] A2O returns the Slice-A frame only after copy/drop at the consumer.
- [ ] O2A frees the source mbuf exactly once.
- [ ] O2A keeps the Slice-A frame until native drop or Port0 TX completion.
- [ ] MAC reflection occurs once, at final physical egress.
- [ ] Native RX rings are MP-safe for arbitrary IPC insertion.
- [ ] Poll mode wakes promptly for IPC-only traffic.
- [ ] IPC shutdown drains both rings.
- [ ] Descriptor pool returns to full capacity after cleanup.
- [ ] No frame remains in an IPC state after IPC cleanup.
- [ ] Existing validation ownership counters remain zero during normal runs.
- [ ] New unit tests and existing validation scripts pass with `-Werror`.
- [ ] README and experiment scripts describe the real copy/ownership semantics accurately.

---

# 49. Final architectural summary

The correct first implementation is:

```text
                         ┌─────────────────────────────┐
                         │       Unified UMEM          │
                         │                             │
                         │  Slice A          Slice B   │
                         │  native + IPC     Port1 HW  │
                         └──────┬───────────────┬──────┘
                                │               │
                    O2A creates │               │ Port1 RX/TX
                    Slice-A     │               │
                    frames      │               │
                                │               │
       ┌────────────────────────▼───┐      ┌────▼────────────────────┐
       │ Native AF_XDP NF chain     │      │ ONVM/DPDK chain         │
       │ afxdp_pkt_holder + Slice A │      │ rte_mbuf                │
       └───────────┬────────────────┘      └───────────┬─────────────┘
                   │                                   │
             A2O export                          O2A export
             same Slice-A                       mbuf -> Slice-A
                   │                                   │
                   ▼                                   ▼
       ┌───────────────────┐               ┌───────────────────┐
       │ A2O rte_ring      │               │ O2A rte_ring      │
       │ crosschain_desc * │               │ crosschain_desc * │
       └─────────┬─────────┘               └─────────┬─────────┘
                 │                                   │
        Slice-A -> mbuf                     desc -> native holder
                 │                                   │
                 ▼                                   ▼
            ONVM target                         native target
```

The key ownership principle is simple:

> **The ring does not merely pass an address. A successful ring enqueue transfers exclusive ownership of the referenced Slice-A frame to the IPC transport.**

Everything else—frame states, descriptor pool, importer behavior, failure handling, shutdown draining, and validation—must be implemented around that rule.
