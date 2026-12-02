# Combined AF_XDP Manager Traffic Test Results

## Executive conclusion

The privileged simultaneous-traffic gate passed on 2026-09-19. The single
combined manager started both native-XDP/AF_XDP zero-copy ports, the Port 0
native `simple_forward` chain, and the Port 1 ONVM `simple_forward -> bridge`
chain. Both independent generator links then carried their bounded traffic
through the intended chain with matching ingress, NF, and egress counts.

| Question | Result |
|---|---|
| Did the combined manager start and exit cleanly? | Yes; exit code 0 after the configured 24-second TTL |
| Were both AF_XDP sockets in zero-copy mode? | Yes |
| Did both chains receive simultaneous independent traffic? | Yes |
| Did Port 0 RX, native NF, and TX counts match? | Yes: 20,014 packets at final shutdown |
| Did Port 1 RX, both ONVM NFs, copy boundaries, and TX counts match? | Yes: 20,011 packets at the final checked snapshot |
| Were manager/kernel drop and ownership-error checks zero? | Yes |
| Did the earlier mlx5 e-switch recirculation recur? | No; manager RX remained below physical RX on both links |
| Is correctness at the tested load good? | Yes |
| Is maximum/sustained throughput known from this run? | No; this was a low-rate correctness gate. A later saturation result is documented in `combined-capacity-results-20260919.md` |

The offered pktgen load was **20,001 packets/s and 20.481 Mb/s per link**, or
approximately **40,002 packets/s and 40.962 Mb/s aggregate** across two
independent links. Each link negotiated at 100 Gb/s, so the offered rate was
only about **0.0205% of one link's nominal bit rate**. Zero loss at this rate is
a good functional result, but it is not evidence that either chain can sustain
high packet rates or line rate.

## Test identity and evidence

The command executed was:

```bash
cd /home/raj.modi/Afxdp_path_manager
sudo RUN_ID=server-pktgen-l2-fix-20260919 \
    scripts/run_combined_traffic_gate.sh
```

The gate wrote its evidence to:

```text
logs/stage-9/server-pktgen-l2-fix-20260919-traffic/
```

The authoritative pass markers are `result=PASS` in
`traffic-claim-report.env`, `manager.exitcode=0`, and the final line
`combined simultaneous traffic gate passed` in `traffic-gate.log`.

The binary used by the server run was produced by the complete local
validation run at:

```text
logs/stage-9/local-l2-reflection-gate-20260919/
```

That validation passed the helper and mbuf tests, forbidden-path check, clean
BPF build, release combined build, warning-as-error validation build, ONVM
libraries, and both external NF builds.

## System and datapath configuration

| Role | Interface | NUMA | Link | Datapath |
|---|---|---:|---:|---|
| DUT Port 0 | `enp129s0f0np0` | 3 | 100 Gb/s | Native AF_XDP chain: `simple_forward` |
| Generator 0 | `enp193s0f0np0` | 2 | 100 Gb/s | Independent traffic source for Port 0 |
| DUT Port 1 | `enp129s0f1np1` | 3 | 100 Gb/s | AF_XDP/ONVM compatibility chain: `simple_forward -> bridge` |
| Generator 1 | `enp193s0f1np1` | 2 | 100 Gb/s | Independent traffic source for Port 1 |

Manager configuration observed in `manager.stdout`:

- validation build at Git revision `717d085320d3` with a dirty working tree;
- DPDK 20.05.0, libxdp 1.6.3, and libbpf 0.5.0;
- queue 0 on both DUT interfaces, temporarily using one combined NIC channel;
- native XDP and explicitly required AF_XDP zero-copy on both sockets;
- busy-wait mode and cores 24-31 on DUT NUMA node 3;
- one 264,192 KiB, 2 MiB-hugepage-backed UMEM allocation;
- 65,536 frames of 4,096 bytes, split equally into 32,768-frame Slice A and
  Slice B;
- 8,192-entry RX, TX, Fill, and Completion rings;
- Port 1 mbuf pool of 32,767 mbufs;
- 24-second manager TTL.

The intended core plan was:

| Core | Function |
|---:|---|
| 24 | Port 0 RX/main polling |
| 25 | Port 0 native NF |
| 26 | Port 0 TX/completion |
| 27 | Manager statistics/control |
| 28 | Port 1 compatibility RX |
| 29 | Port 1 compatibility TX |
| 30 | ONVM `simple_forward`, service 1 |
| 31 | ONVM `bridge`, service 2 |

The live process/thread evidence confirmed both ONVM NFs as DPDK secondary
processes on cores 30 and 31 and the manager workers on the planned cores.

## Exact traffic procedure

The gate performed the following operations automatically.

### 1. Safety and setup

It verified that all four links were up and on the expected NUMA nodes,
refused to replace an existing XDP attachment, temporarily changed both DUT
ports to one combined channel so all controlled traffic reached queue 0, and
mounted a private 2 MiB hugetlbfs. Cleanup restored state owned by the test.

It assigned temporary documentation-range addresses to the generators:

