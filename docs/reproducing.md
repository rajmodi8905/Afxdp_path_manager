# Build, run, and reproduce XPM

## Install and build

The evaluation used Ubuntu 22.04, Linux 6.8, mlx5 with native XDP and AF_XDP zero copy, GCC 11, Clang/LLVM 14, libxdp 1.6.3, and the DPDK 20.05 submodule. The manager keeps its NICs bound to their kernel drivers.

Install the build dependencies on Ubuntu 22.04 and build the pinned libxdp version.

```sh
sudo apt-get install build-essential git clang llvm pkg-config libelf-dev \
  zlib1g-dev libpcap-dev libbpf-dev libnuma-dev python3 m4 ethtool iproute2

git clone --branch v1.6.3 --depth 1 https://github.com/xdp-project/xdp-tools.git
make -C xdp-tools -j2 libxdp PREFIX=/usr
sudo make -C xdp-tools libxdp_install PREFIX=/usr
sudo ldconfig

git clone --recurse-submodules https://github.com/rajmodi8905/Afxdp_path_manager.git
cd Afxdp_path_manager
target=x86_64-native-linuxapp-gcc
make -C dpdk config T="$target" O="$target"
make -C dpdk O="$target" -j2 RTE_DEVEL_BUILD=n \
  CONFIG_RTE_KNI_KMOD=n CONFIG_RTE_EAL_IGB_UIO=n \
  CONFIG_RTE_LIBRTE_MLX5_PMD=n CONFIG_RTE_LIBRTE_PMD_AF_XDP=n
make build
make test
```

The [SDK patch](dpdk-sdk.patch) records the change from upstream DPDK. Both SDK commands use the same output directory. To use an existing SDK built with that layout, set `RTE_SDK` to its source directory. The resulting manager is `onvm/onvm_mgr/build/onvm_mgr_combined`.

## Prepare a host and start the manager

Use dedicated test ports with native XDP and AF_XDP zero-copy support. Identify each port's NUMA node and queue-0 interrupt with `ethtool -l`, `/proc/interrupts`, and the interface's `device/numa_node` and `device/msi_irqs` sysfs entries. Configure one combined queue per test port. Keep the RX/TX workers and their memory on the appropriate NUMA node, and pin queue interrupts deliberately. For the evaluated mixed-chain host, the two worker groups ran on CPUs 24–31 and the control thread and queue interrupts used CPU 23. Record original channel and IRQ settings before changing them.

Provision 2 MiB hugepages on the NUMA node used by EAL and mount a hugetlbfs for this instance. The evaluation allocated 1,024 pages on that node. Build and test at normal user privilege, and use a dedicated `FILE_PREFIX` for the runtime.

```sh
cp config/manager.env config/local.env
# Edit the interfaces, worker CPUs, HUGE_DIR, and FILE_PREFIX for this host.
./scripts/run_manager.sh --config config/local.env --mode o2a --dry-run
sudo ./scripts/run_manager.sh --config config/local.env --mode o2a
```

The launcher also supports `independent`, `a2o`, `bidir`, `native-only`, and `onvm-only`; `--duration SECONDS` bounds the run. Restore the channel count, IRQ affinities, and hugepage allocation after stopping the manager.

## Check the released results

`make analysis` verifies the checked-in results and paper outputs. `make verify-release` additionally checks the runtime source snapshot and pinned DPDK gitlink. The commands do not drive the NICs. To reconstruct the paper results from the per-run records, use [the paper reproduction commands](../paper/README.md#regenerate-the-evaluation). The [campaign description](paper-final-campaign.md) covers hardware acquisition.
