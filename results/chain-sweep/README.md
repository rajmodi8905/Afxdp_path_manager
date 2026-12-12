# Chain-length sweep: 22 of 22 cases

Experiment 2 of the [PR #1 review plan](../../docs/review-status.md), resumed from
[the 11-case handover](../chain-sweep-handover/README.md) on 11 December 2026 at
17:02 UTC with the handover's exact command and finished at 21:18 UTC. Chains are
1–4 NFs: all native, all ONVM, and mixed with the native-to-ONVM (O2A) crossing.
Frame sizes are 64 and 1024 bytes.

- Acquisition: EVAL checkout `review-full-evaluation` at
  `fed9db83c72dc66ec50e5857aa44d409f82cd9d6`, unchanged from the handover.
- Server data: `bench/results/review-full-20261203/02-chain-length` on amma
  (18 GB of raw bitmaps, latency samples and logs stay there).
- Published here: `campaign-status.json` (every case, every attempt, evidence
  digests), `acquisition-manifest.json`, all 643 attempted point records (642 `point.json` files and one source-censored survey attempt whose evidence is `measurement-summary.json`) under
  `points/`, and the unmodified report from `bench/review/report_chains.py --plots`
  under `analysis/`. `SHA256SUMS` lists every published file.

PDR is the highest offered rate at which all five 30-second runs lose at most
0.1%. Latency is delivered-packet round trip, measured at the PDR and again at
50% of it. Values are medians of five runs.

| Kind | NFs | Bytes | Offered PDR Mpps | p50 / p99 RTT µs at PDR | p50 / p99 RTT µs at 50% PDR | Max run loss % at PDR |
|---|---|---|---|---|---|---|
| native | 1 | 64 | 4.234 | 39.7 / 54.4 | 22.6 / 33.3 | 0.011 |
| native | 1 | 1024 | 4.234 | 42.2 / 177.8 | 21.4 / 32.6 | 0.058 |
| native | 2 | 64 | 4.019 | 76.5 / 240.4 | 51.8 / 75.3 | 0.080 |
| native | 2 | 1024 | 4.257 | 94.6 / 116.9 | 33.5 / 60.2 | 0.021 |
| native | 3 | 64 | 3.819 | 66.1 / 197.9 | 36.6 / 62.5 | 0.031 |
| native | 3 | 1024 | 4.188 | 70.8 / 89.6 | 39.2 / 67.8 | 0.011 |
| native | 4 | 64 | 4.211 | 77.1 / 105.2 | 45.5 / 79.2 | 0.029 |
| native | 4 | 1024 | 4.211 | 82.5 / 111.3 | 47.2 / 72.6 | 0.015 |
| onvm | 1 | 64 | 3.775 | 48.6 / 194.0 | 27.9 / 42.1 | 0.027 |
| onvm | 1 | 1024 | 4.119 | 53.1 / 64.4 | 29.9 / 46.0 | 0.011 |
| onvm | 2 | 64 | 3.882 | 52.0 / 200.9 | 31.6 / 57.6 | 0.066 |
| onvm | 2 | 1024 | 4.050 | 54.8 / 65.9 | 31.2 / 59.2 | 0.000 |
| onvm | 3 | 64 | 3.407 | 50.8 / 74.9 | 32.9 / 65.4 | 0.036 |
| onvm | 3 | 1024 | 3.612 | 50.6 / 67.3 | 32.8 / 58.5 | 0.013 |
| onvm | 4 | 64 | 3.617 | 50.5 / 69.4 | 36.2 / 69.8 | 0.009 |
| onvm | 4 | 1024 | 3.709 | 55.1 / 74.4 | 44.9 / 214.3 | 0.021 |
| mixed-o2a | 2 | 64 | 0.164 | 263.2 / 460.2 | 61.6 / 89.3 | 0.094 |
| mixed-o2a | 2 | 1024 | 0.168 | 247.9 / 496.8 | 62.8 / 86.2 | 0.083 |
| mixed-o2a | 3 | 64 | 0.168 | 259.9 / 2385.3 | 64.6 / 90.2 | 0.097 |
| mixed-o2a | 3 | 1024 | 0.165 | 259.5 / 633.0 | 67.2 / 93.0 | 0.095 |
| mixed-o2a | 4 | 64 | 0.165 | 265.2 / 1644.1 | 126.6 / 161.6 | 0.077 |
| mixed-o2a | 4 | 1024 | 0.166 | 263.5 / 1714.4 | 107.1 / 162.7 | 0.092 |

## Read these numbers with the review findings

- **Mixed-O2A PDRs (0.164–0.168 Mpps) are a limit of the traffic generator, not
  of the manager.** In the [end-to-end review](https://github.com/rajmodi8905/Afxdp_path_manager/pull/1#pullrequestreview-6302898227),
  the generator NIC dropped correctly addressed O2A frames before its software
  saw them (F1). In this sweep, every mixed-O2A survey point above about 0.17 Mpps
  had a generator acceptance share near 0.10, while native cases were 0.98–0.99.
  When the generator didn't drop them, O2A forwarded 1.42 Mpps with at most 0.03%
  loss. Re-measure these cases once the collector side is fixed; don't cite them
  as O2A capacity.
- `analysis/summary.csv` labels percentile-bootstrap bands from five runs as
  95% intervals. That coverage claim is still open (F5); quote the observed
  minimum and maximum instead.
- The host was not isolated (F6): turbo and deep C-states were on, and desktop
  and management services shared the machine.
