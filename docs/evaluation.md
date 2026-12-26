# Evaluation

The measurements use directly cabled BlueField-2 ports on one host, with Linux 6.8 and one AF_XDP queue per port. Frame sizes include the FCS. Confirmed rates use five 30-second runs at no more than 0.1% unintended loss, following short surveys. Figures in the table are delivered rates.

| Workload | Measured result |
| --- | --- |
| Four-stage mixed forwarding, redirect-only XDP | 3.935 Mpps at 64 B, 3.078 Mpps at 128 B and 4.001 Mpps at 1518 B on 25 December. |
| 1518 B handoff, classifier XDP | 2.811 Mpps with ownership transfer and 1.836 Mpps with copying in the same-build comparison on 25 December. |
| Independent native and ONVM chains, 64 B | 5.451 Mpps aggregate median with split IRQs at 90% of each fresh standalone reference. Both chains met the loss target in all three concurrent repeats. |
| Scan, encrypt and monitor, 64 B | 664.00 kpps with copying and 660.53 kpps with transfer. The receiver checked ciphertext and accounted for intentional filtering separately. |
| Scan, encrypt and monitor, 1518 B | Both handoffs delivered 16.15 kpps with zero unintended loss in all five confirmations per mode. Under overload, scanner TX drops matched encryptor RX drops. |
| Supervised ONVM NF exits | All 20 hardware trials of the revised build on 24 December resumed traffic and balanced shutdown frame accounting. Median receiver gap was 92.6 ms. |

The forwarding and deployment comparisons measure their tested builds and layouts. The interleaved redirect-only comparison with the repaired DPDK 20.05 adapter shows an ordering that varies by size and session. The 64 B TCP coexistence case benefits from separate receive queues while both queues share one interrupt CPU and substantial interference remains. The supported evaluation scope is a single host, NIC family, and one XSK per port.

## Run a benchmark point

Use an isolated testbed and copy `bench/config/amma.env` to a local benchmark profile. Set the four cabled interfaces, PCI addresses, CPU placement and page budgets for the host. Build XPM and the appropriate generator or comparator first.

```sh
python3 bench/paper/run_point.py --help
python3 bench/review/ndrpdr.py --help
```

The point runner uses `BENCH_CONFIG` to read the host profile. It records counters, actual offered and delivered rates, audit outcomes and restoration evidence under `bench/results/`. Use `zero_copy_ipc_o2a` for a mixed forwarding point and `e5_throughput_o2a` for the scan, encrypt and monitor workload. Build the [upstream-compatible NFs](../examples/upstream/README.md) before running that workload.

See the [reproducibility guide](../reproduce/README.md) for the campaign entry points, recorded inputs, and table and figure regeneration.