```text
enp193s0f0np0: 198.18.0.1/30
enp193s0f1np1: 198.18.1.1/30
```

It installed static neighbors mapping `198.18.0.2` and `198.18.1.2` to the
corresponding DUT MAC addresses. Static neighbors avoid depending on ARP for
the IPv4 AF_XDP test.

### 2. Manager launch

The effective manager invocation was:

```bash
onvm/onvm_mgr/build/onvm_mgr_combined \
    -l 24-31 -n 4 \
    --huge-dir=<private-test-hugetlbfs> \
    --file-prefix=afxdp_combined_traffic_server_pktgen_l2_fix_20260919 \
    -- \
    -d enp129s0f0np0 \
    -D enp129s0f1np1 \
    -Q 0 -N -z \
    -f onvm/onvm_mgr/afxdp/af_xdp_kern.o \
    -C simple_forward -R 10 -v -t 24
```

Before sending controlled traffic, the gate required both live XDP
attachments, both XSKMAPs, both supervised ONVM NFs, and a complete baseline
counter snapshot.

### 3. Simultaneous ping smoke traffic

The two commands ran concurrently:

```bash
ping -I enp193s0f0np0 -c 4 -i 0.2 -W 1 198.18.0.2
ping -I enp193s0f1np1 -c 4 -i 0.2 -W 1 198.18.1.2
```

Both commands reported four requests transmitted and no ICMP echo replies.
This is expected for this gate: the DUT does not own the destination IPv4
addresses, and final egress reflects the frame at Ethernet level rather than
acting as an ICMP endpoint. The requests still exercise the chains and affect
their counters; ping success was therefore not an assertion.

### 4. Simultaneous ARP/L2 smoke traffic

The gate also ran 32 bounded `arping` probes per generator concurrently:

```bash
arping -0 -q -c 32 -W 0.02 -i enp193s0f0np0 198.18.0.2
arping -0 -q -c 32 -W 0.02 -i enp193s0f1np1 198.18.1.2
```

These verify physical L2 transmission. ARP is intentionally passed to the
kernel by the XDP program and is not expected to traverse the XSK chains.

### 5. Simultaneous kernel-pktgen traffic

Kernel pktgen threads on generator NUMA-node cores 16 and 17 were assigned one
generator interface each. Both devices were configured identically:

```text
count     20000
clone_skb 0
pkt_size  128
ratep     20000
dst_mac   <corresponding DUT port MAC>
```

A single write of `start` to `/proc/net/pktgen/pgctrl` launched both streams.
The generator's actual results were:

| Source | Packets | Size | Elapsed | Actual rate | Reported bit rate | Generator errors |
|---|---:|---:|---:|---:|---:|---:|
| `enp193s0f0np0` | 20,000 | 128 B | 999,908 us | 20,001 pps | 20,481,024 bit/s | 0 |
| `enp193s0f1np1` | 20,000 | 128 B | 999,908 us | 20,001 pps | 20,481,024 bit/s | 0 |
| Aggregate | 40,000 | 128 B | approximately 1 s, concurrent | 40,002 pps | 40,962,048 bit/s | 0 |

## Datapath results

### Controlled-traffic deltas

The gate compares the final manager snapshot to a snapshot taken immediately
before controlled traffic. This prevents earlier ambient traffic from being
mistaken for a successful test.

| Counter | Port 0 native chain | Port 1 ONVM chain |
|---|---:|---:|
| Manager RX delta | 20,013 | 20,011 |
| Manager TX delta | 20,013 | 20,011 |
| Compatibility RX-copy delta | Not applicable; zero-copy native path | 20,011 |
| Compatibility TX-copy delta | Not applicable; zero-copy native path | 20,011 |
| Physical NIC RX delta | 20,049 | 20,049 |

The manager deltas are slightly above the 20,000-packet pktgen count because
the same interval also contains the IPv4 smoke frames and small amounts of
ambient traffic. The physical counters span a wider interval and additionally
include the 32 ARP probes and XDP-pass traffic. The key correctness condition
is that manager RX did not exceed physical RX; therefore there was no repeat
of the earlier embedded-switch recirculation.

### Final chain counters

| Stage | RX packets | TX packets | Drops |
|---|---:|---:|---:|
| Port 0 AF_XDP socket | 20,014 | 20,014 | 0 / 0 |
| Port 0 native `simple_forward` | 20,014 | 20,014 | 0 |
| Port 1 AF_XDP socket | 20,011 | 20,011 | 0 / 0 |
| Port 1 compatibility RX/TX copies | 20,011 | 20,011 | 0 failures |
| Port 1 ONVM service 1, `simple_forward` | 20,011 | 20,011 | 0 |
| Port 1 ONVM service 2, `bridge` | 20,011 | 20,011 | 0 |

Port 0 ended with 2,561,122 RX and TX bytes. Port 1 ended with 2,560,903 RX
and TX bytes. All packets observed by each chain reached that chain's final
egress counter, giving a 100% observed forwarding ratio within the manager at
this offered load.

