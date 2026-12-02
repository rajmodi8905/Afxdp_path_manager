# Minimal Combined-Architecture Manual Test

Run every command from:

```bash
cd /home/raj.modi/Afxdp_path_manager
```

These commands use the verified server layout and the existing `/mnt/huge`
2 MiB hugetlbfs mount.

## 1. Allocate hugepages

This allocates 1024 two-MiB pages (2 GiB) on DUT NUMA node 3:

```bash
echo 1024 | sudo tee /sys/devices/system/node/node3/hugepages/hugepages-2048kB/nr_hugepages >/dev/null
```

## 2. Build the combined binary and required NFs

This is one shell command and does not call a repository script:

```bash
make -C onvm/onvm_mgr/afxdp clean all && make -e -C onvm/lib -j2 RTE_SDK="$PWD/dpdk" RTE_TARGET=x86_64-native-linuxapp-gcc CONFIG_RTE_LIBRTE_MLX5_PMD=n && make -e -C onvm/onvm_nflib -j2 RTE_SDK="$PWD/dpdk" RTE_TARGET=x86_64-native-linuxapp-gcc CONFIG_RTE_LIBRTE_MLX5_PMD=n && make -e -C examples/simple_forward -j2 RTE_SDK="$PWD/dpdk" RTE_TARGET=x86_64-native-linuxapp-gcc CONFIG_RTE_LIBRTE_MLX5_PMD=n && make -e -C examples/bridge -j2 RTE_SDK="$PWD/dpdk" RTE_TARGET=x86_64-native-linuxapp-gcc CONFIG_RTE_LIBRTE_MLX5_PMD=n && make -e -C onvm/onvm_mgr clean MODE=COMBINED RTE_SDK="$PWD/dpdk" RTE_TARGET=x86_64-native-linuxapp-gcc CONFIG_RTE_LIBRTE_MLX5_PMD=n && make -e -C onvm/onvm_mgr -j2 MODE=COMBINED RTE_SDK="$PWD/dpdk" RTE_TARGET=x86_64-native-linuxapp-gcc CONFIG_RTE_LIBRTE_MLX5_PMD=n
```

The resulting manager is `onvm/onvm_mgr/build/onvm_mgr_combined`.

## 3. Launch the manager

### Two NFs on each port

Port 0 runs `simple_forward -> simple_forward`. Port 1 runs
`simple_forward -> bridge`. This line forces both DUT ports to queue 0 and
records manager output in `/tmp/afxdp-combined-manager.log`:

```bash
sudo ethtool -L enp129s0f0np0 combined 1 && sudo ethtool -L enp129s0f1np1 combined 1 && sudo env AFXDP_HUGE_DIR=/mnt/huge AFXDP_FILE_PREFIX=afxdp_manual_2nf AFXDP_MANAGER_CORE=1 AFXDP_NATIVE_NF_CORES=26,27,2,3 AFXDP_ONVM_NF_CORES=30,31,8,9 stdbuf -oL -eL onvm/onvm_mgr/build/onvm_mgr_combined -l 0-3,8-9,24-31 -n 4 --master-lcore 24 --huge-dir=/mnt/huge --file-prefix=afxdp_manual_2nf -- -d enp129s0f0np0 -D enp129s0f1np1 -Q 0 -N -z -f "$PWD/onvm/onvm_mgr/afxdp/af_xdp_kern.o" -C simple_forward,simple_forward -L 2 -R 10 -v 2>&1 | tee /tmp/afxdp-combined-manager.log
```

### Three NFs on each port

Port 0 runs three `simple_forward` NFs. Port 1 runs
`simple_forward -> simple_forward -> bridge`:

```bash
sudo ethtool -L enp129s0f0np0 combined 1 && sudo ethtool -L enp129s0f1np1 combined 1 && sudo env AFXDP_HUGE_DIR=/mnt/huge AFXDP_FILE_PREFIX=afxdp_manual_3nf AFXDP_MANAGER_CORE=1 AFXDP_NATIVE_NF_CORES=26,27,2,3 AFXDP_ONVM_NF_CORES=30,31,8,9 stdbuf -oL -eL onvm/onvm_mgr/build/onvm_mgr_combined -l 0-3,8-9,24-31 -n 4 --master-lcore 24 --huge-dir=/mnt/huge --file-prefix=afxdp_manual_3nf -- -d enp129s0f0np0 -D enp129s0f1np1 -Q 0 -N -z -f "$PWD/onvm/onvm_mgr/afxdp/af_xdp_kern.o" -C simple_forward,simple_forward,simple_forward -L 3 -R 10 -v 2>&1 | tee /tmp/afxdp-combined-manager.log
```

Leave the manager running. In a second terminal, run:

```bash
cd /home/raj.modi/Afxdp_path_manager
./send_traffic.sh
```

The default is one million 128-byte wire frames per port, sent simultaneously.
The script prints offered pktgen throughput, manager and NIC deltas, and every
NF's counters. To select another size or packet count:

```bash
PACKET_COUNT=10000000 PKT_SIZE=1020 ./send_traffic.sh
```

`PKT_SIZE` excludes the four-byte FCS: use `60`, `124`, `508`, or `1020` for
64-, 128-, 512-, or 1024-byte wire frames. Press `Ctrl-C` in the manager
terminal after testing.
