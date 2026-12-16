# PR review experiment 1: NDR/PDR and latency vs load

Status: complete. Completed full-matrix cases: 2/32.
Current selection: ['zero_copy_ipc_o2a'] / sizes [64, 1024].
Current: None
Error: None

| Variant | Bytes | Confirmed NDR pps | Confirmed PDR pps |
|---|---:|---:|---:|
| zero_copy_ipc_o2a | 64 | 2428892 | 3650746 |
| zero_copy_ipc_o2a | 1024 | 2161668 | 3567971 |
