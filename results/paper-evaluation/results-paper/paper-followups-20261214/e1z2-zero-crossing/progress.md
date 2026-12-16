# PR review experiment 1: NDR/PDR and latency vs load

Status: complete. Completed full-matrix cases: 2/32.
Current selection: ['zero_copy_ipc_o2a'] / sizes [64, 1024].
Current: None
Error: None

| Variant | Bytes | Confirmed NDR pps | Confirmed PDR pps |
|---|---:|---:|---:|
| zero_copy_ipc_o2a | 64 | 2784395 | 3627928 |
| zero_copy_ipc_o2a | 1024 | 2578000 | 3604011 |
