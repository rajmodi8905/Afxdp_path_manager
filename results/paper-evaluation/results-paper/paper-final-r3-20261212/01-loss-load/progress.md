# PR review experiment 1: NDR/PDR and latency vs load

Status: complete. Completed full-matrix cases: 32/32.
Current selection: ['combined_manager_native_only', 'combined_manager_onvm_only', 'zero_copy_ipc_o2a', 'xdp_tx', 'dpdk_l2fwd', 'flash_vanilla', 'upstream_open_netvm', 'kni_physical_recirculation'] / sizes [64, 128, 512, 1024].
Current: None
Error: None

| Variant | Bytes | Confirmed NDR pps | Confirmed PDR pps |
|---|---:|---:|---:|
| combined_manager_native_only | 1024 | 2977039 | 3949481 |
| combined_manager_native_only | 128 | 3345735 | 3388087 |
| combined_manager_native_only | 512 | 3172417 | 3943848 |
| combined_manager_native_only | 64 | 3379032 | 3953197 |
| combined_manager_onvm_only | 128 | 2787907 | 3398616 |
| combined_manager_onvm_only | 64 | 3054264 | 3858358 |
| combined_manager_onvm_only | 512 | 2664685 | 3895950 |
| combined_manager_onvm_only | 1024 | 3038324 | 3918801 |
| zero_copy_ipc_o2a | 64 | 2479495 | 3650746 |
| zero_copy_ipc_o2a | 128 | 2956986 | 3192429 |
| zero_copy_ipc_o2a | 512 | 2670315 | 3648824 |
| zero_copy_ipc_o2a | 1024 | 2793108 | 3585991 |
| xdp_tx | 64 | 19640112 | 25207153 |
| xdp_tx | 128 | 19639899 | 23087833 |
| xdp_tx | 512 | 11941576 | 15239854 |
| xdp_tx | 1024 | 5640226 | 9420216 |
| dpdk_l2fwd | 64 | 10942446 | 16803188 |
| dpdk_l2fwd | 128 | 18858835 | 20598890 |
| dpdk_l2fwd | 512 | 15346027 | 16422334 |
| dpdk_l2fwd | 1024 | 9599138 | 9599138 |
| flash_vanilla | 64 | 3029632 | 4047692 |
| flash_vanilla | 128 | 2935915 | 3484923 |
| flash_vanilla | 512 | 2835369 | 4019456 |
| flash_vanilla | 1024 | 3338228 | 4099483 |
| upstream_open_netvm | 64 | 1578544 | 6968354 |
| upstream_open_netvm | 128 | 1892825 | 6940696 |
| upstream_open_netvm | 512 | 1919006 | 6411641 |
| upstream_open_netvm | 1024 | 1674925 | 5713169 |
| kni_physical_recirculation | 64 | 329361 | 401852 |
| kni_physical_recirculation | 128 | 339248 | 406263 |
| kni_physical_recirculation | 512 | 300414 | 399818 |
| kni_physical_recirculation | 1024 | 287212 | 389397 |
