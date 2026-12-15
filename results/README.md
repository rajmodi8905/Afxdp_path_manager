# Evaluation records

The [paper tables and provenance](../paper/generated/) are the canonical compact results. [Selected per-run measurements](selected-runs.csv) retain the observations behind the major comparisons, with the original evidence path and SHA-256 for each point. The full per-run evidence and acquisition manifests are pinned to [`6dbdf3b5` on the evaluation branch](https://github.com/rajmodi8905/Afxdp_path_manager/tree/6dbdf3b587231445c0c00a5a56b5169ff7ce819d/results/paper-evaluation). Use the [reproduction instructions](../paper/README.md#regenerate-the-evaluation) to rebuild the paper tables.

| Evidence | Results |
|---|---|
| Four-NF mixed chain vs. KNI and two native NFs vs. single-NF FLASH | [Loss-bounded goodput](../paper/generated/loss_load_pdr.csv), [CPU, cache and latency by load](../paper/generated/loss_load_latency.csv) |
| Mixed-chain transfer and copy controls | [Same-build transfer](../paper/generated/zero_crossing_pdr.csv), [copy](../paper/generated/copy_crossing_pdr.csv), [shared offered load](../paper/generated/copy_common.csv) |
| ONVM AF_XDP PMD control | [XPM](../paper/generated/xpm_matched_pdr.csv), [fixed PMD](../paper/generated/pmd_fixed_pdr.csv), [shipped PMD](../paper/generated/pmd_stock_pdr.csv) |
| Native, ONVM and mixed chain length | [NIC-local sweep](../paper/generated/matched_pdr.csv), [second-NUMA-node sweep](../paper/generated/chains_pdr.csv) |
| Whole-build ONVM cache and cycle comparison | [Paired A/B at 1 and 8 Mpps](../paper/generated/copy-attribution.csv) |
| Model and real-NF checks | [Spin perturbation](../paper/generated/model-test.csv), [payload-scan and AES correctness](../paper/generated/e5.csv) |
| Recovery | [20 failure trials](../paper/generated/nf-failure.csv), [10 performance rechecks](../paper/generated/recovery-regression.csv) |

The main campaign used `033c600`. The matched follow-up comparisons used `91f0da2`. The recovery runs used `43ab24b`. The comparisons retain their measured build IDs and operating points. The archived scalar results can reproduce the tables; packet-level traces and most detailed hardware logs remain on the testbed.
