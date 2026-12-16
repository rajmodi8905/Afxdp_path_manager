# P5 deployment functionality benchmarks: campaign plan

Campaign id: `p5-deployment`. Branch: `p5-deployment`. Testbed: amma, using the
paired profile (DUT CPUs 23-31, generator CPUs 1-22, 10 generator queues,
56 flows, housekeeping CPU 0).

No P5 measurement has been taken yet. Every number below is a planned setting
or an estimate, not a result.

## 0. Purpose and hypotheses

Experiments E1-E5 test whether XPM keeps its forwarding guarantees in five
deployment situations the paper has not measured:

| # | Situation | Hypothesis | Refuted if |
|---|---|---|---|
| E1 | A2O crossing (native chain → ONVM chain) | A2O shows zero-copy, audited forwarding comparable to O2A. Its confirmed PDR is within the O2A PDR range at the same size, or below it for a cause the counters identify. | Any A2O point fails the zero-copy or frame-conservation audit, or A2O PDR is below O2A PDR at a size and no counter localizes the loss. |
| E2 | Standard Ethernet MTU (1518 B on the wire, 1514 B data) | Native, ONVM, O2A and A2O forward 1518 B frames with no copy and no audit failure. Their PDR reaches the line-rate bound (8.13 Mpps at 100 Gb/s) or the stated packet-rate limit. | A 1518 B frame is truncated, copied or rejected anywhere (an audit or generator payload error), or the 1518 B PDR is lower in bits per second than the 1024 B PDR without an explanation. |
| E3 | Independent native and ONVM chains active at once | Each chain's delivered rate, loss and latency with both active match the same chain running alone at the same offered rate. Any difference is explained by shared-CPU effects (both chains' manager threads share DUT CPUs 23-31). | At 0.5×PDR, either chain loses packets only when the other is active; or at either load, its p99 latency or loss lies outside the alone runs' min..max in the majority of repetitions. |
| E4 | Linux TCP (iperf3) on the XPM NIC | With the opt-in XDP pass rule `tcp:5201`, kernel TCP traffic reaches the DUT stack while XPM forwards synthetic traffic. XPM PDR and latency at a fixed load do not degrade beyond the extra softirq load. TCP goodput with XPM idle matches goodput with no manager. | TCP traffic does not arrive (the pass rule is ineffective), XPM frames leak to the kernel, or XPM loss rises from 0 to >0.1% at 0.5×PDR only when TCP runs. |
| E5 | Realistic chain: payload_scan → aes_encrypt (unmodified ONVM NFs) → native flow_monitor ×2 | The real NFs sustain a measured PDR. Unintended loss is computed over *expected* deliveries, after subtracting intentional policy drops. The ciphertext of every delivered frame matches AES-256-CTR of its payload. | Any blocked-flow frame is delivered, any delivered payload mismatches, or the generator and NF accounting disagree beyond the ambient non-IPv4 frames. |

## 1. What changed in the harness (all on branch `p5-deployment`)

- **A2O**: new point variant `zero_copy_ipc_a2o` (`BENCH_ZERO_COPY_A2O=1` in
  `bench/manager/combined/run.sh`). The crossing runs native → ONVM
  (`AFXDP_A2O_AFTER_NATIVE=<native_nfs-1>`, `AFXDP_A2O_TARGET_SERVICE=1`).
  The generator TX and RX ports are the reverse of O2A's (TX GEN_AF_XDP,
  RX GEN_DPDK, ingress DUT_AF_XDP). The zero-copy audit
  (`bench/zerocopy/audit.py`) expects IPC mode `a2o`, the
  `benchmark_afxdp_to_dpdk_handoffs` counter, and zero O2A counters.
  MAC learning uses the GEN_DPDK base, because the manager reflects MACs
  before transmit.
- **1518 B**: the `crosschain/run.sh` frame cap is raised from 1024 to 1518.
  The ndrpdr sizes gain 1518 (opt-in; the default size list is unchanged).
  When 1518 is selected, qualification also runs a 1518 B point. The UMEM
  frame is 4096 B with XDP headroom, and `tests/crosschain_ipc` already moves
  1514 B frames through both crossing directions.
