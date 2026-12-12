# Validated loss/load campaign: 32 of 32 cases

This snapshot contains **800 selected 30-second point records**, **160 five-run
summaries**, and the independently validated latency CDF exports for all 32
variant/size cases. It is separate from the historical 96-run dataset.

NDR means observed zero loss; PDR allows at most 0.1% loss in every selected
repetition. Fresh latency groups target 10/50/90% of confirmed actual NDR.
Loss remains explicit; latency describes delivered packets and is generator
round-trip latency, not one-way or RFC 2544 certified latency. Approximate 95%
intervals bootstrap five run-level values; they do not estimate uncertainty in
true NDR/PDR capacity.

**Source limitations:** DPDK l2fwd at 512 and 1024 bytes reached a generator
ceiling during search. Their selected passing observations remain valid,
but do not establish the DUT's maximum NDR/PDR. The search boundaries and
source-limited flags are preserved. All 32 cases demonstrated passing NDR/PDR.

`manifest.json` records every snapshot file hash and the exact implementation,
controller and reporter revisions. Independently validate selected point
hashes, counts, loss thresholds, load fractions and repetition identities,
then recompute scalar summaries and intervals with:

```sh
make analysis-review
```

Only Python's standard library is needed for scalar reanalysis. The command
re-exports `analysis/summary.csv` and the scalar `analysis/report-status.json`.
The original full CDF validation record remains `analysis/cdf-report-status.json`;
it records the original server export paths. The 32 SVG/PDF plots and 32
machine-readable CDF CSVs are linked below. The reporter checked per-run raw
sample percentiles before exporting them during a stopped acquisition boundary.

Full raw latency samples, sequence bitmaps, unsuccessful candidates,
source-censored records, failed attempts and restoration evidence remain on
the server. Recomputing CDFs requires that complete raw acquisition tree and
the analysis dependencies; do not request `--cdfs` from this scalar snapshot.
A full raw-data DOI archive remains unpublished. Completing this experiment
does not complete the other 15 review experiments.

The earlier immutable 29-case checkpoint remains available at commit `5006ef7`.

The [complete search history](search-history.json) now retains all 2,193 attempt
identities, acquisition classifications, per-run losses and rejected confirmation
groups, including the 800 selected points. Acquisition-valid is distinct from
passing an NDR/PDR threshold. Unselected raw files remain on the server.

The [O2A/KNI investigation](../../docs/o2a-kni-investigation.md) confirms that
the recorded end-to-end KNI PDR exceeds O2A's. Lifetime stage/physical counters
and collector receipt do not reconcile sufficiently to locate the loss. A
manager defect, collector loss, steering/header damage or late delivery has
not been established as its cause. The observations retain their original
protocol; they do not establish the O2A conversion's intrinsic capacity.

