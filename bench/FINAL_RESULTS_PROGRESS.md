# Final paper benchmark progress

Updated UTC: 2026-12-01T17:50:44.278640+00:00. Status: **complete**.

- Completed variants: **7/7**.
- Completed final matrix: **84/84 repetitions**.
- Audited 30-second runs: **86** (includes partial or replaced groups).
- Sizes: **64, 128, 512, 1024 bytes** including Ethernet FCS; three 30-second repetitions each.
- Maximum supported configuration per module, without datapath changes. KNI included; direct IPC excluded.
- Native manager: **2 NFs**; FLASH: **1 NF (stock kernel)**; compatibility/original OpenNetVM: **2 NFs**.
- Valid DUT loss is retained. Source/collector failures never establish DUT capacity.
- Packet reordering is reported separately from loss; malformed/duplicate frames remain invalid.
- Ethernet PAUSE disabled during acquisition; original port settings restored after every point.
- Qualification and calibration do not count as final repetitions. Rejected attempts remain in raw results.

| Variant | Completed sizes | Audited long runs (including replaced groups) |
|---|---:|---:|
| xdp_tx | 4/4 | 14 |
| dpdk_l2fwd | 4/4 | 12 |
| combined_manager_native_only | 4/4 | 12 |
| flash_vanilla | 4/4 | 12 |
| combined_manager_onvm_only | 4/4 | 12 |
| upstream_open_netvm | 4/4 | 12 |
| kni_physical_recirculation | 4/4 | 12 |

Current: `None`.

Results: `/home/raj.modi/Afxdp_path_manager/bench/results/capacity-nopause-20261201`.

Last error: `None`.

The prior single-queue campaign at `bench/results/paper-final-20261201/` is superseded and excluded from this matrix. No packages have been installed by the benchmark agent.

Earlier `capacity-max-20261201` and `capacity-max-20261201-v2` attempts are preserved separately. They do not count toward the no-PAUSE matrix because steering or link backpressure affected their offered loads.

The user selected two native NFs. Earlier one-NF native points are preserved but excluded; unchanged configurations retain their completed results. See `protocol-amendment-nf-count.json`.

## Verified result release

- Authoritative table: `/home/raj.modi/Afxdp_path_manager/bench/results/capacity-nopause-20261201/analysis/final-results.csv`.
- Detailed metrics: `/home/raj.modi/Afxdp_path_manager/bench/results/capacity-nopause-20261201/analysis/audited-three-run-summary.csv`.
- Methodology and interpretation: `/home/raj.modi/Afxdp_path_manager/bench/results/capacity-nopause-20261201/analysis/RESULTS_README.txt`.
- Host/input/selected-run audit: `/home/raj.modi/Afxdp_path_manager/bench/results/capacity-nopause-20261201/analysis/final-verification.json` (PASS).
- Figures: **18/18**, exported as SVG, PDF and PNG in `analysis/`.
- Source-limit flags in the authoritative table include calibration and rejected long runs; the original acquisition summaries remain preserved.
