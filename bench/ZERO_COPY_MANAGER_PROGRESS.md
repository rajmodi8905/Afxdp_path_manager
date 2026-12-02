# New zero-copy manager benchmark progress

Updated UTC: 2026-12-02T15:33:33.861231+00:00. Status: **complete**.

Final measurements in complete three-run groups: **48/48**.

Independent audit: **PASS** for all 48 selected runs and 12 matched IPC/KNI pairs.
Raw flow identities/latency samples, frozen inputs, zero-copy ownership gates and
final host restoration were verified. Three runs have explicitly retained
reordering observations; no final run was invalid or source-censored.

- `combined_manager_native_only`: **12/12**, 4/4 sizes complete.
- `combined_manager_onvm_only`: **12/12**, 4/4 sizes complete.
- `zero_copy_ipc_o2a`: **12/12**, 4/4 sizes complete.
- `kni_physical_recirculation`: **12/12**, 4/4 sizes complete.

Current: `None`.
Error: `None`.

Four sizes: 64/128/512/1024 bytes including FCS. Three 30-second runs per case after five-second warmups. Qualification/calibration and rejected attempts do not count as final runs. All manager paths use the frozen be49d2e implementation.

Results: `/home/raj.modi/Afxdp_path_manager/bench/results/zero-copy-manager-20261202`.

Final report: [committed results and methodology](published/zero-copy-2026-12-02/README.md).
