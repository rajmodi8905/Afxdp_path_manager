# Native AF_XDP performance checkpoint — 2026-09-26

## Stopping state

The final TX-kick experiment did not improve Port 0 and was reverted.  The
manager was rebuilt from the restored source and all release-build checks
passed.

- Final binary: `onvm/onvm_mgr/build/onvm_mgr_combined`
- SHA-256: `b7cf4699a440c08067a2cd754901896a8c755cd20cfabcbc794d44f16ebb2cf9`
- Final build evidence: `logs/stage-9/post-final-revert-20260926-release-build/`
- Tested experiment build evidence: `logs/stage-9/final-tx-kick-20260926-release-build/`

## Measured server cache topology

- L1 data: 32 KiB private per core, 8-way, 64-byte cache line
- L1 instruction: 32 KiB private per core
- L2: 512 KiB private per core, 8-way
- L3: 16 MiB shared by each two-core pair on NUMA node 3

The tested native configuration used a 64-packet AF_XDP/NF burst and
2,048-entry native rte_rings.  A ring's 2,048 pointer slots occupy 16 KiB,
while its packet-holder working set resides in L2/L3.  Earlier measured trials
with larger 128/256 bursts and 8,192-entry rings did not recover the historical
one-NF rate; batching helped two-NF throughput somewhat but did not remove the
dominant ingress starvation.

ONVM creates its 16,384-entry NF queues with multi-producer/single-consumer
semantics (`RING_F_SC_DEQ`).  Each native linear-chain boundary has exactly one
producer and one consumer, so it currently uses the equivalent single-consumer
side plus `RING_F_SP_ENQ`.  Forcing ONVM's multi-producer enqueue primitive onto
that fixed SPSC topology would add producer synchronization without adding
concurrency.  It was therefore not retained as a performance change; the
measured native ring-full count was already zero.

## Final experiment

The experiment changed native AF_XDP egress from kicking mlx5 only when the
outstanding-TX count changed from zero to nonzero to kicking after every newly
published TX burst.  It was tested with four zero-delay pktgen threads per
port, pktgen burst 32, simultaneous traffic on both links, ten seconds per
wire-frame size, release mode, and zero-copy AF_XDP.

### One native NF on Port 0

Evidence: `logs/stage-9/final-tx-kick-1nf-20260926-capacity/`

| Wire frame | Offered Mpps | Manager RX Mpps | Manager TX Mpps | TX Gb/s | NIC out-of-buffer | Native ring-full drops |
|---:|---:|---:|---:|---:|---:|---:|
| 64 B | 3.781 | 1.022 | 1.023 | 0.491 | 27,363,767 | 0 |
| 128 B | 4.463 | 0.985 | 0.982 | 0.974 | 34,699,525 | 0 |
| 512 B | 5.330 | 1.048 | 1.048 | 4.260 | 42,807,462 | 0 |
| 1024 B | 6.444 | 1.070 | 1.076 | 8.778 | 53,387,013 | 0 |

### Two native NFs on Port 0

Evidence: `logs/stage-9/final-tx-kick-2nf-20260926-capacity/`

| Wire frame | Offered Mpps | Manager RX Mpps | Manager TX Mpps | TX Gb/s | NIC out-of-buffer | Native ring-full drops |
|---:|---:|---:|---:|---:|---:|---:|
| 64 B | 5.959 | 0.324 | 0.323 | 0.155 | 56,349,720 | 0 |
| 128 B | 7.043 | 0.300 | 0.303 | 0.300 | 66,904,901 | 0 |
| 512 B | 5.752 | 0.305 | 0.308 | 1.250 | 54,030,215 | 0 |
| 1024 B | 5.125 | 0.323 | 0.323 | 2.636 | 48,061,475 | 0 |

## Conclusion and next investigation point

This experiment did not meet the historical one-NF target and made no
substantial improvement, so it was reverted.  The two-NF run had no native
rte_ring-full drops while the NIC reported 48–67 million out-of-buffer events
per phase.  Thus increasing native ring capacity or changing rte_ring
producer/consumer flags is not supported as the primary fix by this evidence:
packets are being lost before admission to NF1.  Resume investigation at mlx5
AF_XDP RX/FILL/CQ scheduling and UMEM replenishment, using kernel/NAPI profiling
and descriptor-ownership traces; do not repeat the reverted TX-kick variant.