- **Independent chains**: variant `independent_concurrent`
  (`BENCH_INDEPENDENT_CHAINS=1`, `AFXDP_CROSSCHAIN_MODE=off`) with the
  controller `bench/p5/concurrent_point.py`. It runs two sequenced
  capacitygen processes on disjoint generator cores. Native: GEN_AF_XDP,
  5 queues, TX 16-20, RX 1-5, master 6. ONVM: GEN_DPDK, 4 queues,
  TX 21,22,8,9, RX 7,10-12, master 13. Both start files are touched
  back-to-back. Results are reported per chain (rate, loss, p50/p95/p99/p999
  latency), with per-chain NF coverage and a manager frame-conservation
  audit.
- **XDP pass rules**: `AFXDP_XDP_PASS="tcp:5201[,udp:N…]"` (≤32 rules),
  parsed by `onvm/onvm_mgr/afxdp/onvm_afxdp_pass_rules.h`. The manager writes
  the rules into the BPF hash `xpm_pass_ports` and the count into
  `xpm_pass_config` on both ports, reads them back, and logs
  `{"xdp_pass_rules":true,...,"readback_verified":true}`. The harness sets it
  through `BENCH_XDP_PASS`. With no rules the program behaves exactly as
  before (ARP and TCP/22 only). The rule-count lookup is the only extra cost.
- **Coexistence path**: `bench/p5/coexist_net.sh` (**root**). It creates
  netns `xpmcoex` holding a macvlan child of the generator netdev,
  10.77.0.2/30, plus 10.77.0.1/30 on the DUT netdev of the same cable, with
  static neighbours. It has exact `setup` / `restore` / `verify` steps and
  refuses the management NIC.
  `capacitygen --promiscuous rx` keeps the generator's transmit-only port out
  of promiscuous mode, so the mlx5 bifurcated PMD does not take the macvlan's
  frames.
- **E5 at throughput**: variant `e5_throughput_o2a` (`BENCH_E5_REAL_NFS=1
  BENCH_E5_THROUGHPUT=1`, set by the variant). capacitygen `--ipv4-udp` mode sends valid
  IPv4/UDP frames. Each frame carries a 31-bit sequence number in the UDP
  destination port and IP ID, and a run nonce in the UDP source port. 14 of
  the 56 flows (`3,7,…,55`, 25%) carry the signature `E5-BLOCK`. The other
  flows carry a plain payload, and their delivered ciphertext is compared
  byte for byte with AES-256-CTR(plain). The native chain becomes
  `flow_monitor,simple_forward`, where `flow_monitor` is a new native NF
  with a per-5-tuple table. `bench/p5/accounting.py` computes the accounting
  (section 6).

## 2. Inputs (built once, frozen by digest)

Build on amma as an ordinary user (no root). These are the remaining builds
that need amma:

```
cd ~/xpm-next/p5-deployment   # synced to the pushed p5-deployment head
RTE_SDK=/tmp/afxdp-pr1-review/dpdk RTE_TARGET=x86_64-native-linuxapp-gcc \
  nice -n 19 ./scripts/build.sh                       # manager + af_xdp_kern.o + NFs
( cd bench/generator/capacitygen && \
  RTE_SDK=$HOME/Afxdp_path_manager/dpdk RTE_TARGET=x86_64-generator-linuxapp-gcc \
  nice -n 19 make -j2 )                                # bench_capacitygen
nice -n 19 ./scripts/test_afxdp_units.sh               # P5 C unit tests
nice -n 19 ./scripts/test.sh                           # full suite (see section 9)
```

For the fixed-rate sequencer (E3, E4), freeze its inputs. This step needs no
privileges:

```
python3 bench/p5/sequencer.py prepare-inputs \
  --implementation-root ~/xpm-next/p5-deployment \
  --generator-binary ~/xpm-next/p5-deployment/bench/generator/capacitygen/build/bench_capacitygen \
  --profile ~/Afxdp_path_manager/bench/results/zero-copy-manager-20261202/inputs/paired.env \
  --inputs ~/xpm-next/p5-deployment/bench/results/p5-deployment/inputs
```

`ndrpdr.py` freezes its own inputs (manager, BPF object, profiles, and
`bench_capacitygen` given with `--generator-binary`).

## 3. Exact hardware commands

All commands below are **ROOT** steps. Run them one at a time, alone on
amma, with no other experiment active. Each one wraps host isolation the same
way the earlier campaigns did:

```
V=/var/lib/pr1-final; R=~raj.modi/xpm-next/p5-deployment
OUT=$R/bench/results/p5-deployment
STATE=$V/host-isolation.p5-$(date -u +%H%M%S).json
python3 -I $V/host_isolation.py apply --state $STATE --measure 1-31 --housekeeping 0 || exit 1
trap 'python3 -I $V/host_isolation.py restore --state $STATE; chown -R raj.modi: $OUT' EXIT
cd $R
```

