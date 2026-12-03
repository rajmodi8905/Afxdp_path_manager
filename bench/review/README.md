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

Offline report validation uses an isolated Python environment with
`requirements-analysis.txt`; acquisition does not need these plotting packages.
Run `report_ndrpdr.py OUTPUT --cdfs --hardware-lock HARDWARE_LOCK` only after a
clean controller stop or completion. The reporter rejects plotting while the
hardware lock is owned, validates selected point digests and raw sample
percentiles, and labels partial campaigns with their completed case count.
