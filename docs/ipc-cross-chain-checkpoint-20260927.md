# Cross-chain IPC implementation checkpoint — 2026-09-27

Branch: `cross-chain-communication`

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

The committed implementation supports `off`, `a2o`, `o2a`, and `bidir` modes.
IPC descriptors exclusively own Slice-A frames, payload bytes are copied only
at the ONVM representation boundary, RX injection rings are multi-producer,
and final Ethernet reflection remains at physical egress.

## Reproducible validation completed

A clean `git archive HEAD` tree, with only the existing local DPDK submodule
linked in and no dirty workspace files, passed:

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

The full command was run with `AFXDP_CROSSCHAIN_MODE=off` and the repository's
existing `CONFIG_RTE_LIBRTE_MLX5_PMD=n` command-scope override. Nothing was
installed.

## Preserved workspace state

Pre-existing modifications in the AF_XDP datapath, kernel program, frame
allocator, capacity sizing/profile, the dirty DPDK submodule, and unrelated
untracked evidence files were not included in these commits. The cross-chain
commits were staged in isolation from those changes.

## Live-host validation still requiring explicit approval

The remaining plan items are runtime tests on the physical links:

1. Baseline traffic with `AFXDP_CROSSCHAIN_MODE=off`.
2. A2O-only traffic after native stage 0 into ONVM service 2.
3. O2A-only traffic after service 1 into a two-NF native chain position 1.
4. Simultaneous bidirectional traffic and one-hop guard verification.
5. Intentional saturation/backpressure and ONVM NF restart behavior.

The guarded scripts temporarily change NUMA-local hugepages, mount hugetlbfs,
attach XDP, change DUT channel counts, add generator addresses/neighbors, and
may load/use kernel pktgen. They contain cleanup/restoration logic, but these
are intentionally not run until the user approves those host mutations.