| Variant | Bytes | CDF plot | CDF data |
|---|---:|---|---|
| combined_manager_native_only | 1024 | [SVG](analysis/combined_manager_native_only-1024.svg), [PDF](analysis/combined_manager_native_only-1024.pdf) | [CSV](analysis/combined_manager_native_only-1024.csv) |
| combined_manager_native_only | 128 | [SVG](analysis/combined_manager_native_only-128.svg), [PDF](analysis/combined_manager_native_only-128.pdf) | [CSV](analysis/combined_manager_native_only-128.csv) |
| combined_manager_native_only | 512 | [SVG](analysis/combined_manager_native_only-512.svg), [PDF](analysis/combined_manager_native_only-512.pdf) | [CSV](analysis/combined_manager_native_only-512.csv) |
| combined_manager_native_only | 64 | [SVG](analysis/combined_manager_native_only-64.svg), [PDF](analysis/combined_manager_native_only-64.pdf) | [CSV](analysis/combined_manager_native_only-64.csv) |
| combined_manager_onvm_only | 1024 | [SVG](analysis/combined_manager_onvm_only-1024.svg), [PDF](analysis/combined_manager_onvm_only-1024.pdf) | [CSV](analysis/combined_manager_onvm_only-1024.csv) |
| combined_manager_onvm_only | 128 | [SVG](analysis/combined_manager_onvm_only-128.svg), [PDF](analysis/combined_manager_onvm_only-128.pdf) | [CSV](analysis/combined_manager_onvm_only-128.csv) |
| combined_manager_onvm_only | 512 | [SVG](analysis/combined_manager_onvm_only-512.svg), [PDF](analysis/combined_manager_onvm_only-512.pdf) | [CSV](analysis/combined_manager_onvm_only-512.csv) |
| combined_manager_onvm_only | 64 | [SVG](analysis/combined_manager_onvm_only-64.svg), [PDF](analysis/combined_manager_onvm_only-64.pdf) | [CSV](analysis/combined_manager_onvm_only-64.csv) |
| dpdk_l2fwd | 1024 | [SVG](analysis/dpdk_l2fwd-1024.svg), [PDF](analysis/dpdk_l2fwd-1024.pdf) | [CSV](analysis/dpdk_l2fwd-1024.csv) |
| dpdk_l2fwd | 128 | [SVG](analysis/dpdk_l2fwd-128.svg), [PDF](analysis/dpdk_l2fwd-128.pdf) | [CSV](analysis/dpdk_l2fwd-128.csv) |
| dpdk_l2fwd | 512 | [SVG](analysis/dpdk_l2fwd-512.svg), [PDF](analysis/dpdk_l2fwd-512.pdf) | [CSV](analysis/dpdk_l2fwd-512.csv) |
| dpdk_l2fwd | 64 | [SVG](analysis/dpdk_l2fwd-64.svg), [PDF](analysis/dpdk_l2fwd-64.pdf) | [CSV](analysis/dpdk_l2fwd-64.csv) |
| flash_vanilla | 1024 | [SVG](analysis/flash_vanilla-1024.svg), [PDF](analysis/flash_vanilla-1024.pdf) | [CSV](analysis/flash_vanilla-1024.csv) |
| flash_vanilla | 128 | [SVG](analysis/flash_vanilla-128.svg), [PDF](analysis/flash_vanilla-128.pdf) | [CSV](analysis/flash_vanilla-128.csv) |
| flash_vanilla | 512 | [SVG](analysis/flash_vanilla-512.svg), [PDF](analysis/flash_vanilla-512.pdf) | [CSV](analysis/flash_vanilla-512.csv) |
| flash_vanilla | 64 | [SVG](analysis/flash_vanilla-64.svg), [PDF](analysis/flash_vanilla-64.pdf) | [CSV](analysis/flash_vanilla-64.csv) |
| kni_physical_recirculation | 1024 | [SVG](analysis/kni_physical_recirculation-1024.svg), [PDF](analysis/kni_physical_recirculation-1024.pdf) | [CSV](analysis/kni_physical_recirculation-1024.csv) |
| kni_physical_recirculation | 128 | [SVG](analysis/kni_physical_recirculation-128.svg), [PDF](analysis/kni_physical_recirculation-128.pdf) | [CSV](analysis/kni_physical_recirculation-128.csv) |
| kni_physical_recirculation | 512 | [SVG](analysis/kni_physical_recirculation-512.svg), [PDF](analysis/kni_physical_recirculation-512.pdf) | [CSV](analysis/kni_physical_recirculation-512.csv) |
| kni_physical_recirculation | 64 | [SVG](analysis/kni_physical_recirculation-64.svg), [PDF](analysis/kni_physical_recirculation-64.pdf) | [CSV](analysis/kni_physical_recirculation-64.csv) |
| upstream_open_netvm | 1024 | [SVG](analysis/upstream_open_netvm-1024.svg), [PDF](analysis/upstream_open_netvm-1024.pdf) | [CSV](analysis/upstream_open_netvm-1024.csv) |
| upstream_open_netvm | 128 | [SVG](analysis/upstream_open_netvm-128.svg), [PDF](analysis/upstream_open_netvm-128.pdf) | [CSV](analysis/upstream_open_netvm-128.csv) |
| upstream_open_netvm | 512 | [SVG](analysis/upstream_open_netvm-512.svg), [PDF](analysis/upstream_open_netvm-512.pdf) | [CSV](analysis/upstream_open_netvm-512.csv) |
| upstream_open_netvm | 64 | [SVG](analysis/upstream_open_netvm-64.svg), [PDF](analysis/upstream_open_netvm-64.pdf) | [CSV](analysis/upstream_open_netvm-64.csv) |
| xdp_tx | 1024 | [SVG](analysis/xdp_tx-1024.svg), [PDF](analysis/xdp_tx-1024.pdf) | [CSV](analysis/xdp_tx-1024.csv) |
| xdp_tx | 128 | [SVG](analysis/xdp_tx-128.svg), [PDF](analysis/xdp_tx-128.pdf) | [CSV](analysis/xdp_tx-128.csv) |
| xdp_tx | 512 | [SVG](analysis/xdp_tx-512.svg), [PDF](analysis/xdp_tx-512.pdf) | [CSV](analysis/xdp_tx-512.csv) |
| xdp_tx | 64 | [SVG](analysis/xdp_tx-64.svg), [PDF](analysis/xdp_tx-64.pdf) | [CSV](analysis/xdp_tx-64.csv) |
| zero_copy_ipc_o2a | 1024 | [SVG](analysis/zero_copy_ipc_o2a-1024.svg), [PDF](analysis/zero_copy_ipc_o2a-1024.pdf) | [CSV](analysis/zero_copy_ipc_o2a-1024.csv) |
| zero_copy_ipc_o2a | 128 | [SVG](analysis/zero_copy_ipc_o2a-128.svg), [PDF](analysis/zero_copy_ipc_o2a-128.pdf) | [CSV](analysis/zero_copy_ipc_o2a-128.csv) |
| zero_copy_ipc_o2a | 512 | [SVG](analysis/zero_copy_ipc_o2a-512.svg), [PDF](analysis/zero_copy_ipc_o2a-512.pdf) | [CSV](analysis/zero_copy_ipc_o2a-512.csv) |
| zero_copy_ipc_o2a | 64 | [SVG](analysis/zero_copy_ipc_o2a-64.svg), [PDF](analysis/zero_copy_ipc_o2a-64.pdf) | [CSV](analysis/zero_copy_ipc_o2a-64.csv) |
