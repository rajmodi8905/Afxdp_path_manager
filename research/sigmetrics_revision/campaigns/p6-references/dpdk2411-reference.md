# P6-B · Contemporary DPDK AF_XDP reference (DPDK 24.11 LTS)

Status: **blocked on the amma build environment** (an inconsistent libbpf install). Source, verification, build script and harness integration are ready.

## Provenance (verified 2026-12-16 IST)

- Release: DPDK 24.11.8 (LTS, latest 24.11 point release listed on fast.dpdk.org; core.dpdk.org lists it as released 14 October 2026).
- `dpdk-24.11.8.tar.xz`: MD5 `622341d66931f42e01c388bfd58bd0de` matches the value published on https://core.dpdk.org/download/. SHA-256 `f3dbfac841b2db8e53a97d68a5e14ebc943327a955f0afb97f8c14f544fbc4aa`.
- Independent check: the extracted tree is identical (`diff -rq`, excluding `.git`) to tag `v24.11.8` of https://github.com/DPDK/dpdk-stable, which resolves to commit `cb06148972390d1b4727ed4a3b3dae0590d1dcfc` ("version: 24.11.8").
- All of this is pinned in `bench/baselines/dpdk2411_af_xdp/versions.lock` and re-checked by `setup.sh`.

## Build attempt and blocker

`setup.sh` (user `raj.modi`, no root, `nice -n 19 ninja -j2`) on amma, prefix `~/xpm-next/p6-references/dpdk-24.11`, with drivers `bus/vdev,mempool/ring,net/af_xdp`, app `test-pmd` and example `l2fwd`. Meson found libxdp 1.6.3 (`/usr/local`) and libbpf 0.5.0 (`libbpf-dev 1:0.5.0-1ubuntu22.04.1`). 509 of 543 targets built; the build then failed in `drivers/net/af_xdp/rte_eth_af_xdp.c`:

```
drivers/net/af_xdp/compat.h:108: error: incompatible type for argument 1 of 'bpf_prog_load'
drivers/net/af_xdp/compat.h:108: error: too few arguments to function 'bpf_prog_load'
```

Cause: `/usr/include/bpf/libbpf_version.h` declares libbpf **1.8** (`libbpf.h` dated 15 July, although dpkg lists the file as owned by libbpf-dev 0.5.0), while the only libbpf library on the host is `libbpf.so.0.5.0`. DPDK's link probes against 0.5.0 report `bpf_object__next_program: NO` and `bpf_xdp_attach: NO`, so `compat.h` picks the pre-1.0 `bpf_prog_load(path, type, obj, fd)` call, which the 1.8 header declares with the 1.x signature. `libxdp.so.1` itself links `libbpf.so.0`. Under the rule that setup never installs or repairs system packages, this path stops here. `setup.sh` now detects the header/library major-version mismatch before configuring and exits with `missing build dependency: consistent libbpf: headers 1.x vs library 0.5.0`.

Options, all needing an explicit decision and none taken:
1. An administrator restores consistency (reinstall `libbpf-dev` 0.5.0 headers, or install a matching libbpf 1.x library system-wide). This needs root and changes the host that XPM itself is built on: XPM's manager records `AFXDP_BUILD_LIBBPF=0.5.0` and compiles against the same headers.
2. Build libbpf v1.x from source into a user prefix and point `PKG_CONFIG_PATH`/`CPATH` and `LD_LIBRARY_PATH` at it. Risk: the process would load `libbpf.so.1` (DPDK) and `libbpf.so.0` (through `libxdp.so.1`). libxdp would then have to be rebuilt in the same prefix as well, which goes beyond a light build.
3. Use a DPDK that predates the 1.x API split. That is not contemporary and gives no new information over the archived 20.05 PMD.

## Harness integration (ready, untested on hardware)

- `bench/baselines/dpdk2411_af_xdp/run.sh` (variant `dpdk2411_af_xdp_testpmd`, point mode only). It launches `dpdk-testpmd -l 24,28 --main-lcore 24 --no-pci --vdev net_af_xdp0,iface=$DUT_AF_XDP,start_queue=0,queue_count=1,busy_budget=64 -- --nb-cores=1 --rxq=1 --txq=1 --rxd=2048 --txd=2048 --forward-mode=macswap --stats-period 1`. It checks the binary against the build manifest, holds one combined channel, takes the same xdp/nic/cpu/hugepage snapshots and restores them, records `reference-config.json` (including a `napi_defer_hard_irqs`/`gro_flush_timeout` readback, left unchanged), and measures through `bench_measure_paper_point`, i.e. the same capacitygen generator, validation and loss accounting as every other variant.
- Registered in `run_point.py`, `measure_point.py` (hops 0, path 15), `capacity_support.py` (DUT_AF_XDP, one queue, IRQ on CPU 31) and as an opt-in `ndrpdr.py` variant, with 1518 B as an opt-in size.
- Per-packet work: MAC swap only, the same as the existing `xdp_tx`/`dpdk_l2fwd` single-kind references (hops 0). It is a single-kind I/O reference, not an NF chain.

## Does modern ONVM-on-AF_XDP (24.11 PMD, shared UMEM) change the stock-ONVM comparison?

From documentation and source (24.11.8 `doc/guides/nics/af_xdp.rst`, `drivers/net/af_xdp/rte_eth_af_xdp.c`):

- **Shared UMEM** (`shared_umem=1`) shares one UMEM only between sockets whose (netdev, queue) contexts differ, and only when their RX queues use the same mempool (`get_shared_umem`, lines 1085-1127). Combinations on the same netdev and queue are rejected (doc "Limitations: Shared UMEM").
- **Zero-copy TX** happens only when `RTE_MBUF_DIRECT(mbuf) && mbuf->pool == umem->mb_pool` (`af_xdp_tx_zc`, line 561); otherwise the PMD allocates from the UMEM pool and copies. 20.05 has the same rule.
- **Multi-process**: since 23.x the primary passes the XSK fds to secondaries over EAL IPC (`rte_eth_af_xdp.c` lines 2333-2420, 2514), so a secondary *can* do port I/O. ONVM NFs do no port I/O; the manager owns it.

Effect on the matched comparison: the matched stock-ONVM-on-AF_XDP point (`upstream_onvm_af_xdp`) receives and transmits on **one** port and queue (`DUT_DPDK`, queue plan `{0}`), with mbufs from the port's own pool. Its TX is therefore already zero-copy under the 20.05 rule, and shared UMEM, which only matters across distinct ports or queues, does not apply. The two parts that do differ are the TX completion/wakeup code (the archived E2 work isolated the 20.05 TX submit/reap patch) and busy polling (`busy_budget`, needs kernel 5.11+ and NAPI defer settings), and neither is about buffer ownership. A cross-port ONVM layout would gain zero-copy TX from shared UMEM, but that is not the layout compared. **Assessment: a 24.11 PMD would not change the structure of the stock-ONVM comparison.** Its absolute rate could move because of TX and busy-poll code changes, which is exactly what the `dpdk2411_af_xdp_testpmd` single-kind point would bound once it can be built. Status: partially supported (documentation and source only, no measurement).

Porting ONVM: ONVM 61ce33a is built with the DPDK 20.05 make system and its APIs (`rte_eth_dev_*` and mbuf/ring/atomic APIs renamed or removed by 24.11, meson-only builds, `master`→`main` lcore options). That is not a small port, so it was not attempted.
