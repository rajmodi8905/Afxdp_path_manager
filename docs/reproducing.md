# Build and run XPM

## Dependencies

The evaluation used Ubuntu 22.04, Linux 6.8, mlx5 with native XDP and AF_XDP zero copy, GCC 11, Clang/LLVM 14, libxdp 1.6.3, and the pinned DPDK 20.05 submodule.

```sh
sudo apt-get install build-essential git clang llvm pkg-config libelf-dev \
  zlib1g-dev libpcap-dev libbpf-dev libnuma-dev python3 m4 ethtool iproute2

git clone --branch v1.6.3 --depth 1 https://github.com/xdp-project/xdp-tools.git
make -C xdp-tools -j2 libxdp PREFIX=/usr
sudo make -C xdp-tools libxdp_install PREFIX=/usr
sudo ldconfig

git submodule update --init --recursive
target=x86_64-native-linuxapp-gcc
make -C dpdk config T="$target" O="$target"
make -C dpdk O="$target" -j2 RTE_DEVEL_BUILD=n \
  CONFIG_RTE_KNI_KMOD=n CONFIG_RTE_EAL_IGB_UIO=n \
  CONFIG_RTE_LIBRTE_MLX5_PMD=n CONFIG_RTE_LIBRTE_PMD_AF_XDP=n
make build
make test
```

Run the submodule and build commands from the XPM checkout. Set `RTE_SDK` if the pinned SDK is built in another directory with the same target layout. The manager is written to `onvm/onvm_mgr/build/onvm_mgr_combined`. The [SDK patch](dpdk-sdk.patch) records the change from upstream DPDK.

## Testbed setup

Use dedicated NIC ports with native XDP and AF_XDP zero-copy support. Keep the ports bound to their kernel drivers. Configure one combined queue on each test port, identify its interrupts, and select CPUs local to the NIC's NUMA node for the workers. Provision 2 MiB hugepages on the node used by EAL and mount a hugetlbfs there. The evaluation provisioned 1,024 pages for the DUT. Set a distinct `FILE_PREFIX` for each deployment.

Copy `config/manager.env` to `config/local.env` and edit the interfaces, worker CPUs and hugepage mount. Check the launcher with `--dry-run` before starting it with privileges. The modes are `independent`, `o2a`, `a2o`, `bidir`, `native-only`, and `onvm-only`. Use `--duration SECONDS` for bounded trials and restore NIC, IRQ and hugepage settings after the run.
