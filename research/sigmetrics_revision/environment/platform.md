# Experimental environment and provenance

The manuscript input is `e3dbb583bdc210ca3d7a428f5f8e6a49630c109d`. The execution brief SHA-256 is `54726350b17ef55f05996e89b4bf5a8f0cb1e912465304903a0fbed41ff76f26`. The public acquisition tree is pinned at `6dbdf3b587231445c0c00a5a56b5169ff7ce819d`. The E1 input snapshots are retained in the private local archive listed in [the E1 report](../campaigns/e1-historical/report.md).

| Component | Archived O2A and current read-only checks |
|---|---|
| CPU topology | Dual AMD EPYC 7302, SMT disabled, 32 online logical CPUs, NUMA 0/1/2/3 on 0–7/8–15/16–23/24–31 respectively |
| Platform | Ubuntu 22.04.5 LTS, Linux `6.8.0-138-generic`; current governor observed as `performance` on CPUs 23 and 24 |
| Networking | Two BlueField-2/ConnectX-6 Dx devices, PCI IDs `15b3:a2d6`, mlx5_core, firmware `24.41.1000` in historical metadata. Four dedicated 100 Gb/s cabled ports with carrier. Management is on a different NIC. Historical DUT ports use NUMA 3, generator ports NUMA 2. DPU-side OVS uses MAC learning. |
| Socket and memory | Driver-mode AF_XDP with zero-copy verified in release audits. Queue 0 per DUT port. Shared UMEM with 65,536 aligned 4 KiB frames, two 32,768-frame home slices and 2 MiB hugepages. RX/TX/FILL/CQ rings 8,192 each. Native NF rings 16,384 entries, IPC ring 8,192. Configured AF_XDP batch 256, ONVM burst 32. Historical IOMMU translated DMA. |
| O2A CPU placement | Controller CPU 0, generator CPUs 1–22 with ten queues in sampled O2A runs, measured DUT CPUs 23–31. CPU 23 on NUMA 2 handles supervision and both served IRQs. NUMA 3 uses CPU 24 (port 0 RX/EAL main), 25 (port 0 TX), 26–27 (native workers), 28 (port 1 RX), 29 (port 1 TX), 30–31 (ONVM secondaries). `00526-pdr-3650746-r5` affinity, IRQ plan and manager log independently agree. DPU ARM cost was outside the host PMU budget. |
| CPU metrics | Allocated CPUs are the reserved budget. Active core-equivalents are summed MPERF/TSC C0 occupancy. Useful work estimates use profiled packet-moving loop iterations, which can include preemption and do not cover all kernel activity. |
| Local SDK/toolchain | Existing DPDK `51e83370924aca9b912c521500a3e6f06e4b7f71` clean source checkout, `VERSION=20.05.0`, GCC 11.4.0, GNU ld 2.38, Clang 14.0.0, libbpf 0.5.0, libxdp 1.6.3. Built via `RTE_SDK=<pinned-built-sdk> make build`. Build transcript retained privately. |
| Access | The default session was confined to CPU 0 with `NoNewPrivs=1`. The read-only approved host path initially validated existing sudo and successfully probed CPUs 23–31 from a disposable unit in the existing benchmark slice. The later preflight for the new MTU point stopped at `sudo: a password is required`. No traffic or host hardware settings were changed in this pass. |

| Binary | Main historical SHA-256 | Local release verification SHA-256 |
|---|---|---|
| Manager | `9dfe0d3d062787ec29cef575ead5042f0e2eb7e77d22f7a68b19332806ce796a` | `4019df6fb84cec802a8cdc1cd7ceae59605ce82708c3fd4fabc6aabb15cc7ca3` |
| `simple_forward` | `5987caf29172eb89cc3c2178c6a9e5bf61fac1ef89a08b7ab10ab1dea84f7981` | `41789c9d05f9e16774ff1e645fd301a1f690daa77dda68cea5069cf86a1153ce` |
| `bridge` | `c5a2c2247d855bc1a0a86f023ca1b9ccc0319de17a86f4ba476544eb7b674add` | `e6878a18a203a88fc7c0b40b43e215103ded164eb94f4039ef1b4482167b2ff4` |
| Capacity generator | `5ee6293c67fa0d8fedf976dcf4a23ad62a7808296220a3caf69a91d48c0fcc9c` | Existing historical binary inspected by hash |
| Local XDP ELF | See historical `acquisition-manifest.json` | `4e2538f990e4198c7b31bbc22e532ee1f31177d73fa78e566c10faa76574fc5a` |

Local executable build IDs in table order are `e8597920da26a6e7c9e81ab1e04b515d1620b0db`, `6b5ecabd5e7e254cdf8e1ba2ed7ec5c5bcfbaadb` and `1b10beeae511cbd9f0c9849bb7844d7c238b21b4`. Local binaries establish buildability only. Historical manager, generator source and flags remain in their respective acquisition and generator-build manifests. An uninitialized submodule caused the historical `versions.dpdk_sha` field to contain the parent XPM SHA. Use the separate gitlink and versioned SDK build records for historical attribution. The metadata collector now distinguishes the indexed SDK pin from a checked-out submodule.
