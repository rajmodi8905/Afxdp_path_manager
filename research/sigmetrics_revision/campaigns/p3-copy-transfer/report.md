# P3 stage report: copy versus ownership transfer at a common load

Block `e2-common-01` (prepared by Harsh's Codex session, run 16 Dec 17:36–18:06 IST).
- Same build for both modes: `harsh-ai-p0-resume`, ingress-instrumented manager, with the copy switch `BENCH_CROSSING_COPY=0/1`.
- O2A, 2 + 2 NFs, 1.2 Mpps at every size.
- Sizes 64, 128, 256, 512, 1024 and 1518 B, 3 independent repetitions per mode.
- Per-point summary: `data/e2-common-01.csv`.

## Measurements (median of 3; loss was 0 in every run)

| Size (B) | Cache misses/pkt, copy | Cache misses/pkt, transfer | p99 latency µs, copy | p99 latency µs, transfer | Source-frame residence p50 (log2 bucket), copy / transfer |
|---|---|---|---|---|---|
| 64 | 35.4 | 35.4 | 160.6 | 157.8 | 21.8 / 43.7 µs |
| 128 | 35.9 | 35.6 | 161.1 | 157.9 | 21.8 / 43.7 µs |
| 256 | 38.5 | 35.5 | 163.3 | 157.8 | 43.7 / 43.7 µs |
| 512 | 48.4 | 35.3 | 169.1 | 157.1 | 43.7 / 43.7 µs |
| 1024 | 58.9 | 35.3 | 194.1 | 157.0 | 43.7 / 43.7 µs |
| 1518 | 66.5 | 35.1 | 210.9 | 157.8 | 43.7 / 87.4 µs |

Cycles per packet are equal within 1% (about 23,300–23,600). Every thread busy-polls, so cycles at a fixed load do not measure work.

## Interpretation
- **Transfer's costs are independent of frame size; copy's grow with it.** Cache misses stay at 35 per packet for transfer at every size. With copy they climb from 35 to 66, and copy's p99 latency rises by 53 µs at 1518 B.
- **The crossover is at about 128 B.** At 64 and 128 B the two modes are indistinguishable in cache misses and nearly so in latency (copy is 3 µs worse). That matches the archived PDR result: copy 0.97× at 64 B, transfer 1.48× at 1024 B.
- **The hypothesis that copy helps small packets by returning source frames sooner:**
  - With copy, the source frame's median residence is one log2 bucket shorter at 64 and 128 B (about 22 µs against 44 µs), so the direction holds.
  - At this load no run lost packets and free frames were plentiful, so earlier return cannot change throughput here.
  - The Little's-law mean residence is the same for both modes (about 8.07 ms).
  - It is therefore partially supported as a mechanism: the effect exists, but its throughput consequence is untested. The test would be a paired near-PDR run at 64 B with free-frame minima.
- **Disproof attempt:** if copy's small-packet edge came from cheaper cache behaviour, copy should show fewer misses at 64 B. It does not (35.4 against 35.4). So a cache explanation is refuted at this load.

## Claims
| Claim | Status |
|---|---|
| Transfer avoids size-dependent memory traffic | Supported (cache misses flat with transfer, plus 31/packet with copy at 1518 B) |
| Transfer lowers tail latency for large frames | Supported (p99 157.8 against 210.9 µs at 1518 B, same load) |
| Copy benefits small packets through earlier frame return | Partially supported (shorter residence measured; no throughput effect at a common load) |
| Copy benefits small packets through cache behaviour | Refuted at 1.2 Mpps |

## Limitations and next step
- One common load, and residence is resolved only to log2 buckets.
- The fine sweep around 128 B (for example 96, 160 and 192 B) was not run; the crossover lies between 128 and 256 B.
- Next: paired copy/transfer at 64 and 128 B near the knee (3.4–3.6 Mpps), recording the free-frame minimum, and a 160/192 B point.