### Step Q: qualification (ROOT, about 20 min). Run first and stop on any failure.

```
# bench/p5/point.sh NAME VARIANT SIZE PPS DURATION [BENCH_*=VALUE ...]
# (ROOT; same environment ndrpdr gives a point; frozen inputs from section 2; paired profile)
P=bench/p5/point.sh; export P5_OUT=$OUT
# Q1: BPF verifier accepts the new program; pass rules read back on both ports.
$P q1-pass-rules zero_copy_ipc_o2a 64 56000 5 BENCH_XDP_PASS=tcp:5201
grep -c '"readback_verified":true' $OUT/qual/q1-pass-rules/raw/manager.log   # expect 2
# Q2: A2O egress leaves on Port 1 (generator RX on GEN_DPDK) and the audit passes.
$P q2-a2o zero_copy_ipc_a2o 64 56000 5
# Q3: 1518 B through all four paths at a low rate.
for v in combined_manager_native_only combined_manager_onvm_only zero_copy_ipc_o2a zero_copy_ipc_a2o; do
  $P q3-$v $v 1518 56000 5; done
# Q4: E5 throughput mode at a low rate (accounting, payload check, flow_monitor).
$P q4-e5 e5_throughput_o2a 128 56000 5
# Q5: concurrent generators, both chains at a low rate.
$P q5-concurrent independent_concurrent 64 56000 5 BENCH_CONCURRENT_ACTIVE=both BENCH_CONCURRENT_ONVM_PPS=56000
```

Pass criteria: every `point.json` (or `measurement-summary.json` for Q5) has
`correctness_pass: true` and no errors. Q2 must show
`benchmark_afxdp_to_dpdk_handoffs` covering the delivered packets. Q4's
`e5-accounting.json` must show `errors: []`, `blocked_delivered_packets: 0`
and `payload_mismatches: 0`. If any check fails, stop and report it; do not
proceed to the campaigns.

### Step E1+E2: NDR/PDR campaigns (ROOT)

```
# E1 + E2 crossing paths: A2O at 64/128/1024/1518 and O2A at 1518 (O2A 64-1024 already exists).
python3 bench/review/ndrpdr.py --harness-root $R --implementation-root $R \
  --output $OUT/e1e2-crossings --variants zero_copy_ipc_a2o zero_copy_ipc_o2a --sizes 64 128 1024 1518
# E2 single-architecture paths at 1518 B (same build; 64 B re-measured as the same-session reference).
python3 bench/review/ndrpdr.py --harness-root $R --implementation-root $R \
  --output $OUT/e2-mtu-single --variants combined_manager_native_only combined_manager_onvm_only --sizes 64 1518
```

O2A is re-measured at 64/128/1024 in the same session and on the same build,
so A2O and O2A are compared on identical code. The archived O2A results are
not reused for that comparison.

### Step E5: real-NF chain at throughput (ROOT)

```
python3 bench/review/ndrpdr.py --harness-root $R --implementation-root $R \
  --output $OUT/e5-throughput --variants e5_throughput_o2a --sizes 64 128 1024 1518 \
  --generator-binary $R/bench/generator/capacitygen/build/bench_capacitygen
```

The 64 B frame holds 18 B of UDP payload, so the 8 B signature fits.
`e5_traffic.prepare_generator_files` refuses sizes where it would not.
`loss_pass` uses `expected_packets`, so the search counts intentional drops
as non-loss. The variant itself selects `BENCH_E5_REAL_NFS=1
BENCH_E5_THROUGHPUT=1` (`run_point.COMBINED_SELECTORS`), so no environment
needs to be set; ndrpdr strips `BENCH_*` variables anyway.

### Step E3: concurrent independent chains (ROOT; needs E2's single-chain PDRs)

```
NATIVE="64=<native PDR 64 B>,1518=<native PDR 1518 B>"     # from e2-mtu-single confirmed PDR
ONVM="64=<onvm PDR 64 B>,1518=<onvm PDR 1518 B>"
python3 bench/p5/sequencer.py plan --experiment e3 --native-pdr $NATIVE --onvm-pdr $ONVM   # check first
python3 bench/p5/sequencer.py run --experiment e3 --native-pdr $NATIVE --onvm-pdr $ONVM \
  --inputs $R/bench/results/p5-deployment/inputs --output $OUT/e3-concurrent
```

