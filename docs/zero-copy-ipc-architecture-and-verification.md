# Zero-copy AF_XDP <-> ONVM/DPDK IPC: architecture and verification status

**Update (2 Dec 2026): implemented and benchmarked.** The open items in section 6 were tested in `tests/zc_proof/checkpoints.md`; the implementation, tests and before/after benchmarks are in `docs/zero-copy-implementation-results.md`. The status diagram in section 5 below is the pre-implementation state.

Companion to `ipc_zero_copy_final_plan.md` (the work plan). This page shows the target architecture with diagrams and states, without overclaiming, what is proven and what is still to be verified.

Diagram colors: blue = traffic generator/external, green = runtime workers and NFs, orange = NIC/kernel/AF_XDP rings, red = memory and queues, purple = control/validation. Mermaid validation was not run (no Mermaid CLI is installed here); render the diagrams before publishing.

## 1. The idea in one picture

Every UMEM frame gets one permanent mbuf header (a pinned external-buffer mbuf). Crossing between chains passes the mbuf pointer. The payload stays in the frame.

```mermaid
flowchart LR
    gen0["Generator 0"] --> nic0["NIC port 0"]
    gen1["Generator 1"] --> nic1["NIC port 1"]
    subgraph MGR["Combined manager"]
        direction LR
        xsk0["XSK 0 rings"]
        xsk1["XSK 1 rings"]
        native["Native chain, holders: addr and len"]
        onvm["ONVM chain, mbuf pointers"]
        a2o["A2O ring"]
        o2a["O2A ring"]
        xsk0 --> native
        native --> a2o
        a2o --> onvm
        onvm --> o2a
        o2a --> native
        xsk1 --> onvm
    end
    umem[("UMEM in a DPDK memzone\n2 x 32768 frames, one pinned mbuf each")]
    nic0 --> xsk0
    nic1 --> xsk1
    native -.-> umem
    onvm -.-> umem
    nfs["ONVM NF processes: stock secondaries"]
    onvm --> nfs
    nfs -.-> umem

    classDef ext fill:#dbeafe,stroke:#2563eb,color:#111
    classDef run fill:#dcfce7,stroke:#16a34a,color:#111
    classDef net fill:#ffedd5,stroke:#ea580c,color:#111
    classDef mem fill:#fee2e2,stroke:#dc2626,color:#111
    class gen0,gen1 ext
    class native,onvm,nfs run
    class nic0,nic1,xsk0,xsk1 net
    class umem,a2o,o2a mem
```

## 2. A2O: native chain to ONVM chain

```mermaid
sequenceDiagram
    participant N as Native NF
    participant M as Manager
    participant R as A2O ring
    participant F as ONVM NF
    N->>M: holder addr and len, frame still in UMEM
    M->>M: M = frame_mbuf[idx], set data_off, data_len, meta
    M->>R: enqueue mbuf pointer
    R->>F: same mbuf pointer via NF rx_q
    Note over N,F: no mbuf alloc, no payload copy, no frame free
```

## 3. O2A: ONVM chain back to native chain

```mermaid
sequenceDiagram
    participant F as ONVM NF
    participant M as Manager
    participant N as Native stage
    participant X as XSK 0 TX
    F->>M: mbuf on tx_q, same frame
    M->>M: guards, addr = buf_addr - umem_base + data_off
    M->>N: new holder with that addr and len
    N->>X: TX descriptor for the same frame
    X-->>M: CQ completion, frame returns to its home pool
    Note over F,X: no Slice-A frame allocated, no copy
```

## 4. Frame ownership states

```mermaid
stateDiagram-v2
    [*] --> Free
    Free --> Allocated: alloc from slice pool
    Allocated --> Fill: posted to fill ring
    Fill --> Rx: NIC receives
    Rx --> Native: native chain
    Rx --> DpdkOwned: Port 1 to NF
    Native --> DpdkOwned: A2O
    DpdkOwned --> Native: O2A
    Native --> Tx: submit TX
    DpdkOwned --> Tx: Port 1 egress
    Tx --> Free: CQ completion
    DpdkOwned --> Free: NF drops or frees mbuf
```

