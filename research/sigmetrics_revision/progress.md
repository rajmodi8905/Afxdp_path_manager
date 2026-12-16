# SIGMETRICS 2027 progress

One-day scope agreed 2026-12-16. P0 packages only, with existing measurements reused. See the [claim ledger](claim_ledger.csv) and [decision](final_review.md).

| Package | Implementation and execution | Gate status |
|---|---|---|
| E0 | Verified release and evidence checksums. Rebuilt locally and ran unit tests. Regenerated the archived paper outputs. Independently audited 320 groups and inventoried 4,967 attempts. Corrected PDF checksum and DPDK checkout metadata. [Report](campaigns/e0-archive/report.md) | Archived anchors verified; new anchor reruns omitted per scope. |
| C0 | Audited the ownership transitions and sources, ran exact tag-clear failure injection and both IPC-direction 1514-byte tests. [Transition matrix](ownership_transition_matrix.md) | Known frame leak window reproduced. Recovery restricted to best effort. Full deterministic matrix and allocator resilience remain open. |
| E1 | Reconciled 56 archived O2A runs and found the dominant observed loss site at DUT ingress receive-buffer unavailability. Archived exact source counters and produced a reproducible figure. [Report](campaigns/e1-historical/report.md) | Partial. Starvation cause, independent intervention and broader systems remain open. |
| E2 | Reused identical-build 64/1024 B confirmations and interleaved common-load trials. Recomputed paired effects. [Controls](baseline_comparison.md#e2--copy-versus-transfer) | Conditional crossover verified. Mechanism, same-build size sweep and session repeat remain open. |
| E3 | Checked simpler callback/worker adapter, versioned AF_XDP and virtio-user references, removed generalized legacy KNI claims. [Controls](baseline_comparison.md#e3--mechanism-and-alternative) | Partial. Modern alternatives lack measured mixed-workload comparison. |
| E4 | Inspected classifier and verified scope of pass-through and mlx5 steering. [Controls](baseline_comparison.md#e4--linux-coexistence) | Open. No qualified simultaneous Linux/NF co-load records. |
| E5 | Verified earlier realistic-NF oracle and A2O/O2A hardware gates. Added local both-direction MTU-size validation. [Controls](baseline_comparison.md#e5--workloads-and-mtu) | Functional scope established. Realistic throughput, A2O PDR and physical MTU remain open. |
| E6 | Reused corrected legacy PMD and FLASH data. Inspected author paper and versioned docs and tracked failed multi-NF attempts. [Controls](baseline_comparison.md#e6--single-kind-references) | Partial. Matched multi-NF FLASH and modern PMD measurements remain open. |
| R1 | Revised manuscript and added evidence/decision/compliance records. Original draft kept as source input. | Review draft delivered; submission readiness unresolved. |
| M1, E7, C1, E8, E9 | Outside one-day scope. | Deferred. |
