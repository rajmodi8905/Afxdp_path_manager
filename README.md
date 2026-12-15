# XPM

XPM chains native AF_XDP and source-compatible OpenNetVM network functions (NFs) on kernel-owned NICs. One shared UMEM holds the packet payloads. Native NFs use frame descriptors, and OpenNetVM NFs use a permanent pinned DPDK mbuf per frame. A handoff transfers ownership of the original buffer.

## Architecture

```mermaid
flowchart LR
    P0["Port 0 · AF_XDP"] <--> A["Native NF chain"]
    P1["Port 1 · AF_XDP"] <--> O["OpenNetVM NF chain"]
    A <-->|"Ownership transfer"| O
    U[("Shared UMEM")] --- A
    U --- M["Pinned mbuf per frame"] --- O
```

The measured configuration uses one queue per port and exercises the OpenNetVM-to-native direction. OpenNetVM NFs are rebuilt against XPM's library and must use single-segment, single-reference packets. See the [design](docs/zero-copy.md) for ownership rules and failure handling.

## Results

Throughput is delivered goodput at **≤0.1% loss** unless a fixed load is stated. Rates use forwarding NFs.

| Experiment | Result |
|---|---|
| Four-NF mixed chain vs. the KNI detour, 64 B | **3.65 vs. 0.40 Mpps** on the main evaluation build. Near 0.36 Mpps, XPM uses **51% more cycles per delivered packet**, with **35% fewer cache misses** and p99 RTT of **50 vs. 2,300 µs**. |
| Same mixed chain with transfer vs. copy | **1.48×** the goodput at 1024 B. At 64 B the copy path delivers about **3% more**. At a shared 1.2 Mpps, transfer cuts misses by **48%** at 1024 B, with cycles per packet within **1%**. |
| ONVM-only zero copy vs. the earlier copying build | At equal **1 Mpps** goodput, **27–70% fewer cache misses per packet**, with cycles essentially unchanged. |
| Native-only and ONVM-only references | Two native NFs deliver within **2–4%** of single-NF FLASH. XPM's ONVM chains deliver **1.04–1.06×** the rate of the fixed AF_XDP PMD at 64 B. |
| Recovery build | **20/20** NF restarts and clean frame audits in the measured trials. The 64 B mixed chain delivers **3.63 Mpps** on that build. Across ten before/after cases, goodput changed by **−0.6% to +2.6%**. |

See the [paper](paper/README.md) and [evaluation records](results/README.md) for the 1–4 NF sweep, matched baselines, model test, and build provenance.

## Install and run

Clone with the pinned submodule and follow [installation and host setup](docs/reproducing.md#install-and-build). Set the interfaces, CPU placement, and hugepage mount in `config/local.env` using `config/manager.env` as a template.

```sh
make build
./scripts/run_manager.sh --config config/local.env --mode o2a --dry-run
sudo ./scripts/run_manager.sh --config config/local.env --mode o2a
```
