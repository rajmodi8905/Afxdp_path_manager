# Final native ONVM-parity throughput test — 2026-09-26

This checkpoint supersedes the stopping state in
`docs/native-performance-checkpoint-20260926.md`.

## Retained configuration

- AF_XDP RX/TX batch: 256 packets
- Native NF ring burst: 256 holders
- Native NF RX/TX rings: 16,384 entries
- Native ring concurrency: multi-producer/single-consumer (`RING_F_SC_DEQ`),
  matching the ONVM NF queues
- Native TX wakeup: `sendto(MSG_DONTWAIT)` after every newly published XSK TX
  burst
- Packet representation between native NFs: `afxdp_pkt_holder *`; packet data
  remains in the original UMEM frame

Build evidence: `logs/stage-9/onvm-parity-final-20260926-release-build/`

Final manager SHA-256:
`2373e316563f80f35c781848f033ed6122623f02f269edf93cf5a4ef30d1971c`

## Test conditions

- Four zero-delay kernel-pktgen threads per physical link
- pktgen burst 32
- Simultaneous independent traffic on Port 0 and Port 1
- Ten seconds per frame size
- Release manager, AF_XDP zero-copy, busy polling
- Port 0: native AF_XDP chain
- Port 1: two-NF ONVM chain

## One native NF — Port 0

Evidence: `logs/stage-9/onvm-parity-final-1nf-20260926-capacity/`

| Wire frame | Offered Mpps | Manager RX Mpps | Manager TX Mpps | TX Gb/s | NIC out-of-buffer | Native ring-full drops |
|---:|---:|---:|---:|---:|---:|---:|
| 64 B | 5.662 | 1.229 | 1.238 | 0.594 | 43,892,384 | 0 |
| 128 B | 4.884 | 0.990 | 0.990 | 0.983 | 38,609,514 | 0 |
| 512 B | 3.316 | 0.992 | 0.999 | 4.061 | 22,991,906 | 0 |
| 1024 B | 4.733 | 1.035 | 1.043 | 8.510 | 36,618,153 | 0 |

The 64-byte result improved from 1.023 to 1.238 Mpps versus the reduced
64/2,048 per-burst-kick experiment, but it remains well below the historical
4.949 Mpps result.

## Two native NFs — Port 0

Evidence: `logs/stage-9/onvm-parity-final-2nf-20260926-capacity/`

| Wire frame | Offered Mpps | Manager RX Mpps | Manager TX Mpps | TX Gb/s | NIC out-of-buffer | Native ring-full drops |
|---:|---:|---:|---:|---:|---:|---:|
| 64 B | 3.173 | 0.593 | 0.596 | 0.286 | 25,531,540 | 0 |
| 128 B | 4.993 | 0.550 | 0.549 | 0.545 | 44,504,074 | 0 |
| 512 B | 6.186 | 0.471 | 0.473 | 1.924 | 56,767,428 | 0 |
| 1024 B | 6.732 | 0.399 | 0.401 | 3.272 | 62,906,918 | 0 |

Compared with the reduced 64/2,048 experiment, two-NF TX improved from 0.323
to 0.596 Mpps at 64 B and from 0.303 to 0.549 Mpps at 128 B.  The parity
configuration is retained because this is a substantial measured improvement,
although it remains far below the simultaneous ONVM chain (about 2.6 Mpps).

## Finding

The full parity change improves two-NF batching but does not fix the endpoint
bottleneck.  Native ring-full drops remained zero, while Port 0 recorded
23–63 million NIC out-of-buffer events per phase.  The next investigation, if
resumed later, should therefore target mlx5 AF_XDP Fill-ring/UMEM replenishment
and NAPI scheduling rather than further native rte_ring size changes.
