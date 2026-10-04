# KNI + kernel + physical NIC recirculation baseline

This is the B4 alternative architecture. It runs two logical NFs on the DPDK
ingress side, injects their output into Linux through DPDK 20.05 `rte_kni`,
redirects that ephemeral netdev through an owned kernel `tc` rule to DUT Port
0, physically transmits to generator Port 0, and reflects exactly once into
the DUT Port 0 AF_XDP two-NF chain.
The final packet is transmitted to the generator collector.

The wire-state transition is explicit:

```text
path_id=10, hop_count=2  --generator XDP_TX-->  path_id=11, hop_count=2
path_id=11, hop_count=4  --generator XDP_PASS--> final collector
```

The fail-closed audit requires the reflector to observe exactly two benchmark
frames per offered sequence: one transition and one final frame. It also
requires exact counters at all four logical NFs, final path ID 11, hop count 4,
valid sequences, zero controlled drops, and an unchanged default route.

Build as the normal repository user, using only existing dependencies:

```bash
bench/baselines/kni_bridge/setup.sh
bench/baselines/kni_nic/build.sh
```

Run the transactional correctness point as root:

```bash
sudo bench/baselines/kni_nic/run.sh \
  --output bench/results/stage14-kni-nic --duration 10 --rate-pps 100
```

The runner refuses a pre-existing KNI module, KNI netdev, XDP attachment, a
global address on DUT Port 0, or any benchmark port used by the default route.
It marks only the runner-owned ephemeral KNI netdev unmanaged so the host
network manager cannot bring it down, and records ownership before changing
state. Cleanup removes only the owned `clsact` qdisc on that ephemeral
netdev, stops only registered processes,
restores the four benchmark NICs/CPU/hugepages/XDP snapshots, and unloads only
the module it loaded. The generator Port 0 MTU is snapshotted and temporarily reduced to
1500 only when mlx5 cannot attach single-buffer native XDP at its configured
jumbo MTU; cleanup restores the exact original value.

This baseline measures the aggregate cost of KNI handoff, the Linux kernel
path, and physical NIC recirculation. It must not be reported as isolated KNI
cost.