### Drop, ownership, and kernel-XSK checks

All gate-asserted counters below were zero on both ports:

- RX and TX drops;
- Fill-ring and allocator exhaustion;
- holder and mbuf exhaustion;
- invalid, duplicate, and wrong-slice frame returns;
- illegal frame-state transitions;
- compatibility RX/TX copy failures;
- kernel XSK RX drops and RX-ring-full events;
- kernel invalid RX and TX descriptors.

At shutdown the Port 0 holder pool was fully restored to 32,768/32,768, all
workers exited, both chains were cleaned up, and the manager returned exit
code 0.

Selected physical NIC deltas were also clean:

| NIC counter delta | Port 0 | Port 1 |
|---|---:|---:|
| Physical RX packets | 20,049 | 20,049 |
| Physical TX packets | 20,015 | 20,025 |
| Physical RX bytes | 2,643,814 | 2,643,814 |
| Physical TX bytes | 2,641,425 | 2,643,087 |
| RX discards | 0 | 0 |
| RX out-of-buffer | 0 | 0 |
| RX CRC errors | 0 | 0 |
| TX errors | 0 | 0 |

The raw mlx5 diagnostic `rx_xsk_buff_alloc_err` advanced by 27,574 on Port 0
and 14,500 on Port 1. It did not correspond to lost test packets: manager and
kernel XSK drop/full counters remained zero, physical RX covered manager RX,
and every manager RX packet reached TX. It should nevertheless be monitored
during a sustained saturation test rather than silently treated as a
performance result.

## Throughput assessment: good or bad?

### What is good

- The manager handled the entire offered load on both links simultaneously.
- Both chains had a 100% internal forwarding ratio at the tested rate.
- There were no asserted drops, copy failures, ownership failures, invalid
  descriptors, ring-full events, or pool exhaustion.
- Port 1 successfully traversed two real ONVM secondary NFs and both explicit
  compatibility copies.
- Both AF_XDP sockets reported zero-copy active.
- The prior recirculation defect was eliminated: millions of internal vport
  packets were replaced by counts that track the approximately 20,000
  physically received frames per link.

### What this correctness run cannot call good or bad

This test does **not** establish maximum throughput. At 20.481 Mb/s per 100
Gb/s link, the generator offered only about 0.0205% of nominal link rate. It
did not increase traffic until loss, run long enough for a steady-state rate,
measure latency, record CPU utilization, compare busy-wait with poll mode, or
repeat trials for variance.

The manager printed approximately 9,962 pps and 10 Mb/s during its busiest
statistics interval. That is not a separate capacity result: the one-second
20,000-packet pktgen burst fell inside a roughly 2.008-second manager reporting
window, so the interval average was approximately half the generator's
one-second rate. The pktgen result is the correct offered-rate measurement.

The verdict from this correctness run alone is therefore:

> **Correctness is good at 20 kpps per chain. This run is far too light to
> label throughput good or bad.**

A separate two-repeat saturation sweep was subsequently completed. Its valid
maximum observations and drop analysis are in
`docs/combined-capacity-results-20260919.md`; they do not change the scope of
this low-rate correctness result.

## Capacity-evaluation requirements used by the later stress test

A defensible capacity result should run simultaneous, sustained rate sweeps on
both generator links, for example at increasing packets/s until loss appears,
with at least 30-60 seconds per point and multiple repetitions. It should test
several frame sizes such as 64, 128, 512, and 1,500 bytes and record:

- generator packets and bits offered per second;
- physical DUT RX/TX and manager RX/TX deltas;
- loss percentage and the first zero-loss/maximum-loss-free rate;
- native NF and both ONVM NF counters;
- compatibility-copy failures and every ring/pool/kernel-XSK error;
- per-core CPU utilization;
- latency and tail latency with a suitable measurement source;
- separate Port 0, Port 1, and simultaneous-chain results.

No such saturation or latency test was performed in this gate, and no
performance claim should be made from this gate alone. The later capacity
test covers sustained simultaneous saturation, repeat trials, frame sizes,
drops, and CPU utilization, but still does not measure latency.

## Evidence index

- `traffic-gate.log`: concise PASS result and counter summary.
- `counter-verification.env`: every asserted delta and zero-valued error/drop
  counter.
- `manager.stdout` and `manager.stderr`: configuration, zero-copy status,
  periodic/final counters, lifecycle, and loader diagnostics.
- `pktgen0.result` and `pktgen1.result`: generator configuration and actual
  packet/rate/error results.
- `port0-nic-before`, `port0-nic-after`, `port1-nic-before`, and
  `port1-nic-after`: physical and mlx5 vport counter evidence.
- `threads-during-test` and `onvm-children-during-test`: core placement and
  supervised NF process evidence.
- `port0-link-during-test`, `port1-link-during-test`, and
  `bpftool-during-test`: live XDP attachment evidence.
- `traffic-claim-report.env`: explicit scope statement: simultaneous
  independent sources passed, runtime cross-chain handoff was absent, and
  performance claims were not evaluated.
