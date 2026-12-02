# Combined Manager Saturation/Capacity Results

## Executive conclusion (updated 2026-09-20)

The native topology defect has been fixed. The active one-NF path is now:

```text
AF_XDP RX -> afxdp_holder(original UMEM address) -> simple_forward -> AF_XDP TX
```

There is no packet-transport `rte_ring` at either native endpoint and no
packet-data copy. DPDK rings are reserved for NF-to-NF holder handoffs; because
the approved chain contains one NF, it has no such handoff and creates no NF
transport ring. The only packet mutation is the final in-place Ethernet MAC
swap required by the same-port reflection test.

A fresh simultaneous release sweep tested 64-, 128-, 512-, and 1024-byte wire
frames for 10 seconds per size on both ports. Port 0 reached a maximum of 4.949
Mpps at 64 bytes and 32.383 Gb/s at 1024 bytes. Port 1 reached a maximum of
1.773 Mpps at 128 bytes and 11.025 Gb/s at 1024 bytes. The consolidated table
below contains only measurements from this corrected endpoint-direct build.

Port 0 processed every admitted packet at 64, 512, and 1024 bytes. The 128-byte
phase dropped 30,563 packets at AF_XDP TX after processing 36,912,000 packets,
for a 0.083% admitted-packet loss rate. Port 1 processed every admitted packet
at every size with zero manager, copy-boundary, or NF drops. All ownership and
frame-state error counters remained zero on both ports.

## Valid evidence

The authoritative corrected-path evidence is:

- final release build:
  `logs/stage-9/native-endpoint-direct-final-20260920-release-build/`;
- current four-size release sweep:
  `logs/stage-9/corrected-all-sizes-20260920-capacity/`.

The release manager completed all four simultaneous phases and exited with
status 0. Its startup log explicitly records `native-TX=0`, `native-NF=0`, and
no native NF transport rings. The capacity evidence directory contains:

- `capacity-results.csv`: authoritative phase deltas and calculated rates;
- `capacity-summary.md`: generated concise result table;
- `manager.stdout`, `manager.stderr`, and `manager.exitcode`;
- per-size `manager-before.jsonl` and `manager-after.jsonl` snapshots;
- per-thread pktgen configuration/results;
- physical NIC counter snapshots; and
- per-core CPU-utilization snapshots.

The final release-build evidence confirms that helper tests, mbuf/ownership
tests, the forbidden-path check, BPF build, ONVM libraries/NFs, and the clean
release-manager build all passed. No package or library was installed.

## Exact test configuration

| Role | Interface | NUMA | Link | Function |
|---|---|---:|---:|---|
| DUT Port 0 | `enp129s0f0np0` | 3 | 100 Gb/s | Native AF_XDP `simple_forward` |
| Generator 0 | `enp193s0f0np0` | 2 | 100 Gb/s | Four simultaneous pktgen threads for Port 0 |
| DUT Port 1 | `enp129s0f1np1` | 3 | 100 Gb/s | AF_XDP/ONVM `simple_forward -> bridge` |
| Generator 1 | `enp193s0f1np1` | 2 | 100 Gb/s | Four simultaneous pktgen threads for Port 1 |

The manager used the release build, busy-wait mode, native XDP, verified
AF_XDP zero-copy on both ports, queue 0, a private 2 MiB hugetlbfs, one shared
UMEM split into two 32,768-frame slices, and DUT cores 24-31. Both DUT ports
were temporarily reduced to one combined channel so all controlled ingress
reached the owned queue. Cleanup restored their prior channel and hugepage
state and removed both XDP attachments.

Generator NUMA-node-2 cores 16-19 drove `enp193s0f0np0` TX queues 0-3, while
cores 20-23 drove `enp193s0f1np1` TX queues 0-3. Every pktgen device used:

```text
count 0
clone_skb 0
delay 0
burst 32
flag NO_TIMESTAMP
dst_mac <corresponding DUT MAC>
```

The single write to `/proc/net/pktgen/pgctrl` started all eight generator
threads together. Each phase ran for 10 seconds and was then stopped by the
harness. The configured pktgen sizes exclude the four-byte FCS:

| pktgen size | Reported wire-frame size |
|---:|---:|
| 60 B | 64 B |
| 124 B | 128 B |
| 508 B | 512 B |
| 1020 B | 1024 B |

### Offered-throughput accounting

Pktgen's `bps` result is `pps * pkt_size * 8`; it excludes the Ethernet FCS,
preamble, and inter-frame gap. For reference, estimated occupied wire rate adds
the four-byte FCS and 20 bytes for preamble/SFD plus inter-frame gap:
`pps * (pkt_size + 24) * 8`. It does not add protocol bytes because they are
already inside `pkt_size`. The consolidated results use pktgen/descriptor-byte
Gb/s so that offered and transmitted rates use the same byte convention.

The largest offered load to either individual 100 Gb/s link was 48.879 pktgen
Gb/s, or approximately 50.029 Gb/s of estimated wire occupancy, on Port 0 in
the 1024-byte phase. The largest simultaneous aggregate was approximately
82.312 Gb/s of estimated wire occupancy in that phase. Pktgen did not offer
100 Gb/s to either link.

The generator threads were split four per link across the eight NUMA-node-2
CPUs. This CPU/driver packet-generation limit, rather than an explicit pktgen
rate cap, determined the offered rates.

The command used for the corrected four-size run was:

```bash
sudo AFXDP_CAPACITY_CONFIRM=YES RUN_ID=corrected-all-sizes-20260920 \
    scripts/run_combined_capacity_test.sh
```

## Consolidated offered and measured throughput

