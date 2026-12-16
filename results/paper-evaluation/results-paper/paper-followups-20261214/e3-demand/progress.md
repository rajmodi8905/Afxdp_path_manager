# PR review experiment 1: NDR/PDR and latency vs load

Status: complete. Completed full-matrix cases: 3/32.
Current selection: ['combined_manager_native_only', 'combined_manager_onvm_only', 'zero_copy_ipc_o2a'] / sizes [64].
Current: None
Error: None

| Variant | Bytes | Confirmed NDR pps | Confirmed PDR pps |
|---|---:|---:|---:|
| combined_manager_native_only | 64 | 2318796 | 3876923 |
| combined_manager_onvm_only | 64 | 3172806 | 3926714 |
| zero_copy_ipc_o2a | 64 | 2281688 | 3686893 |
