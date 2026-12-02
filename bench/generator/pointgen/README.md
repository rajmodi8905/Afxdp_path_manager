# Sequenced DPDK generator/collector

This repository-local application complements the pinned DPDK-Pktgen build.
The existing Pktgen Lua profiles cannot emit the benchmark ABI or raw latency
samples. This application uses the existing isolated mlx5 DPDK target; it
installs nothing and changes no DUT packet-processing implementation.

Every packet retains the existing 20-byte benchmark header. A 17-byte extension
adds a full 64-bit sequence, a per-process run identity, and a warmup/measurement
phase. The extension fits within a 64-byte Ethernet frame including FCS. Every
received final packet is checked for sequence uniqueness/order, path, hop count,
frame size and MACs. Timestamps use the generator's shared timer clock. Raw
latency samples are retained, with deterministic sequence-based sampling when
the full distribution would exceed the bounded sample buffer.

The generator warms up, writes `ready`, and waits for its controller to create
`start`. It then measures the requested interval, allows two seconds for drain,
and writes `result.json` and `latency-us.txt`. TX and RX run on separate pinned
generator cores. Allocation shortfalls, collector hardware errors, actual rate,
and sample overflow remain explicit; an incomplete run exits unsuccessfully.

The optional physical-recirculation mode performs the generator-side hop-2
reflection in the DPDK collector and accepts final packets only at hop 4.
This replaces the generator's XDP reflector, outside the DUT. Its mechanism
must be recorded separately from the older XDP-reflector KNI measurements;
the DUT still traverses DPDK NFs, KNI, Linux, physical recirculation, and native
AF_XDP NFs. Do not merge the two generator configurations silently.

Build as the ordinary repository user with explicit target selection:

```bash
make -C bench/generator/pointgen \
  RTE_SDK="$PWD/dpdk" RTE_TARGET=x86_64-generator-linuxapp-gcc
```

`calibrate.sh OUTPUT` is a root-only bounded XDP_TX qualification that restores
owned host changes. It produces no final capacity claim. Full campaign
integration and hardware qualification must pass before paper measurements.
