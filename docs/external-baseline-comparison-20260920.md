# External AF_XDP and DPDK Baseline Comparison

## Scope

This comparison uses only the corrected four-size result in
`logs/stage-9/corrected-all-sizes-20260920-capacity/`. It does not use earlier
capacity measurements.

The local system was identified from the running host rather than assumed:

- AMD EPYC 7302, 3.0 GHz maximum, one hardware thread per core;
- BlueField-2 integrated ConnectX-6 Dx (`mlx5`) 100 GbE ports;
- Ubuntu 22.04 kernel 6.8.0-138;
- one AF_XDP queue/XSK per port, native zero-copy, busy polling;
- simultaneous same-port reflection on both links;
- Port 0: one endpoint-direct `simple_forward` NF, no packet copy;
- Port 1: AF_XDP ingress/egress around two ONVM NFs and two payload copies.

No published test was found that simultaneously matches this CPU, integrated
NIC, kernel, one-queue configuration, packet sizes, both service chains, and
the simultaneous second-port load. Comparisons below are therefore ranked by
how closely their test conditions match.

## Local corrected result

Rates are successful manager TX. Gb/s uses descriptor bytes and excludes FCS,
preamble/SFD, and IFG.

| Wire frame | Port 0 AF_XDP Mpps / Gb/s | Port 1 hybrid Mpps / Gb/s |
|---:|---:|---:|
| 64 B | 4.949 / 2.376 | 1.742 / 0.836 |
| 128 B | 3.708 / 3.678 | 1.773 / 1.759 |
| 512 B | 4.247 / 17.261 | 1.656 / 6.728 |
| 1024 B | 3.969 / 32.383 | 1.351 / 11.025 |

## Closest AF_XDP baseline: VPP same-port forwarding

The closest published comparison is the VPP ConnectX benchmark dataset. Its
workload forwards physical 64-byte IPv4/UDP frames back through the same port,
including IPv4 lookup, TTL decrement, checksum update, adjacency rewrite, and
physical retransmission. Results are normally the mean of three independent
20-second windows, and throughput is successful physical DUT TX.

The one-worker AF_XDP rows use one RX queue, forced native zero-copy, no
auxiliary packet-service CPU, and include colocated IRQ/NAPI/XDP/XSK work. This
is a close match to Port 0 at 64 bytes, although VPP uses a separate private TX
XSK and different CPUs/software.

| Platform | Worker CPU | AF_XDP ZC, 1 worker/1 RXQ | DPDK mlx5, 1 worker | Local Port 0 relative to AF_XDP |
|---|---|---:|---:|---:|
| ConnectX-5 | Xeon Gold 6248R, observed 3.093 GHz | 5.434 Mpps | 18.587 Mpps, 1 RXQ | 91.1% |
| ConnectX-6 Dx | Xeon Platinum 8562Y+, observed 4.100 GHz | 10.598 Mpps | 34.800 Mpps, 2 RXQs | 46.7% |

The ConnectX-5 row is the fairest reference because its observed clock is close
to the local EPYC's 3.0 GHz maximum and both AF_XDP and DPDK use one RX queue.
Against it, local Port 0 is only 8.9% lower. The ConnectX-6 Dx row demonstrates
additional headroom on a substantially newer and faster CPU, but its DPDK cell
uses two RX queues and is not a one-queue comparison.

Primary data:

