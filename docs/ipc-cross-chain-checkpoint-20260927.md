# Cross-chain IPC implementation checkpoint — 2026-09-27

Branch: `cross-chain-communication`

Validated head before this document update: `b744497b577b5a7b39223f527e0446aed3108065`

## Implemented and committed

- `466780b` — ownership states, configuration types, and one-hop metadata bits.
- `d8dca87` — bidirectional descriptor transport, conversion boundaries,
  service targeting, polling/eventfd integration, statistics, and cleanup.
- `10689ad` — production-backed IPC ownership unit harness and validation gate.
- `3f72022` — state-checked failure reclamation, complete JSON counters, and
  bounded invalid-target cleanup.
- `1ffabb8` — disabled-by-default runtime profile, mode-aware evidence scripts,
  and architecture documentation.
- `c22f538` — multi-stage native A2O interception and backpressure-aware router.
- `39f5697` — descriptor exhaustion, holder starvation, and malformed-hop tests.
- `bfdb8e5` — initial resumable implementation checkpoint.
- `14bf6db` — manager-visible O2A boundaries plus topology-aware live gates.
- `b744497` — reproducible ONVM restart testing while cross-chain load is active.

The implementation supports `off`, `a2o`, `o2a`, and `bidir` modes. IPC
descriptors exclusively own Slice-A frames, packet bytes are copied only at the
ONVM representation boundary, RX injection rings are multi-producer, and final
Ethernet reflection remains at physical egress. The configured O2A source
service returns packets to the manager before ordinary `TONF` routing, while
other services retain the NF-side fast path.

## Final clean-tree validation

A fresh `git archive` of `b744497`, with only the already-present DPDK submodule
tree linked in, passed the complete non-installing gate:

```text
scripts/test_afxdp_units.sh                         PASS
scripts/test_combined_mbuf.sh                       PASS
scripts/test_crosschain_ipc.sh                      PASS
BPF clean/build                                     PASS
MODE=COMBINED release build                         PASS
MODE=COMBINED VALIDATION=1 build                    PASS
ONVM helper and NFLib builds                        PASS
simple_forward and bridge NF builds                 PASS
```

Evidence directory for that disposable run:
`/tmp/afxdp-crosschain-final.hR7rOG/logs/stage-final/head-b744497-rerun`.

## Live low-rate validation

All four modes passed through `scripts/run_combined_traffic_gate.sh`. The O2A
and bidirectional runs used a two-NF native chain and explicit NUMA-local EAL
main lcore so O2A could enter native position 1.

| Mode | Relevant measured deltas | Result |
|---|---|---|
| `off` | Port0 RX/TX 10/10; Port1 RX/TX 12/12 | PASS |
| `a2o` | A2O enqueue/dequeue 10/10; Port1 TX 21 | PASS |
| `o2a` | O2A enqueue/dequeue 14/14; Port0 TX 23 | PASS |
| `bidir` | A2O 5/5; O2A 10/10; Port0 TX 7; Port1 TX 5 | PASS |

Every normal-mode run ended with zero frame ownership errors, malformed
descriptors, wrong-slice descriptors, hop-guard rejects, resource exhaustion,
import drops, and kernel/manager drop counters. Both IPC depths returned to
zero and the expected source/target NF counters advanced.

## Saturation and backpressure

A guarded three-second, 64-byte-wire-frame bidirectional capacity phase offered
approximately 5.412 Mpps to Port0 and 5.200 Mpps to Port1. It demonstrated:

```text
A2O enqueued/dequeued       1,604,106 / 1,604,106
A2O ring-full               3,122
A2O ring high-water         8,192 (full)
O2A enqueued/dequeued       136 / 136 during measured phase
O2A reserve blocked         557,019 by final shutdown snapshot
final A2O/O2A depth         0 / 0
malformed/wrong-slice/hop   0 / 0 / 0
```

This confirms producer-side reclaim when the A2O ring is full and preservation
of the Port0 hardware-RX reserve under O2A pressure. The manager remained alive
and all queued descriptors drained.

## ONVM restart under active A2O load

`AFXDP_CAP_RESTART_SERVICE=2` now makes the capacity harness terminate and
supervise-restart the configured service while pktgen remains active. The live
test replaced service-2 PID 1685225 with PID 1685318 and observed a new ready
instance. During the outage/pressure interval:

```text
A2O ring high-water         8,192 (full)
A2O final enqueue/dequeue   1,204,954 / 1,204,954
A2O final depth             0
A2O ring-full               2,098,537
A2O import drops            32 (target-ring race under simultaneous load)
malformed/wrong-slice/hop   0 / 0 / 0
```

The temporary 8,192-descriptor backlog remained ring-owned, traffic resumed
after the replacement became ready, and the ring fully drained. The 32 import
drops follow the documented post-dequeue target-ring-full failure path; their
frames and mbufs were reclaimed without ownership errors.

## Host restoration and workspace preservation

After every live run:

- both DUT NICs had no XDP program attached;
- DUT combined channel counts were restored to 1;
- NUMA-node-3 2 MiB hugepages were restored to 1024;
- no manager or test NF process remained;
- generator addresses and pre-existing pktgen module state were preserved.

Pre-existing user modifications in the AF_XDP datapath, kernel program, frame
allocator, `config/paper-combined.env`, the dirty DPDK submodule, and unrelated
untracked evidence files remain outside all cross-chain commits.

## Completion state

The implementation, normal traffic matrix, intentional saturation/backpressure,
under-load NF restart, ownership cleanup, and required build gates are complete.
No packages or libraries were installed.
