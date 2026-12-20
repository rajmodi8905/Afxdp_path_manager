# XPM

XPM runs native AF_XDP and source-compatible OpenNetVM network functions on kernel-bound NICs. In a mixed chain, one shared UMEM backs native frame descriptors and permanent DPDK mbufs. The manager transfers ownership between the two representations, returns frames to their home pools, and supervises ONVM processes.

The manager supports independent chains, native-only and ONVM-only forwarding, and crossings in either direction. The evaluated configuration uses one queue per port. ONVM functions are rebuilt against XPM's library and must preserve the single-segment, single-reference buffer contract.

## Build and run

Follow the [installation and testbed setup](docs/reproducing.md) to build the pinned DPDK dependency. Use dedicated benchmark interfaces and edit the CPU, queue, and hugepage settings in your local configuration.

```sh
make build
make test
cp config/manager.env config/local.env
# Edit config/local.env for this host.
./scripts/run_manager.sh --config config/local.env --mode o2a --dry-run
sudo ./scripts/run_manager.sh --config config/local.env --mode o2a --duration 30
```

[Buffer ownership and recovery](docs/zero-copy.md) · [Evaluation and benchmark entry points](docs/evaluation.md) · [Reproducibility scripts](reproduce/README.md)
