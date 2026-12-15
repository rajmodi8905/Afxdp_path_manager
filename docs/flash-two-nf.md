# FLASH reference

The evaluation used FLASH userspace `5bb8c14` with the [benchmark patch](../bench/baselines/flash_vanilla/flash-benchmark.patch). One `l2fwd` NF forwards on one queue with zero-copy NIC I/O on the stock Linux 6.8 kernel. See the [evaluation results](../results/README.md) for its measured goodput, CPU costs, and comparison scope.

FLASH's supported multi-NF routing uses the companion kernel's `/sys/kernel/flash/<nf-id>/next` interface. Different UMEMs select a single inter-NF copy, while a shared UMEM permits zero-copy forwarding. The interface was absent on the test kernel. AF_XDP's socket bind mode controls NIC-to-socket I/O independently of this routing. The paper measures the one-NF reference only. [FLASH kernel guide](https://github.com/networkedsystemsIITB/flash/blob/5bb8c147ea2be0977bc830c597f095b04291c4b0/doc/flash_kernel/flash_kernel.md)
