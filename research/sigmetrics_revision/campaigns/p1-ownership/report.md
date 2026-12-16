# P1 · Deferred drop: closing the NF drop-path frame leak

## Defect (reproduced by C0)
`onvm_pkt_drop` cleared the frame's owner tag and then called `rte_pktmbuf_free`. A `SIGKILL` between the two left a frame that no tag, ring or pool held: a permanent leak. Reversing the order is no fix: a frame already back in its home pool but still tagged with the dead NF would be returned a second time by the recovery sweep. The failed-enqueue paths (`onvm_pkt_enqueue_tx_thread`, `onvm_nflib_return_pkt_bulk`) had the same clear-then-free sequence.

## Correction (smallest change consistent with the ownership architecture)
While the manager's frame-recovery memzone exists, an NF never returns a UMEM frame to its pool itself:
- A dropped packet keeps its owner tag, gets `action = DROP`, and waits in a process-private buffer (`onvm/onvm_nflib/onvm_pkt_common.c`, `XPM_DROP_BUF_SIZE` = 1024 per NF instance).
- The NF publishes the buffer on its own `tx_q` once per loop iteration, and earlier if the buffer fills (then it waits for room).
- The manager already consumes every NF's `tx_q`: it clears the tag on dequeue and frees `DROP` packets (`onvm_combined_control.c`). These intentional drops are no longer counted as manager `tx_drop`; the NF counts them as before.
- All library drop paths go through this: action `DROP`, no route or destination, a stopped destination, a full destination ring, and a full `tx_q`.

Invariant: at every instant a frame the NF held is either tagged with the NF and on no ring (the recovery sweep frees it once), or published on a ring (the stopped-NF drain frees it once). No new shared state, no new recovery step: the existing sweep and drain rules (`stop_nf`, `sweep_owned_frames`, `drain_packet_ring`) cover it. Without the recovery memzone (stock manager), behaviour is unchanged.

## Deterministic local reliability tests
`tests/nf_drop_recovery` (run by `scripts/test_nf_drop_recovery.sh` and `make test`):
- compiles the production `onvm_pkt_common.c` unchanged;
- uses real DPDK rings in shared memory and NF child processes;
- stops each child with `SIGSTOP` at an exact step of the drop path, then `SIGKILL`s it;
- has the parent apply the manager's recovery rules.

The test checks that every frame the NF held returns to its home pool exactly once, and that a live peer NF's frames are untouched.

| Case | Result |
|---|---|
| Legacy order, killed between tag clear and free (control) | leak reproduced (1/1 frames) |
| Deferred: killed after the first drop is buffered | 40/40 returned once |
| Deferred: killed with all drops buffered | 30/30 |
| Deferred: killed before the `tx_q` enqueue | 40/40 |
| Deferred: killed after the enqueue published, before buffer compaction | 40/40 |
| Deferred: killed mid-run with periodic flushes | 100/100 |
| Deferred: `tx_q` full, remainder held privately | 40/40 |
| Deferred: buffer full forces a flush, killed before / after it | 100/100, 100/100 |
| Deferred: completed and consumed, NF dies later | 200/200, no second return |
| Restart: new instance drops the recovered frames again | 100/100 |
| Random `SIGKILL` while the manager consumes concurrently, 5,000 iterations (4,710 killed mid-run) | 0 failures |

The full local suite (`make test`: allocator, IPC, layout and Python tests) passes, and `make build` builds the manager with no warnings (amma, DPDK 20.05 SDK, no NIC traffic).

## What remains unsupported (stated as limits)
- **Direct frees by NF code:** an NF that calls `rte_pktmbuf_free` on a received packet itself, instead of returning action `DROP`, bypasses the library. Such a frame goes back to the pool still tagged, so a later death of that NF can make the sweep return it again. The four NFs used (`simple_forward`, `bridge`, `payload_scan`, `aes_encrypt`) never free directly.
- **Death inside a multi-producer ring publication** (a peer's `rx_q`, head advanced, tail not yet published): later producers stall (DPDK 20.05 `update_tail`). This is unchanged and documented in the C0 matrix.
- **NFs that allocate frames from the shared pool**, if killed inside the pool's multi-consumer dequeue. None of the evaluated NFs allocate.
- **Hung (not dead) NFs:** if parking times out, rings are retained until shutdown (as before).
- **8-bit owner tags:** at most 127 instance IDs per manager lifetime; the allocator refuses beyond that.
- **Arbitrary (Byzantine) writes** to mbuf fields by an NF, manager death, and in-flight DMA are outside this contract.
- **Scope of the test:** it exercises the real ring code and the production drop helper, not the manager process, its park/epoch protocol, or the DPDK allocator internals.

## Overhead (needs hardware)
The forwarding path gains one predictable branch per loop iteration (`count == 0` on the drop buffer). A dropped packet costs one `tx_q` enqueue in the NF plus one dequeue and free in the manager, instead of one free in the NF. Plan:
1. ONVM 2-NF chain, 64 and 1024 B, PDR with five confirmations, before (`43ab24b` recovery build) and after (this branch), same session.
2. A drop-heavy chain (`payload_scan` dropping a fixed 25%, and an NF dropping 100%) at a common offered load. Compare delivered rate, manager and NF cycles per offered packet, and unexpected loss.
