# Local build check

Builds a worktree of this repository in an Ubuntu 22.04 amd64 container the
way the README does (`make build` + `make test`), with the DPDK 20.05 SDK the
manager uses and, separately, the DPDK 20.05 `net_af_xdp` PMD the stock-ONVM
baseline uses. It needs no NIC, hugepages or root, so code can be compiled and
unit-tested before it reaches the testbed. Nothing is written to the worktree;
logs go to `logs/`.

```sh
tools/buildcheck/buildcheck.sh --build-image          # once, about 22 min
tools/buildcheck/buildcheck.sh <worktree>             # make build + make test
tools/buildcheck/buildcheck.sh <worktree> -- "EXTRA_CFLAGS=-fno-strict-aliasing -DAFXDP_PROFILE_DEMAND"
tools/buildcheck/buildcheck.sh <worktree> -- VALIDATION=1
tools/buildcheck/buildcheck.sh --baseline-dpdk <worktree> [-- EXTRA_CFLAGS=-DAF_XDP_TX_DIAG]
```

`EXTRA_CFLAGS` replaces the Makefile's own `-fno-strict-aliasing`, so repeat
it. Every fetched source is pinned by commit hash in the `Dockerfile`.

Differences from the testbed: the CPU is emulated (westmere+AVX2 instead of
znver2), kernel headers are 5.15 instead of 6.8, and no NIC, XDP or mlx5
runtime is exercised. `selftest/` holds the patches used to check that a
broken or stale baseline patch makes the check fail.