Caveat: the single-chain PDRs come from the single-generator layout with
10 queues. The concurrent layout gives each chain 5 or 4 generator queues.
If a chain's 0.9×PDR exceeds what its generator can send (the point records
`generator_rate_pass: false`), lower that size's PDR input to the highest
rate the split generator can send, and record the change in the campaign
notes.

### Step E4: Linux TCP coexistence (ROOT)

```
bash bench/p5/coexist_net.sh setup --pair dpdk --state $OUT/e4-coexist/net       # ROOT: netns, macvlan, IPs
bash bench/p5/coexist_net.sh verify --state $OUT/e4-coexist/net
ip netns exec xpmcoex ping -c 3 10.77.0.1        # sanity check with no manager running
PDR="64=<O2A PDR 64 B>,1518=<O2A PDR 1518 B>"    # from e1e2-crossings
python3 bench/p5/sequencer.py run --experiment e4 --variant zero_copy_ipc_o2a --pdr $PDR \
  --inputs $R/bench/results/p5-deployment/inputs --output $OUT/e4-coexist
bash bench/p5/coexist_net.sh restore --state $OUT/e4-coexist/net                  # ROOT: exact restore
```

Put `coexist_net.sh restore` in the EXIT trap too, before host-isolation
restore, so a failed run still removes the namespace and addresses. The
restore step checks that the namespace, macvlan, address and /30 route are
gone and that the routing table matches the pre-setup snapshot. If anything
differs it exits non-zero and keeps `coexist-net.json`.

E4 uses the O2A path: XPM enters DUT_DPDK (Port 1), and TCP uses
GEN_DPDK ↔ DUT_DPDK. GEN_DPDK transmits only in O2A, so `--promiscuous rx`
leaves its receive filter non-promiscuous. An A2O variant
(`--variant zero_copy_ipc_a2o`, `--pair af_xdp`) is supported but optional.

iperf3 placement: the server runs on CPU 0, because all of DUT CPUs 23-31
are taken by the crossing core plan. Its TCP receive softirq runs on the DUT
queue IRQ CPU (23), which is the shared-CPU effect being measured. The
client runs in `xpmcoex` on generator CPU 15, which neither the 10-queue
generator nor the concurrent layouts use.

## 4. Variables (one changed at a time)

| Exp. | Variable | Levels | Held fixed |
|---|---|---|---|
| E1 | crossing direction | A2O, O2A | build, 2+2 NFs, profile, sizes, NDR/PDR protocol |
| E2 | frame size | 1518 vs 64-1024 | path, build, protocol |
| E3 | active chains | native, onvm, both | manager config (both chains up), per-chain offered rate, size, load fraction |
| E4 | TCP present | none, iperf3 | XPM rate, pass rule `tcp:5201` installed in every run, netns present, `--promiscuous rx` |
| E4 | manager present (TCP baseline) | no manager vs manager with XPM idle (1000 pps) | netns, iperf3 placement |
| E5 | frame size | 64/128/1024/1518 | 25% blocked flows, signature, NF chain |

## 5. Run counts and duration (estimates to check against Q)

An ndrpdr case is one (variant, size) pair: NDR and PDR surveys (5 s points,
about 6-12 each), two confirmation groups (5×30 s, with backoffs) and three
latency groups (5×30 s). That comes to roughly 40-55 points per case. Each
point costs about 90-120 s including manager start, MAC learning and
cleanup, so a case takes about 70-100 min.

| Step | Cases or points | Estimated time |
|---|---|---|
| Q | 8 points | about 20 min |
| E1+E2 crossings | 8 cases (A2O ×4, O2A ×4) | 9-13 h |
| E2 single | 4 cases | 5-7 h |
| E5 | 4 cases | 5-7 h |
| E3 | 2 sizes × 2 loads × 5 reps × 3 = 60 points of 30 s | about 2 h |
| E4 | 5 × (1 + 2 × (1 + 2×2)) = 55 points (TCP points add 120 s lead) | about 3 h |
| **Total** | | **about 25-32 h of exclusive amma time** |

If time is short, E1 and E2 can drop 128 B. E1 then becomes 3 sizes ×
2 directions, saving about 3 h.

## 6. Record contents

- ndrpdr points (`point.json`): the existing fields (offered, received,
  loss, latency percentiles, generator rate check, zero-copy audit, cleanup
  proof). Crossing and E5 points add `expected_packets`. E5 points also add
  `e5_accounting`, and the raw directory holds `e5-accounting.json` and
  `e5-traffic/manifest.json` (payloads, blocked flows, signature).
