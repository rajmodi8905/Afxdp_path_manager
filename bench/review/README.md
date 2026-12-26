# Benchmark controllers

`ndrpdr.py` collects loss and latency across offered loads. `chains.py` sweeps chain length, and `matched_baselines.py` compares paths with equivalent forwarding work. Each supports `--help`. The controllers retain search records, point identities and restoration checks under the selected output directory. See the [evaluation protocol](../../docs/evaluation.md) for the testbed and loss criterion.