Every rate below comes directly from
`logs/stage-9/corrected-all-sizes-20260920-capacity/capacity-results.csv`.
Offered rates are pktgen TX results. Measured throughput is DUT TX and therefore
the end-to-end chain result. `Gb/s` excludes Ethernet FCS, preamble/SFD, and
IFG; `Mpps` is included because it is the meaningful comparison across frame
sizes.

| Wire frame | P0 offered Mpps | P0 offered pktgen Gb/s | P0 throughput Mpps | P0 throughput Gb/s | P1 offered Mpps | P1 offered pktgen Gb/s | P1 throughput Mpps | P1 throughput Gb/s |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 64 B | 5.919 | 2.841 | 4.949 | 2.376 | 3.782 | 1.815 | 1.742 | 0.836 |
| 128 B | 4.362 | 4.327 | 3.708 | 3.678 | 5.293 | 5.251 | 1.773 | 1.759 |
| 512 B | 6.473 | 26.304 | 4.247 | 17.261 | 3.342 | 13.584 | 1.656 | 6.728 |
| 1024 B | 5.990 | 48.879 | 3.969 | 32.383 | 3.865 | 31.541 | 1.351 | 11.025 |

All four rows reported zero pktgen errors. Small displayed RX/TX rate
differences result from using pktgen's measured phase duration; the raw packet
deltas are authoritative.

## Drop and bottleneck interpretation

### Port 0 native chain

At 64, 512, and 1024 bytes, Port 0 manager RX, native-NF RX/TX, and manager TX
packet deltas matched exactly, with zero internal drops. At 128 bytes,
36,912,000 packets entered the native NF, 36,881,437 were transmitted, and
30,563 were dropped after the NF at the AF_XDP TX boundary. Native-NF drops
were zero in all phases.

The NIC reported `rx_out_of_buffer` deltas of 9,619,137, 6,480,390,
22,203,104, and 20,081,446 at 64, 128, 512, and 1024 bytes respectively. These
events occurred before manager admission and show that the single owned RX
queue was saturated. One `rx_xsk_buff_alloc_err` was reported in the 512-byte
phase; all other Port 0 XSK allocation-error deltas were zero.

### Port 1 ONVM-compatible chain

Every Port 1 phase had:

- manager RX equal to manager TX;
- zero manager RX/TX drops;
- zero RX-copy and TX-copy failures;
- zero drops in both ONVM NFs; and
- matching packet counts through `simple_forward` and `bridge`.

At the highest bit-rate point (1024 bytes), 38,386,913 packets reached the
physical NIC and 13,426,080 entered and exited the complete ONVM chain. The NIC
reported 24,960,838 `rx_out_of_buffer` events. Thus the chain processed every
packet admitted by AF_XDP, while overload loss happened before userspace. The
measured 11.025 Gb/s is not line rate.

## Correctness under saturation

Across all four fresh phases, all checked Port 0 and Port 1 snapshots retained:

- `invalid_frame_returns = 0`;
- `duplicate_frame_returns = 0`;
- `wrong_slice_returns = 0`;
- `illegal_frame_transitions = 0`;
- kernel invalid RX/TX descriptors = 0; and
- free-frame depths no greater than the owning 32,768-frame slice.

The manager survived every phase, shut down with status 0, and left no XDP
program attached. These are important correctness results even though packet
loss is expected and substantial at saturation.

## RSS and queue-scaling assessment

The capacity harness intentionally changed each DUT NIC from its normal 32
combined channels to one combined channel. The manager created one XSK per
port, both bound to queue 0, and each XSKMAP contained only key 0. Therefore
the reported measurements are single-RX-queue measurements and did not use RSS
to parallelize manager ingress.

After cleanup, both mlx5 DUT ports reported 32 active combined channels and a
256-entry Toeplitz RSS indirection table distributed round-robin over queues
0-31. The hardware supports RSS, but simply leaving several channels enabled
would not make the current manager multi-queue: packets delivered to a queue
without a matching queue-bound XSK/XSKMAP entry are passed to the kernel.

The recorded pktgen packets also used the same UDP source/destination ports
(`9 -> 9`) and the same destination IP on every generator thread for a link.
Generator TX queue selection does not select the receiving NIC's RSS queue;
these identical five-tuples would normally hash to one DUT RX queue even if
RSS were enabled. A valid RSS benchmark must vary hash inputs and verify
per-queue reception.

RSS is now a plausible next contributor to Port 0 scaling because the corrected
native software path has no post-admission loss and the remaining loss is NIC
`rx_out_of_buffer`. This result is still one queue and one flow, so it does not
measure multi-queue capacity. A real RSS implementation requires additional
queue-bound XSKs, static sub-partitioning of each UMEM slice, queue-aware
ownership/statistics, multi-flow pktgen traffic, and a worker-core policy.

## Bottom line

- The stress harness and manager are stable enough to obtain valid overload
  measurements without corrupting frame ownership.
- The corrected one-NF native path is genuinely zero-copy and endpoint-direct;
  it reached 4.949 Mpps at 64 bytes and 32.383 Gb/s at 1024 bytes.
- Port 1 reached 1.773 Mpps at 128 bytes and 11.025 Gb/s at 1024 bytes.
- Port 0 had zero internal loss in three phases and 30,563 AF_XDP TX drops in
  the 128-byte phase. Port 1 had zero internal loss in every phase.
- Both ports remain below 100 Gb/s; most overload loss occurred at NIC
  admission on the single owned queue.
- The values remain measurements for this binary, topology, core plan, and
  simultaneous two-chain workload, not universal line-rate claims.