- E5 accounting (`bench/p5/accounting.py`):
  - `expected = offered − blocked_offered` (measured window);
  - `unintended_loss = expected − received`; `unintended_loss_pct` is taken
    over `expected`;
  - `intentional_filtered_packets = blocked_offered`;
  - whole-run reconciliation with the NF's own counter (`NF dropped:` from
    payload_scan's exit summary):
    `unintended_loss_nf_reconciled = (offered_all − received_all) − nf_drops`;
  - `nf_drops_minus_blocked_frames` is reported (it is positive when
    payload_scan also dropped ambient non-IPv4 frames);
  - the record fails on any blocked delivery, payload mismatch, missing NF
    counter, or a flow_monitor stage that counted fewer IPv4/UDP frames than
    were delivered.
- E3 (`measurement-summary.json`): `active_chains` and `chains.{native,onvm}`,
  each with requested and offered pps, offered and received packets,
  loss_pct, rx_mpps, rx_wire_gbps, generator rate error, out-of-order count,
  latency p50/p95/p99/p999 and errors. Also aggregate totals, DUT CPU active
  core-equivalents (`raw/paper-efficiency.json`), thread affinity, and both
  generator commands in `metadata.json`.
- E4: the sequencer record per point (`sequencer-status.json`) holds
  `iperf_launch_wall`, `measured_window_wall` (the mtimes of the generator's
  `start` and `measurement-complete` files) and `tcp` {goodput_gbps over the
  iperf3 server intervals lying wholly inside the window with a 1 s margin,
  intervals_used, retransmits}. Raw `iperf-server.json` and
  `iperf-client.json` are kept next to the XPM `point.json`.

## 7. Analysis

```
python3 bench/p5/p5_report.py e3 --campaign $OUT/e3-concurrent
python3 bench/p5/p5_report.py e4 --campaign $OUT/e4-coexist
python3 bench/p5/p5_report.py e5 --campaign $OUT/e5-throughput
python3 bench/review/report_ndrpdr.py <campaign dir>   # existing NDR/PDR report for E1/E2/E5 directories
```

- All statistics are per run: median and min..max over the 5 repetitions.
  Nothing is pooled across runs, and a failed point is listed and excluded.
- E1: A2O vs O2A confirmed PDR and latency at 10/50/90% PDR, per size.
- E2: PDR in Mpps and in Gb/s at 1518 B vs 1024 B, per path.
- E3: per chain, the `both − alone` difference in median rx rate, loss and
  p99. Each difference is flagged when the `both` median lies outside the
  alone runs' min..max. Shared-CPU effects are read from the DUT CPU
  utilisation in `paper-efficiency.json`.
- E4: XPM alone vs XPM+TCP (rate, loss, p50/p99), and TCP goodput for
  kernel-only, XPM idle and XPM loaded.
- E5: expected, delivered, intentional, unintended (%) per point, and the
  NF-reconciled figure. The PDR is the ndrpdr confirmed PDR computed on
  expected deliveries.

## 8. What would refute the hypotheses

These are the "Refuted if" column of section 0. In addition, any audit
failure (zero-copy, frame conservation, blocked delivery, payload mismatch,
pass-rule readback) refutes the corresponding functionality claim outright,
whatever the throughput. Such failures are reported as results, not retried
away. Only a bug in the P5 harness itself justifies a fix and rerun, and it
must be recorded.

## 9. Not verified locally; needs amma

- BPF verifier acceptance of the modified `af_xdp_kern.c` (Q1). The program
  builds and a plain-C decision test passes, but the verifier needs root.
- A2O egress on Port 1. The bridge NF sends to `pkt->port` and the A2O import
  sets the origin port, so Q2 is the check.
- That mlx5 in bifurcated mode with `--promiscuous rx` delivers the macvlan's
  frames to the kernel while DPDK transmits on the same port (E4 sanity ping).
- Generator capacity of the split concurrent layout (5 and 4 queues).
- `concurrent_point.py`, `sequencer.py run` and `coexist_net.sh` have never
  executed their hardware or root paths. Only their pure functions are unit
  tested.
- `scripts/test.sh` on amma: all P5 C unit tests and the cross-chain IPC
  tests passed. The script still exited 1 after them, at a step not
  identified before amma became unavailable (the first failure was a
  release checksum of the draft PDF, which was missing from the sync). It
  must be rerun on a full checkout.
