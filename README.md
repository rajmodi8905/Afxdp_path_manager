# AF_XDP / ONVM zero-copy path manager

One manager runs a native AF_XDP NF chain and an ONVM-compatible NF chain on
separate physical ports. The chains can operate independently or exchange
packets through zero-copy interprocess communication (IPC).

The ONVM path uses the newer pinned-mbuf implementation. Both ports use
AF_XDP for NIC access; ONVM NFs remain ordinary DPDK secondary processes.
The manager does not use DPDK's AF_XDP PMD or bind its NICs to a DPDK driver.

This release preserves the packet-processing C/H sources measured at
[`be49d2e`](https://github.com/rajmodi8905/Afxdp_path_manager/commit/be49d2e4dc75ae4f81c9fae53ecd123c04c1b728).
Build packaging and launch commands are consolidated. The 47 retained runtime
source hashes are recorded in [results/provenance.json](results/provenance.json)
and checked by the analysis tool.

## Architecture

```mermaid
flowchart LR
    I0["Port 0 ingress"] --> R0["AF_XDP RX 0"]
    I1["Port 1 ingress"] --> R1["AF_XDP RX 1"]
    subgraph Manager["Combined manager: shared UMEM and metadata routing"]
        R0 --> Native["Native NF chain\nframe holders"]
        Native --> T0["AF_XDP TX 0"]
        R1 --> View["Frame's permanent mbuf"]
        View --> ONVM["ONVM NF chain\nsecondary processes"]
        ONVM --> T1["AF_XDP TX 1"]
        Native -.->|A2O enabled| View
        ONVM -.->|O2A enabled| Native
        UMEM[("DPDK-shared UMEM\ntwo frame pools")]
        UMEM --- Native
        UMEM --- View
    end
    T0 --> O0["Port 0 egress"]
    T1 --> O1["Port 1 egress"]
```

- **Independent operation:** Port 0 runs native NFs; Port 1 runs ONVM NFs.
  IPC is disabled and each chain returns packets through its own port.
- **Shared representation:** the combined mode places UMEM in DPDK memory
  mapped into the primary manager and NF secondary processes at the same VA.
  Each frame has one permanent pinned external-buffer mbuf.
- **Native path:** small holders carry UMEM address, length and routing metadata.
  Payload stays in the frame while holders move through NF rings.
- **ONVM path:** ingress exposes the original frame as its mbuf. Egress submits
  that frame to AF_XDP TX. It does not copy bytes into a separate packet buffer.
- **A2O / O2A:** rings carry descriptors and routing metadata. A2O presents the
  frame's mbuf to ONVM; O2A presents the mbuf's frame to a native stage. A packet
  crosses once, and final Ethernet reflection occurs at physical egress.
- **Ownership:** completion on either socket returns the frame to its home
  pool. Guards reject unsupported mbufs; validation builds exercise legal state
  transitions and shutdown checks account for frames.

The tested configuration uses one RX queue per port, 8,192-entry AF_XDP rings,
4,096-byte frames, 65,536 frames split equally between ports, and batch size
256. Packet-frame storage is 256 MiB; metadata and EAL reservations are
additional. Native-only mode retains its ring-based frame allocator.

## Runtime variants

| Mode | Behavior |
|---|---|
| `independent` | Both ports active; native and ONVM chains run independently; IPC off |
| `a2o` | Native chain hands packets to the ONVM chain; exit through Port 1 |
| `o2a` | ONVM chain hands packets to the native chain; exit through Port 0 |
| `bidir` | Both directions enabled; each packet crosses at most once |
| `native-only` | Isolated Port 0 native chain; Port 1 processing disabled |
| `onvm-only` | Isolated Port 1 ONVM chain using the newer zero-copy representation |

The supplied configuration uses two native `simple_forward` NFs and the
supervised ONVM `simple_forward` → `bridge` chain. Default IPC boundaries run
the complete source chain followed by the complete target chain: four NF hops.
Native positions are zero-based; ONVM service IDs start at one. Configurable
boundaries use `AFXDP_A2O_AFTER_NATIVE`, `AFXDP_A2O_TARGET_SERVICE`,
`AFXDP_O2A_AFTER_SERVICE` and `AFXDP_O2A_TARGET_NATIVE`.

Supported zero-copy packets are single-segment, directly pinned mbufs with
reference count one and valid UMEM bounds. The current manager packet-data
limit is 1,024 bytes excluding FCS. NFs must preserve these ownership rules;
cloning, chaining or replacing buffers is outside this contract. Driver-level
zero-copy support is required; the validated platform uses mlx5 on a vanilla
Linux 6.8 kernel, libxdp 1.6.3 and DPDK 20.05.

## Building

Required development tools/libraries: GCC, Make, Clang with BPF support,
pkg-config, libxdp, libbpf, libelf and zlib. No setup script installs packages,
patches the kernel or changes NIC bindings.

Initialize the pinned DPDK dependency, then build its userspace SDK:

```bash
git submodule update --init dpdk
make -C dpdk config T=x86_64-native-linuxapp-gcc
make -C dpdk -j2 CONFIG_RTE_KNI_KMOD=n CONFIG_RTE_EAL_IGB_UIO=n \
  CONFIG_RTE_LIBRTE_MLX5_PMD=n CONFIG_RTE_LIBRTE_PMD_AF_XDP=n
make build
```

The gitlink pins DPDK to `51e83370924aca9b912c521500a3e6f06e4b7f71`.
The manager does not require the KNI/IGB kernel modules or mlx5/AF_XDP DPDK
PMDs. An existing built SDK can be used with `RTE_SDK=/path/to/dpdk make build`.
`RTE_TARGET`, `JOBS` and `VALIDATION=1` are optional build overrides.

The build produces `onvm/onvm_mgr/build/onvm_mgr_combined`, its XDP object,
and the two NF executables. Build as the ordinary repository user.

## Running

Copy [config/manager.env](config/manager.env) to `config/local.env` and adjust
interfaces, enabled cores, NF placements and hugetlbfs mount for your host.
The example is the verified amma layout: Port 0 RX/TX on CPUs 24/25,
native NFs on 26/27, Port 1 RX/TX on 28/29, ONVM NFs on 30/31 and control on
23. EAL initializes on NIC-local CPU 24 so its rings allocate on NUMA node 3.

Use dedicated test interfaces with one active receive channel, an adequate
NUMA-local hugepage reservation, and an existing hugetlbfs mount. For the
example dual-port setup, 1,024 local 2 MiB pages provides headroom. Discover
your NIC NUMA node and original settings before preparing them:

```bash
cat /sys/class/net/enp129s0f0np0/device/numa_node
ethtool -l enp129s0f0np0
ethtool -l enp129s0f1np1
```

Select the ports' queue count and hugepage reservation through your host's
approved setup process. Those settings remain under operator control; the
launcher does not modify them. It refuses active ports used by a default route.
Preview any launch without privilege or traffic:

```bash
./scripts/run_manager.sh --config config/local.env --mode independent --dry-run
```

Run through the approved privilege method:

```bash
sudo ./scripts/run_manager.sh --config config/local.env --mode independent
sudo ./scripts/run_manager.sh --config config/local.env --mode o2a --duration 30
```

Use one command at a time. `a2o`, `bidir`, `native-only` and `onvm-only` select
the other modes. Ctrl+C or `--duration` requests normal shutdown. The manager
stops its supervised NF processes, drains owned queues, audits frame accounting
and releases its XDP/socket resources. File prefixes must be unique between
concurrent manager instances.

## Final results

The final dataset contains **96 selected runs, 32 size cases and eight variants**.
Each size uses three independent 30-second runs after five-second warmups.
Sizes include Ethernet FCS. These are fixed-load stress observations with loss
retained; a row is not a maximum zero-loss or line-rate claim.

Median forwarded **Mpps**:

| Variant | NF hops | RX queues per port | 64 B | 128 B | 512 B | 1024 B |
|---|---:|---:|---:|---:|---:|---:|
| XDP_TX | 0 | 8 | 27.551 | 21.236 | 10.173 | 7.254 |
| DPDK L2 forwarding | 0 | 1 | 19.596 | 19.893 | 12.711 | 7.434 |
| Our native-only manager | 2 | 1 | 4.403 | 4.060 | 4.450 | 4.457 |
| Our ONVM-only manager, newer implementation | 2 | 1 | 3.968 | 3.669 | 3.964 | 3.960 |
| FLASH, vanilla-kernel baseline | 1 | 1 | 4.567 | 4.557 | 4.595 | 4.566 |
| Original OpenNetVM | 2 | 1 | 7.430 | 7.055 | 5.491 | 5.368 |
| Our zero-copy O2A IPC | 4 | 1 | 1.888 | 1.874 | 1.887 | 1.883 |
| KNI + Linux + physical recirculation | 4 logical | 1 | 0.137 | 0.309 | 0.351 | 0.418 |

**Highlighted observations:** ONVM-only forwarding is 23–64% above the previous
campaign's medians at the same qualified offered loads. Native-only medians
remain close to their earlier values. The matched O2A IPC case forwards
4.5–13.8× KNI's packets at the tested loads, while its delivered-packet latency
is higher under these overload conditions.

Offered loads and loss for the four-hop comparison:

| Bytes | IPC offered Mpps | KNI offered Mpps | IPC loss % | KNI loss % |
|---:|---:|---:|---:|---:|
| 64 | 76.824 | 76.824 | 97.542 | 99.821 |
| 128 | 30.530 | 30.530 | 93.862 | 98.989 |
| 512 | 23.318 | 23.464 | 91.905 | 98.504 |
| 1024 | 11.973 | 11.973 | 84.274 | 96.509 |

IPC/KNI use matching nine-core DUT budgets, ten generator TX/RX queues and
56 sequenced flows. Requested rates match; actual rates are retained separately
and meet the same 1% source-rate tolerance. The other variants use eight-core
DUT budgets and 11 generator queues. The source is the custom sequenced DPDK
generator used for the original campaign, not stock Pktgen.

KNI includes Linux processing and an additional physical NIC traversal, and
its first two NFs are inline logical stages rather than ONVM secondary
processes. FLASH has one NF; our isolated manager paths have two. DPDK L2
forwarding is the tested single-worker implementation. Compare each result
with its declared workload and resources, not as a universal framework limit.

Latency is timestamped before generator TX to final generator RX and includes
NICs, cables and queues. It describes delivered packets only. Reordering is
retained and flagged independently from packet identity and ownership errors.
The XDP_TX 1,024-byte upper range is source-limited. Other source-limit flags,
actual offered rates, loss, p50/p95/p99/p99.9 latency, active-core equivalents,
cycles/cache misses per delivered packet, context switches and observed ranges
are in [results/final_results.csv](results/final_results.csv).

The standalone rows measure one isolated path at a time. Simultaneous
independent-port, A2O and bidirectional operation are implemented, but their
final performance matrices are not part of this dataset. The four-hop O2A/KNI
matrix is the completed IPC comparison.

## Analysis and validation

```bash
make analysis
make test
```

`make analysis` validates the 96 rows in [results/runs.csv](results/runs.csv),
their provenance and runtime source hashes, and verifies that the final table
is reproducible. `python3 analysis/results.py` regenerates that table.
The scalar files preserve original selected-point hashes and dataset origins.
Full packet bitmaps, raw latency samples, source archives and hardware audit
logs stay on the benchmark server and the `cross-chain-communication` archival
branch; their paths and audit hashes are in `results/provenance.json`.

`make test` runs local packet/frame, pinned-mbuf and IPC ownership tests,
launch-mode tests and result-consistency checks. It uses no NIC traffic and
does not change kernel, IRQ, channel or hugepage settings. Hardware identity,
zero-copy and restoration audits were completed during acquisition; scalar
analysis does not repeat those omitted raw-data checks.

The maintained tree contains the manager/NF runtime, build and launch scripts,
focused tests and final scalar results. The DPDK gitlink is the only vendored
dependency; experiment snapshots, captures, generated web assets, old plans
and duplicate project READMEs remain outside this release.

## License and attribution

Project code retains its BSD license and upstream copyright notices; see
[LICENSE](LICENSE). The ONVM ABI/NF library and examples derive from
[OpenNetVM](https://github.com/sdnfv/openNetVM). DPDK and cJSON retain their
upstream licenses in their respective sources. The FLASH measurement uses
the [original FLASH repository](https://github.com/networkedsystemsIITB/flash)
as a vanilla-kernel, one-NF baseline.
