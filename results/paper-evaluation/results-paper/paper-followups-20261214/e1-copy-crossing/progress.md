# PR review experiment 1: NDR/PDR and latency vs load

Status: complete. Completed full-matrix cases: 4/32.
Current selection: ['zero_copy_ipc_o2a'] / sizes [64, 128, 512, 1024].
Current: None
Error: None

| Variant | Bytes | Confirmed NDR pps | Confirmed PDR pps |
|---|---:|---:|---:|
| zero_copy_ipc_o2a | 64 | 384843 | 3759185 |
| zero_copy_ipc_o2a | 128 | 2109888 | 2546770 |
| zero_copy_ipc_o2a | 512 | 2059793 | 3233363 |
| zero_copy_ipc_o2a | 1024 | 2414687 | 2414687 |