Rule that the state table must enforce: a frame is in exactly one state. Any frame seen in two places at once is a bug, and Phase 0 showed one unexplained case of that (section 6, item 7).

## 5. What is proven today

```mermaid
flowchart TB
    p0["Phase 0 hardware gates: PASSED"]
    g1["G0.1 pinned mbufs over DPDK memory shared with a secondary process"]
    g2["G0.2 UMEM over DPDK memory, zero-copy bind on both ports, RX lands in it"]
    g3["G0.3 cross-slice TX with exact CQ completion"]
    p0 --> g1
    p0 --> g2
    p0 --> g3
    code["Manager code changes: NOT STARTED, all four copies still present"]
    classDef ok fill:#dcfce7,stroke:#16a34a,color:#111
    classDef todo fill:#fee2e2,stroke:#dc2626,color:#111
    class p0,g1,g2,g3 ok
    class code todo
```

This shows the mechanism is feasible on this hardware. It does not show the manager is zero-copy.

## 6. What is left to verify

**Can we say "100% zero copy everywhere"? No.** A defensible final claim is: *no userspace payload copies after UMEM admission, for supported packet shapes, on the four routes, verified by the methods below.* Reasons the stronger claim is not available:

| # | Open item | Why it is not covered yet | How it will be closed |
|---|---|---|---|
| 1 | Full scale | Gates used 4096 frames (16 MiB). Real setup is 65536 frames (256 MiB) and two 32768-mbuf pools, with the larger hugepage reservation | Repeat G0.1-G0.3 at full size; startup bijection assert |
| 2 | Real NF binaries | Only a test program played the NF. `simple_forward` and `bridge` and `nflib` have not run against a pinned pool | Run both NFs end to end; audit nflib and manager code for stock-mbuf assumptions (alloc, clone, prepend, pool stats) |
| 3 | Unsupported packet shapes | Multi-segment, cloned, indirect or oversized (over 1024 B) packets cannot stay zero-copy; they are rejected | Guards with `unsupported_mbuf` counters; state the supported shapes in the paper |
| 4 | Other NFs | "Everywhere" would include any NF that clones, chains or reallocates mbufs; none of those are zero-copy-safe here | Document the NF contract; test that violations are dropped, not copied |
| 5 | Races under load | Frame ownership across threads, mempool caches and CQ reclaim by a different thread are not exercised | Stress and soak tests with the global frame-state table and per-slice conservation check |
| 6 | Kernel and driver | Zero-copy bind succeeded at bind time. Copy or skb mode, other NICs, or other drivers would copy in the kernel | Report bind mode per socket; claim only for mlx5 zero-copy |
| 7 | Unexplained anomaly | With the socket order swapped, a port-1 RX frame landed in the Slice-A frame port 0 had just used | Reproduce and explain; keep the manager's port-0-first order; state table must flag double ownership |
| 8 | Missed copy sites | A copy outside the four known places would be invisible to counters | Strict build that fails to link if `combined_copy_*` is used; grep audit; independent runtime check of `memcpy` callers on the datapath |
| 9 | Frame identity | Counters alone cannot prove the same bytes travel | Pointer-identity test on all four routes: same address, same cookie, mutation visible downstream |
| 10 | Failure paths | NF crash can leak frames; restart, shutdown and ring-full paths change ownership | Crash and restart under load, quiescent leak audit, shutdown-order tests |
| 11 | Performance | No throughput or latency claim exists; the allocator change may shift native-only numbers | `ring` vs `mbuf` allocator A/B gate before any performance statement |

## 7. Evidence ladder for the paper claim

```mermaid
flowchart LR
    a["Counters read zero"] --> b["Source grep clean"]
    b --> c["Strict build, copy helpers removed"]
    c --> d["Pointer-identity test on 4 routes"]
    d --> e["Independent runtime check, no payload memcpy on datapath"]
    classDef c1 fill:#ede9fe,stroke:#7c3aed,color:#111
    class a,b,c,d,e c1
```

Each step is stronger than the one before it. The claim should cite the last step that was actually run.
