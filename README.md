# AF_XDP / ONVM zero-copy path manager

**Benchmark work stopped at the user's request on 11 December 2026.**
The [handover](docs/handover-2026-12-11.md) records the verified shutdown,
completed results, open concerns and continuation steps. The loss/load matrix
is complete; the 1–4 NF sweep is stopped at 11/22 cases. Nothing is queued.

One manager runs a native AF_XDP NF chain and an ONVM-compatible NF chain on
separate physical ports. The chains can operate independently or exchange
packets through zero-copy interprocess communication (IPC).

The ONVM path uses the newer pinned-mbuf implementation. Both ports use
AF_XDP for NIC access; ONVM NFs remain ordinary DPDK secondary processes.
The manager does not use DPDK's AF_XDP PMD or bind its NICs to a DPDK driver.
The current XDP program redirects traffic on its active queue; kernel ownership
alone does not guarantee simultaneous ARP/SSH/TCP service on that queue.

This release is based on the packet-processing C/H sources measured at
[`be49d2e`](https://github.com/rajmodi8905/Afxdp_path_manager/commit/be49d2e4dc75ae4f81c9fae53ecd123c04c1b728).
Build packaging and launch commands are consolidated. The 47 retained runtime
source hashes are recorded in [results/provenance.json](results/provenance.json)
and checked by the opt-in `make verify-release` target. The review revision
changes two relative C include paths and corrects obsolete copy-path comments;
packet-processing behavior is unchanged. Common headers moved to
`include/`; [results/measured-source-sha256.json](results/measured-source-sha256.json)
retains the original acquisition hashes.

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

The [zero-copy design document](docs/zero-copy.md) explains the memory mapping,
all four routes, ownership guards, refill invariant, failure handling and trust model.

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

Tested platform: Ubuntu 22.04, GCC 11.4, Clang/LLVM 14 (BPF target),
Linux `6.8.0-138-generic`, mlx5 ConnectX firmware `24.41.1000`, libxdp 1.6.3,
libbpf 0.5.0 and DPDK 20.05. Other 6.x kernels/drivers with native XDP and
zero-copy XSK support need qualification; version alone does not guarantee it.
Install the development and host-test tools on Ubuntu 22.04:

```bash
sudo apt-get update
sudo apt-get install -y build-essential git clang llvm pkg-config libelf-dev \
  zlib1g-dev libpcap-dev libbpf-dev libnuma-dev python3 m4 \
  linux-headers-$(uname -r) ethtool iproute2 iputils-ping tcpdump \
  linux-tools-common linux-tools-$(uname -r)
```

Build libxdp 1.6.3 rather than relying on the older distribution package.
The system `libbpf-dev` supplies libbpf; xdp-tools detects it:

```bash
git clone --branch v1.6.3 --depth 1 https://github.com/xdp-project/xdp-tools.git
make -C xdp-tools -j2 libxdp PREFIX=/usr
sudo make -C xdp-tools libxdp_install PREFIX=/usr
sudo ldconfig
pkg-config --modversion libxdp libbpf
```

From a new checkout, initialize the pinned DPDK dependency and build its SDK:

```bash
git clone --recursive --branch final-manager-release https://github.com/rajmodi8905/Afxdp_path_manager.git
cd Afxdp_path_manager
# After this release merges, cloning master also contains these build scripts.
git submodule update --init dpdk
make -C dpdk config T=x86_64-native-linuxapp-gcc O=x86_64-native-linuxapp-gcc
make -C dpdk O=x86_64-native-linuxapp-gcc -j2 RTE_DEVEL_BUILD=n \
  CONFIG_RTE_KNI_KMOD=n CONFIG_RTE_EAL_IGB_UIO=n \
  CONFIG_RTE_LIBRTE_MLX5_PMD=n CONFIG_RTE_LIBRTE_PMD_AF_XDP=n
make build
make test
```

Both DPDK commands must use `O=x86_64-native-linuxapp-gcc`; otherwise legacy
make writes to `dpdk/build` while our build expects the named SDK directory.
`RTE_DEVEL_BUILD=n` keeps this 2020 SDK's new-compiler warnings from becoming
errors; the manager and unit tests retain their own warning policies.

The gitlink pins DPDK to `51e83370924aca9b912c521500a3e6f06e4b7f71`.
Its only fork patch enables VFIO and exports linker flags; the exact patch and
upstream parent are documented in [reproduction notes](docs/reproducing.md).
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

Use dedicated, cabled test interfaces. Keep the management/default-route
interface out of these commands. The configuration is host-specific; a
single-NUMA example is commented in `config/manager.env`. On amma the EAL
master must be CPU24 (NIC-local node 3), even though the control thread is 23.
Check CPU placement and NUMA first:

```bash
lscpu -e=CPU,NODE,ONLINE
cat /sys/class/net/enp129s0f0np0/device/numa_node
ethtool -l enp129s0f0np0
ethtool -l enp129s0f1np1
ip route show default
```

Example host preparation in one Bash session (edit `port0`, `port1`, `node`,
`irq_cpu` and the queue IRQ numbers for your host). Keep this session open
until restoration. Provisioning hugepages can fail when memory is fragmented;
verify the allocated count before launch. The two ports must have local memory
available; this example assumes both are on the same NUMA node.

```bash
port0=enp129s0f0np0
port1=enp129s0f1np1
node=3
irq_cpu=23  # control/IRQ CPU, outside packet workers 24-31
hp=/sys/devices/system/node/node${node}/hugepages/hugepages-2048kB/nr_hugepages
old_hp=$(cat "$hp")
old_ch0=$(ethtool -l "$port0" | awk '/Current hardware settings:/{c=1} c && /^Combined:/{print $2}')
old_ch1=$(ethtool -l "$port1" | awk '/Current hardware settings:/{c=1} c && /^Combined:/{print $2}')
irqbalance_was_active=$(systemctl is-active irqbalance || true)
sudo systemctl stop irqbalance
sudo ethtool -L "$port0" combined 1
sudo ethtool -L "$port1" combined 1
printf '%s\n' "$((old_hp > 1024 ? old_hp : 1024))" | sudo tee "$hp"
cat "$hp"  # must be at least 1024 for this example
# Create a private mount and set HUGE_DIR to it in config/local.env.
huge_dir=$(mktemp -d /tmp/afxdp-huge.XXXXXX)
sudo mount -t hugetlbfs -o pagesize=2M none "$huge_dir"
printf 'Set HUGE_DIR=%s in config/local.env\n' "$huge_dir"
# Find each queue-0 IRQ using its mlx5 completion label and PCI device.
ls /sys/class/net/"$port0"/device/msi_irqs
ls /sys/class/net/"$port1"/device/msi_irqs
cat /proc/interrupts | grep mlx5
# Set these to the two verified queue-0 completion IRQs, never guess them.
# irq0=...; irq1=...
: "${irq0:?set the Port 0 queue IRQ}" "${irq1:?set the Port 1 queue IRQ}"
old_irq0=$(cat /proc/irq/"$irq0"/smp_affinity_list)
old_irq1=$(cat /proc/irq/"$irq1"/smp_affinity_list)
printf '%s\n' "$irq_cpu" | sudo tee /proc/irq/"$irq0"/smp_affinity_list
printf '%s\n' "$irq_cpu" | sudo tee /proc/irq/"$irq1"/smp_affinity_list
```

Restore after the manager exits and releases its hugepage files:

```bash
printf '%s\n' "$old_irq0" | sudo tee /proc/irq/"$irq0"/smp_affinity_list
printf '%s\n' "$old_irq1" | sudo tee /proc/irq/"$irq1"/smp_affinity_list
sudo ethtool -L "$port0" combined "$old_ch0"
sudo ethtool -L "$port1" combined "$old_ch1"
sudo umount "$huge_dir"
rmdir "$huge_dir"
printf '%s\n' "$old_hp" | sudo tee "$hp"
if [ "$irqbalance_was_active" = active ]; then sudo systemctl start irqbalance; fi
```

Changing channel count can recreate IRQs; recheck completion labels and
affinities afterward. Automated acquisition snapshots and restores its IRQ,
channel, governor, PAUSE and hugepage state, then verifies restoration.
The launcher refuses active ports used by a default route.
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

### Send traffic and verify it

In a second terminal, send a bounded low-rate test from the physically cabled
peer while the manager runs in `independent` mode. On amma the peer of Port 1
is `enp193s0f1np1`; substitute your generator interface and DUT MAC. This
requires an unused pktgen thread; do not replace another test's devices:

```bash
sudo modprobe pktgen
# Set gen and dut_mac to the generator port and the cabled DUT's MAC.
gen=enp193s0f1np1
dut_mac=$(cat /sys/class/net/enp129s0f1np1/address)  # same-host example
sudo bash -s -- "$gen" "$dut_mac" <<'PKTGEN'
set -euo pipefail
thread=/proc/net/pktgen/kpktgend_16
if grep -Eq '^(Running|Stopped):[[:space:]]*[^[:space:]]' "$thread"; then
    echo 'pktgen thread already in use' >&2; exit 1
fi
trap 'echo rem_device_all > "$thread"' EXIT
echo "add_device $1" > "$thread"
dev=/proc/net/pktgen/$1
echo 'count 20000' > "$dev"
echo 'clone_skb 0' > "$dev"
echo 'pkt_size 128' > "$dev"
echo 'ratep 20000' > "$dev"
echo "dst_mac $2" > "$dev"
echo start > /proc/net/pktgen/pgctrl
cat "$dev"  # expect Result: OK and the requested count
PKTGEN
# Unload only if pktgen was absent before this test and no other user needs it:
# sudo modprobe -r pktgen
```

`pgctrl start` starts every configured pktgen thread; verify the module is idle
before using this manual smoke test. The archived traffic gate refuses occupied
threads and cleans up its devices/module automatically. Observe return frames
with `sudo tcpdump -p -i "$gen" -c 10 -nn -e` started before sending.

The manager must log `AF_XDP <interface> zero-copy active: yes` for each active
socket. Port 1 JSON stats should show positive `zc_rx_packets`/`zc_tx_packets`,
zero copy counters, and `unsupported_mbuf:0`. Illustrative excerpts (the real
stats lines contain more fields):

```json
{"port":"port1","zero_copy":true,"zc_rx_packets":20000,"zc_tx_packets":20000,"copy_rx_packets":0,"copy_tx_packets":0,"unsupported_mbuf":0}
{"frame_audit":true,"frames":65536,"free":49152,"kernel_fill":16384,"tx_inflight":0,"unaccounted":0,"overcounted":0}
```

RX/TX counts may differ during a live snapshot; compare after quiescence.
`unsupported_mbuf` counts rejected NF packet representations. `frame_audit`
appears at shutdown in combined mode and counts frames still posted to the
kernel as well as free/in-flight frames. Require both discrepancy fields zero.
Use the exact archived [hardware gates](docs/reproducing.md) for stronger
ownership/path verification than a smoke test.

### Troubleshooting

| Symptom | Check / correction |
|---|---|
| XDP attach fails / `EBUSY` | Inspect `ip -details link show dev <if>` and `sudo bpftool net`; stop the owning application. Detach only a known stale program belonging to your test. |
| EAL cannot allocate rings despite free hugepages | Check the EAL master CPU's NUMA node and NIC-local pages. On amma CPU23 is node 2; use `--master-lcore 24` for node 3. |
| `zero-copy active: no` / XSK bind unsupported | Verify driver native-XDP and XSK zero-copy support, queue existence and MTU. This launcher requests `-z` and should fail rather than silently use copy mode. |
| UMEM reservation fails | Check `HugePages_Free`, the NIC node's 2 MiB reservation, hugetlbfs mount and other EAL users. Reclaim idle reservations or provision memory before retrying. |
| Worker creation / core overlap failure | Use `lscpu -e`; EAL must enable every manager/NF/worker CPU. Each packet worker/NF needs its own CPU; control and IRQ share only where explicitly configured. |
| Traffic arrives on NIC but not manager | This build owns queue 0; use one combined channel and check the cabled peer/MAC. Keep IRQs off packet workers and stop irqbalance during the measurement. |
| `unsupported_mbuf` rises / frame audit differs | Check the NF contract in the design document. Preserve the failing log and stop performance acquisition until ownership errors are resolved. |

## Final results

The final dataset contains **96 selected runs, 32 size cases and eight variants**.
Each size uses three independent 30-second runs after five-second warmups.
Sizes include Ethernet FCS. These are fixed-load stress observations with loss
retained; a row is not a maximum zero-loss or line-rate claim.

The separate [loss/load campaign](results/review-progress/README.md) now
contains all 32 cases: 800 selected points, 160 five-run summaries with 95%
intervals, and latency CDFs at 10/50/90% of confirmed NDR. DPDK l2fwd at
512/1024 bytes reached a generator ceiling; its passing observations do not
establish maximum DUT capacity. Latency is delivered-packet generator round
trip, and losses remain explicit. This new campaign does not replace the
historical overload observations below or complete the other review experiments.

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

In the historical overload runs, O2A forwards 4.5–13.8× KNI's packets. The new
loss-bounded campaign reverses that comparison: at ≤0.1% loss, the recorded
O2A PDR is 0.164–0.166 Mpps versus KNI's 0.306–0.348 Mpps. The overload ratio
does not establish a benefit at a loss-bounded operating point.

| Frame bytes | O2A PDR Mpps | KNI PDR Mpps |
|---:|---:|---:|
| 64 | 0.165820 | 0.312565 |
| 128 | 0.164554 | 0.348120 |
| 512 | 0.164651 | 0.325509 |
| 1024 | 0.164255 | 0.305628 |

The [O2A/KNI investigation](docs/o2a-kni-investigation.md) confirms these
end-to-end observations and records a stage/physical-counter versus collector
receipt mismatch. The loss location and any manager implementation defect
remain unresolved. These complete pipelines also differ in NF execution and
active workers; their costs do not isolate the IPC conversion alone.

The controlled interleaved A/B is the main copy-removal evidence. Same harness,
generator, chain, core budget and requested loads; three 30-second runs per size
for each build, all **24 valid**. Copy revision `cc8b53a`, zero-copy revision
`be49d2e`; these are historical stress runs, separate from the final 96 rows.
All four sizes and per-run points are retained in `results/ab/`; run
`python3 analysis/ab_results.py --check` to reproduce the summary.

| Frame | Copy Mpps | Zero-copy Mpps | Gain | Cycles/packet, copy → ZC | Cache misses/packet, copy → ZC |
|---:|---:|---:|---:|---:|---:|
| 64 B | 2.947 | 3.847 | +30.5% | 5624 → 4319 | 30.6 → 12.8 |
| 128 B | 2.962 | 3.776 | +27.5% | 5592 → 4388 | 37.4 → 12.9 |
| 512 B | 2.939 | 3.888 | +32.3% | 5636 → 4262 | 70.8 → 12.7 |
| 1024 B | 2.517 | 3.853 | +53.1% | 6582 → 4299 | 84.6 → 12.8 |

Historical correctness evidence: combined-mode shutdown audits accounted for
65,536/65,536 frames, including six real `bridge` NF restarts under load (three
SIGTERM, three SIGKILL). Validation gates recorded zero illegal transitions.
A separate prototype survived 30 SIGKILLs with reclaim, and its five-second
libc `memcpy` uprobe audit recorded zero packet-sized copies. This audit does
not observe inlined copies; source/binary checks and RX/TX address identity
provide complementary evidence. See [design and verification](docs/zero-copy.md).

Historical **bidirectional** tests sustained about **2.6 M handoffs/s**:
median A2O/O2A rates were 0.81/1.85 Mpps at 64 B and 0.77/1.79 Mpps at 1024 B.
These count boundary handoffs, not delivered four-hop throughput. Six zero-copy
runs passed frame conservation; all six copy-design runs failed ownership
checks (Slice-A double returns), so no copy throughput ratio is valid. They
used different boundaries and kernel pktgen, and are not the missing final
A2O/bidirectional matrix. Evidence and exact commands are linked in
[reproduction notes](docs/reproducing.md).

The 64 B ONVM-only result (3.97 Mpps, two NFs, about five active cores) is below
original OpenNetVM (7.43 Mpps, two NFs, about seven active cores), and below
the one-NF FLASH vanilla-kernel result (4.57 Mpps, about two active cores).
ONVM-only costs about 4,180 cycles/delivered packet versus FLASH's about 1,500.
The single receive queue's kernel softirq work saturates near 4 Mpps on this
setup; the data does not establish that multiple queues will scale the manager.
O2A uses a nine-core budget, about 15.7k cycles/delivered packet and roughly
10 ms p50 under overload. Our contribution is kernel-owned NICs with compatible
DPDK NFs and zero-copy native↔DPDK interoperability. It is not a universal
throughput or CPU-efficiency win over these differently configured baselines.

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

FLASH two-NF copy chaining also requires its kernel routing interface; the
current stock-kernel feasibility probe returned `ENOENT`. See the
[pinned source and host evidence](docs/flash-two-nf.md); no two-NF FLASH result
is claimed.

The standalone rows measure one isolated path at a time. Simultaneous
independent-port, A2O and bidirectional operation are implemented, but their
final performance matrices are not part of this dataset. The four-hop O2A/KNI
matrix is the completed IPC comparison.

## Analysis and validation

```bash
make analysis
make analysis-review  # new 32-case loss/load campaign, separate from historical runs
make analysis-handover  # stopped 11-case chain checkpoint; read-only
make test
```

`make analysis` validates the 96 rows in [results/runs.csv](results/runs.csv),
their scalar provenance, the A/B evidence and the eight new route gates/six
low-load correctness points, and verifies that the final table is reproducible. `python3 analysis/results.py` regenerates that table.
The scalar files preserve original selected-point hashes and dataset origins.
Full packet bitmaps, raw latency samples, source archives and hardware audit
logs stay on the benchmark server and the `cross-chain-communication` archival
branch; their paths and audit hashes are in `results/provenance.json`.

`make verify-release` additionally checks the frozen release C/H hashes; normal
maintenance changes do not fail `make test` or `make analysis` solely because
they differ from the measured snapshot. Original measured hashes remain in
`results/measured-source-sha256.json`.

`make test` runs local packet/frame, pinned-mbuf and IPC ownership tests,
launch-mode tests and result-consistency checks. It uses no NIC traffic and
does not change kernel, IRQ, channel or hugepage settings. Hardware identity,
zero-copy and restoration audits were completed during acquisition; scalar
analysis does not repeat those omitted raw-data checks.

The [reproduction guide](docs/reproducing.md) pins the archived harness and
sequenced generator with exact build/run commands. The
[review status](docs/review-status.md) tracks all 16 evaluation gaps and the
remaining raw-data publication work; the existing data is insufficient for
the full paper evaluation requested in the review.

The maintained tree contains the manager/NF runtime, build and launch scripts,
focused tests, selected measurement records and validated scalar/CDF exports.
The DPDK gitlink is the only vendored dependency. Full raw packet/latency data
and intermediate benchmark builds remain on the server; the review status
links to the published benchmark tooling branches.

## License and attribution

Project code retains its BSD license and upstream copyright notices; see
[LICENSE](LICENSE). The ONVM ABI/NF library and examples derive from
[OpenNetVM](https://github.com/sdnfv/openNetVM). DPDK and cJSON retain their
upstream licenses in their respective sources. The FLASH measurement uses
the [original FLASH repository](https://github.com/networkedsystemsIITB/flash)
as a vanilla-kernel, one-NF baseline.
