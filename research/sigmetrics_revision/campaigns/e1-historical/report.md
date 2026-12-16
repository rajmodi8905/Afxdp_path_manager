# E1 mixed-chain ingress diagnosis

The [pre-analysis criteria](../../hypotheses/e1-historical.md) selected the original release build `033c6009`, O2A 2+2 forwarding and every valid survey/PDR confirmation at 64, 128 and 1024 B. We used 56 historical runs. Thirteen exceeded 0.1% loss. Each audited row names the original run and binds the input copies to their SHA-256 hashes. The original fractional-load, NDR and qualification rows were outside this comparison. No new wire traffic was generated.

| Frame size | Included runs | Threshold failures | Closest failure by loss, missing sequences | DUT ingress out-of-buffer delta in that run |
|---|---:|---:|---:|---:|
| 64 B | 20 | 4 | 38,621 at 3.762 Mpps | 41,571 |
| 128 B | 15 | 5 | 54,234 at 3.367 Mpps | 63,276 |
| 1024 B | 21 | 4 | 21,855 at 3.678 Mpps | 22,948 |

The mlx5 `rx_out_of_buffer` delta was positive in 13/13 failures and 1.01–1.17× the sequence-counted loss, with a median ratio of 1.02. Crossing ring-full and import drops, native ring/drop counters, socket RX drop/ring-full/empty-fill descriptors, egress TX drops, and generator misses/physical TX shortfall all stayed at zero for these failures. The last native NF's controlled count equaled the crossing count in all failures; both are manager lifetime counters. Reviewed mlx5 counter semantics identify receive queue buffer unavailability. That localizes the dominant observed loss and suggests measuring service and refill timing at NIC ingress. [Linux 6.8 mlx5 counter documentation](https://docs.kernel.org/6.8/networking/device_drivers/ethernet/mellanox/mlx5/counters.html)

Hardware snapshots bracket the generator window with live boundary traffic and shutdown. Queue buffer events therefore cannot be subtracted packet-for-packet from the generator loss. Some passing runs also had nonzero increments, especially at 1024 B. The analysis did not measure why the receive queue ran dry. Candidate causes include arrival burstiness, NAPI scheduling, work-queue depth, and delayed recycling/refill. Zero socket fill-ring-empty events do not rule out a deficit earlier in the driver's receive work queue. The 128 B failure surveys were nonmonotone in offered rate and do not establish an invariant threshold. The earlier ≈0.19 Mpps DPU learning plateau is a different failure with a separately observed learning intervention.

The [stage accounting CSV](stage-accounting.csv) is the derived record. Exact raw inputs from all 56 points, the acquisition manifest, profile, and build and run logs are in the untracked, internal `bench/results/sigmetrics2027-private/e1-original-records.tar.gz`. SHA-256 `2f07a45f40f4cd58b7660ed7d5e9ab66191a5ded8a220d8a5adb9daa8f0967b6`. The archive is read-only and must be sanitized before external release because original logs can contain machine addresses and paths.

```sh
mkdir -p "$E1_RAW"
tar -xzf bench/results/sigmetrics2027-private/e1-original-records.tar.gz -C "$E1_RAW"
python3 research/sigmetrics_revision/diagnose_crossing.py "$E1_RAW" > "$E1_CSV"
python3 research/sigmetrics_revision/plot_ingress.py "$E1_CSV" "$E1_FIGURE" "$E1_TEX"
```

A root-cause test still needs synchronized event traces and a receive-side intervention with matched timing and work. Fixed packet-rate, alternating pacing or placement interventions would discriminate burst/finite-buffer effects from service. The present result can support loss localization in O2A and cannot establish the source of the 128 B dip across all systems.
