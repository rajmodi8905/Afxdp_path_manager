# O2A versus KNI: investigation of the recent review

The [11 December review](https://github.com/rajmodi8905/Afxdp_path_manager/pull/1#pullrequestreview-6295316820)
correctly identifies a reversal between the historical overload comparison and
the new end-to-end loss-bounded observations. The current data does not yet
establish a manager implementation defect or locate the missing packets.

## Confirmed comparison

Each PDR below is the requested rate of five independently passing 30-second
runs, with at most 0.1% measured loss in every run. Rates are Mpps, rounded.

| Frame bytes | O2A PDR | KNI PDR | O2A / KNI |
|---:|---:|---:|---:|
| 64 | 0.165820 | 0.312565 | 0.531 |
| 128 | 0.164554 | 0.348120 | 0.473 |
| 512 | 0.164651 | 0.325509 | 0.506 |
| 1024 | 0.164255 | 0.305628 | 0.537 |

Thus the recorded KNI operating rate is about 1.86–2.12 times O2A's. The old
4.5–13.8-times comparison describes the historical overload workload only.
It does not establish a benefit at a loss-bounded operating point. Latency
at a fraction of each system's NDR also uses different absolute offered rates;
it must not be presented as a matched-load latency win.

These compare complete pipelines. The KNI reference executes its two DPDK
logical stages inside one polling application, then uses Linux/physical
recirculation and two native NFs. O2A uses two separate ONVM NF processes and
two native NFs. They share the declared nine-CPU budget and ten-queue source
profile, but have different active worker counts and kernel paths. Their
cycles/packet are pipeline costs, not an isolated IPC conversion cost.

## What the raw evidence adds

The offline [loss-versus-rate CSV](../results/review-progress/investigation/o2a-loss-vs-rate.csv)
retains all 287 acquired O2A observations. Representative 64-byte five-second
surveys show:

| Offered Mpps | Received Mpps | Measured loss |
|---:|---:|---:|
| 0.944223 | 0.191874 | 79.6791% |
| 0.472111 | 0.193147 | 59.0884% |
| 0.236055 | 0.192952 | 18.2594% |

Those surveys are diagnostics, not reported five-run capacity results. They
show an approximately 0.193-Mpps **end-to-end receive plateau** in this setup.
Missing packets per second increase with offered rate; the evidence does not
establish a fixed periodic packet-loss rate.

For `00616-survey-236055-r1`, the retained lifetime counters are:

| Observation | Packets |
|---|---:|
| Generator offered, warmup plus measurement | 2,400,130 |
| Native NF 0 benchmark counter, final | 2,400,130 |
| Native NF 1 benchmark counter, final | 2,400,130 |
| O2A benchmark handoff counter, final | 2,400,130 |
| DUT output physical TX delta | 2,400,136 |
| Generator receiving port physical RX delta | 2,400,136 |
| Generator sequence-validated receipt, both phases | 1,946,404 |

The handoff/ring/descriptor/import failure counters, native NF drops, ownership
errors and recorded physical discard/error increments are zero for this
example. The small physical excess includes ambient packets. The physical
and stage totals cover warmup, measurement, drain and shutdown; they are not
synchronized measured-phase, uniquely identified packet traces. They cannot
prove that every measured packet was delivered in time, or that every counted
stage traversal was unique. However, they make receiver-side accounting and
delivery a necessary part of the investigation, before assigning the loss to
an O2A ring, refill mechanism or CPU ceiling.

The [reconciliation file](../results/review-progress/investigation/o2a-counter-reconciliation.json)
contains five representative points, source SHA-256 digests, final counters,
physical deltas and independently counted sequence-bitmap gaps. In all five,
the final sequence of each measured flow was received. The selected PDR point
`00669` has 4,407 missing packets, mostly in its last sequence decile, but zero
missing suffix after the last received sequence. This is not evidence that
only the final packets were stranded or that extending the drain fixes it.
Sequence-rank bins are not timestamped loss intervals.

The reviewer also disclosed an approximately one-second hash pass on generator
CPU3 overlapping KNI/1024 confirmation `02174`. Its source and loss gates
passed, but that does not establish an interference-free measurement. The
[overlap record](../results/review-progress/investigation/known-overlap.json)
preserves the disclosure and identifies a clean repeated group as outstanding.

The [DPDK 20.05 mlx5 counter definitions](https://doc.dpdk.org/guides-20.05/nics/mlx5.html#statistics)
distinguish software PMD receipt, queue misses and physical-port events. Physical
counters include traffic beyond the PMD. The current generator checks port
error deltas and sequence identity, but does not reconcile per-flow hardware
matches and collector delivery at synchronized end/drain boundaries.

## Next diagnostic required

Run a separately labeled instrumented collector against the unchanged manager
and KNI at the same absolute rate. Record per-flow hardware COUNT actions,
per-queue software receipts and availability, physical counters and receiver
errors at measurement end and after drain, before stopping the NIC. A
lower-priority catch-all counter and bounded raw-header capture must also
check for packets whose MAC/EtherType was damaged and therefore missed the
normal steering/parser path. Aggregate stage counters cannot exclude that
manager-side failure either. Align manager stage counters to those boundaries.
A qualified cross-port reference
that bypasses the ONVM/native crossing is also needed to check the receiver
independently. This should distinguish manager loss, late delivery, steering
or RX-queue losses, and software collector accounting.

No manager fix, environment change or new hardware measurement is claimed by
this investigation. Acquisition inputs remain frozen. The user subsequently
stopped the chain sweep at 11/22 cases for handover; no new hardware run is
queued. This issue remains open pending the focused hardware diagnosis.

## Search history and methodology

The [complete search history](../results/review-progress/search-history.json)
publishes all 2,193 attempt identities and evidence hashes, per-run counts/losses,
source/failed classifications and full confirmation attempt lists. It includes
rejected groups, not just the 800 selected points. An acquisition-valid run can
still fail NDR/PDR thresholds. Raw unselected files remain on the server.

The offline export can be reconstructed from the retained raw acquisition:

```sh
nice -n 19 taskset -c 0 python3 analysis/export_review_diagnostics.py \
  --source /absolute/path/to/01-loss-load \
  --output results/review-progress
```

It verifies all source evidence digests and bitmap/sequence counts before
writing the history, rate CSV and reconciliation. It changes no hardware
configuration or raw acquisition input.

The review's supplemental PDR/common-rate latency measurements, small-sample
interval correction, and environment sensitivity checks remain separate open
methodology work. Existing NDR and bootstrap outputs retain their original
protocol labels; they are not silently reinterpreted as a stable capacity
threshold or an exact coverage guarantee. Historical unrelated services are
not assumed to have been idle merely because that was desirable.
