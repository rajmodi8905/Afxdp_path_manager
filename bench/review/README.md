# PR review experiment campaign

The campaign is carried out in the order of the 16 review items. Live state and
raw records belong under `bench/results/review-full-20261203/` on amma.
`experiment-plan.json` tracks every item; the second-NIC case is hardware-blocked
by the user's explicit direction because no separate cabled E810/ice is available.

`ndrpdr.py` implements experiment 1. It uses the existing sequenced acquisition
harness at a separately pinned root and freezes source/binary/configuration
hashes before using hardware. No earlier overload result is reused as an NDR
or confirmation point. Historical medians only seed the bounded search.

- 64/128/512/1024 B including FCS, eight existing variants.
- Both endpoint sizes first qualified at 56 kpps for each variant.
- Five-second survey, 1% relative passing-rate resolution (minimum 1000 pps).
- Zero-loss NDR and ≤0.1%-loss PDR; independent five-run 30-second confirmations.
- Controller amendment 1 extends descending confirmations to 1000 pps and
  refines a long-run passing/failing bracket to 1%. Both controller sources and
  the original manifest are retained; packet/generator inputs remain frozen.
- Fresh five-run latency measurements at 10/50/90% of actual confirmed NDR.
- Packet identity, path/hops, ownership, source rate and restoration remain gates.
- Preserve every failed/censored candidate and incomplete group.
- Finite-duration estimates and explicit bounds, not RFC2544 certification.
- Loss/reordering remain visible; latency describes delivered packets.
- Approximate 95% percentile-bootstrap CIs of run-level metrics, with raw CDFs.

All orchestration runs on CPU0. Hardware is serialized with the existing lock;
no background compilation or archive packing occurs during performance runs.
SIGINT/SIGTERM request a stop at the next point boundary after cleanup. Resume
with the exact frozen inputs and same output path. Inspect any pre-measurement
failure before resuming; no attempted output directory is overwritten.

The native/128-byte campaign encountered a process-disappearance race during
teardown. A narrowly constrained, source-retained amendment accepts ESRCH at
the `/proc` read and at SIGINT delivery, matching the pre-existing ENOENT
handling. Permission/I/O/ownership/nonzero-exit errors still fail. An inspected
`acquisition_failed` attempt is preserved in its original directory with raw
digests; its retry gets a new incremented directory. Failed attempts never
qualify as throughput or latency measurements. Record the source amendment
and verify frozen inputs before resuming. The original manifest stays intact.

Offline report validation uses an isolated Python environment with
`requirements-analysis.txt`; acquisition does not need these plotting packages.
Run `report_ndrpdr.py OUTPUT --cdfs --hardware-lock HARDWARE_LOCK` only after a
clean controller stop or completion. The reporter rejects plotting while the
hardware lock is owned, validates selected point digests and raw sample
percentiles, and labels partial campaigns with their completed case count.

`chains.py` prepares experiment 2 after the first campaign finishes. It requires
an expanded-service-chain ABI build of manager, nflib and both NFs together.
The controller's `--qualify-only` mode first exercises native/ONVM lengths 1
and 4 and mixed lengths 2 and 4 at both 64 and 1024 B. Any low-load loss,
incorrect hop/stage identity, ownership failure or incomplete cleanup stops it.
No scaling claim comes from these qualification runs. Full acquisition covers
22 kind/length/size cases (native and ONVM 1..4, mixed O2A 2..4, two sizes),
with fresh five-run 30-second PDR confirmations and latency at 50% of PDR.
`chain_plan.py` declares fixed 16-CPU DUT and 15-CPU generator budgets, seven
source queues and one DUT queue. NF workers are on NUMA1 while NIC/UMEM are on
NUMA3. The integrated one-NF native path stays on CPU24. This is a separate
resource profile from experiment 1. Source ceilings stay censored, and loss
remains visible in latency results. `report_chains.py` checks selected point
hashes, NF counts, repetition identities, rates and thresholds before exporting
CSV and median/95% interval figures. Hardware qualification is still pending.