- [methodology](https://raw.githubusercontent.com/jtollet/vpp-mlx5-benchmark-results/main/METHODOLOGY.md)
- [throughput results](https://raw.githubusercontent.com/jtollet/vpp-mlx5-benchmark-results/main/data/results.csv)
- [platform descriptions](https://raw.githubusercontent.com/jtollet/vpp-mlx5-benchmark-results/main/data/platforms.csv)

## Secondary AF_XDP packet-size baseline

Intel's AF_XDP technology guide reports RFC 2544 zero-loss OVS physical-to-
physical forwarding on a stock, untuned Ubuntu 20.10 system with a Xeon Gold
6230 and dual-port XXV710 25 GbE adapter. The 1C1T result is the closest core
count, but it differs in NIC vendor, link rate, OVS processing, flow count, and
system tuning. It has no 128-byte point.

| Frame size | Intel OVS AF_XDP 1C1T | Local Port 0 | Local / Intel |
|---:|---:|---:|---:|
| 64 B | 3.69 Mpps | 4.949 Mpps | 134% |
| 512 B | 2.81 Mpps | 4.247 Mpps | 151% |
| 1024 B | 2.47 Mpps | 3.969 Mpps | 161% |

This establishes that local Port 0 is above an untuned one-core AF_XDP/OVS
baseline, but it is not evidence that the local implementation is universally
faster because the hardware and workload differ.

Source: [Intel AF_XDP Sockets Technology Guide](https://builders.intel.com/docs/networkbuilders/af-xdp-sockets-high-performance-networking-technology-guide.pdf)

## Pure-DPDK NIC-forwarding bound

NVIDIA's DPDK 21.11 report contains a single-core ConnectX-6 Dx testpmd test,
the same NIC family as the local host. Two 100 GbE ports each use one queue;
both queues are handled by one logical core. IXIA supplies 8192 UDP flows per
port for 60 seconds. The numbers below are aggregate across both ports and are
not a service-chain result.

| Frame size | Pure DPDK aggregate Mpps | Aggregate Gb/s |
|---:|---:|---:|
| 64 B | 79.31 | 40.881 |
| 128 B | 77.82 | 79.687 |
| 512 B | 46.99 | 192.472 |
| 1024 B | 23.95 | 196.164 |

These figures are an optimized PMD/testpmd I/O upper bound, not an expected
number for the local manager. NVIDIA used a tuned Xeon Platinum 8380 host,
DPDK 21.11, real-time scheduling, 1 GiB hugepages, CQE compression, and two
discrete PCIe Gen4 NICs. The local device is integrated into BlueField-2, the
local DPDK tree is v20.05, and the local Port 1 hardware endpoints remain
AF_XDP rather than mlx5 PMD.

Source: [NVIDIA Mellanox NIC Performance Report with DPDK 21.11](https://fast.dpdk.org/doc/perf/DPDK_21_11_Mellanox_NIC_performance_report.pdf)

## DPDK service-chain baselines

Two service-chain references are useful, but neither is an exact local match:

1. The OpenNetVM project reports 32 Mpps for a two-NF direct chain and only a
   10% decline when extending the internal chain to seven NFs. This test
   deliberately avoids NIC overhead and therefore measures NF/rte_ring packet
   movement, not end-to-end physical forwarding.
2. The MiddleNet evaluation uses a two-NF chain (L3 routing followed by L2
   forwarding), DPDK PMD at the NIC, and DPDK RTE rings between NFs. On its
   10 GbE CloudLab system, D-MiddleNet reaches nearly line rate for the tested
   packet sizes except 64 bytes. Runs last 60 seconds and are averaged over five
   repetitions. Its link rate and CPU allocation differ from the local test.

Sources:

- [OpenNetVM project performance page](https://sdnfv.github.io/onvm/)
- [MiddleNet paper](https://escholarship.org/content/qt3sh2z8f0/qt3sh2z8f0_noSplash_032811ce6e2d6afb1f9223ec2f14dc2b.pdf)

## Interpretation

- **Native Port 0 is credible for a single-queue AF_XDP chain.** Its 4.949 Mpps
  at 64 bytes is 91.1% of the closest one-worker/one-queue ConnectX-5 VPP
  baseline. It remains 53.3% below the newer 4.1 GHz ConnectX-6 Dx VPP result,
  so there is meaningful platform/software optimization headroom.
- **Port 1 is not an only-DPDK datapath.** Comparing its 1.742 Mpps at 64 bytes
  directly with testpmd's pure-DPDK result would be misleading. Port 1 still
  performs AF_XDP RX, a payload copy into an mbuf, two ONVM NFs, a payload copy
  back into UMEM, and AF_XDP TX.
- **DPDK rings are not the apparent limiting primitive.** Published OpenNetVM
  internal chains sustain tens of Mpps. The local Port 1 gap is more likely in
  its AF_XDP/mbuf compatibility boundaries, manager routing, process
  synchronization, and one-queue admission path than in `rte_ring` alone.
- **An exact paper-quality comparison still requires local controls.** The same
  host should run (a) a bare AF_XDP zero-copy L2 forwarder and (b) a native mlx5
  DPDK PMD `testpmd`/L2 forwarder, followed by a pure-DPDK ONVM
  `simple_forward -> bridge` chain, using the same ports, queue count, packet
  sizes, duration, generator, and offered-load accounting.

