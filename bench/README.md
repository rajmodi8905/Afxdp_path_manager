# Reproducible Combined-Architecture Evaluation

This directory contains the paper evaluation harness for the combined
OpenNetVM/DPDK and native AF_XDP manager. It measures observed behavior and
does not assume that any architecture wins.

## Frozen experiment contract

- Ethernet frame sizes (including FCS): 64, 128, 256, 512, 1024, and 1518 B.
- Warmup: 5 seconds; measured interval: 30 seconds; repetitions: 5.
- The primary NF is deterministic L2 forwarding/MAC rewriting.
- The B4 combined and KNI/NIC paths execute two ONVM/DPDK NFs followed by two
  native AF_XDP NFs.
- Sustainable throughput is the highest offered load with no correctness
  failure and at most 0.01% loss. Zero-loss throughput is retained separately.
- Wire rate includes FCS, 8 B preamble/SFD, and 12 B inter-frame gap.
- Latency is end-to-end closed-loop latency measured at the generator; it is
  not presented as synchronized one-way latency.
- Validation and release builds are distinct and must never be combined in a
  final plot.
- A point is reportable only when sequence, path, hop, process-health, queue,
  link, NUMA, generator, and manager correctness gates all pass.

The canonical settings are in `config/experiments.yaml`; host-specific values
are in `config/amma.env`. Every entry in `amma.env` is verified at runtime.

## Comparisons

| ID | Variants | Purpose |
|---|---|---|
| B1 | XDP redirect, plain DPDK l2fwd | Raw forwarding baselines |
| B2 | native-manager-only, FLASH-vanilla | Stock-kernel AF_XDP paths |
| B3 | manager ONVM compatibility, pristine OpenNetVM | Compatibility overhead |
| B4 | direct combined handoff, KNI + kernel + physical recirculation | Runtime-domain transition |

FLASH-vanilla does not claim FLASH patched-kernel zero-copy chaining. The KNI
physical-recirculation result includes KNI, kernel networking, and an extra NIC
traversal; it is not reported as KNI-only cost.

## Metadata-only preflight

Run as an ordinary user when only inventory is required:

```bash
bench/common/preflight.sh /tmp/amma-metadata.json
```

The command never starts traffic and does not modify host state. Missing
optional utilities are represented in JSON instead of making metadata
collection fail. Later stages add strict topology gates and transactional
restoration around all host changes.

Generated runs live under `bench/results/<timestamp>/` and are ignored by Git.
Raw inputs remain alongside normalized rows so every figure can be reproduced.

## Fairness

Comparisons use the same hardware, cables, packet sizes, loads, logical NF
operations/order, durations, repetitions, CPU policy, SMT state, NUMA policy,
queue count, loss threshold, and statistic definitions wherever possible.
Every unavoidable difference is captured in `metadata.json`.
