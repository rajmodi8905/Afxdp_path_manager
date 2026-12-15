# Paper evaluation protocol

The [paper](../paper/README.md) documents the testbed, search, baselines, and limits. The [evaluation index](../results/README.md) links the pinned acquisition and lists the records retained on the release branch.

| Campaign | Scope | Acquisition driver |
|---|---|---|
| Loss/load | Eight paths at 64, 128, 512 and 1024 B, including the mixed XPM chain, KNI detour and single-NF FLASH | `bench/review/ndrpdr.py` |
| Chain length | Native and ONVM chains of one through four NFs and mixed chains of two through four NFs | `bench/review/chains.py` |
| Matched ONVM | Native and ONVM chains and the stock ONVM baselines, with the NIC-local CPU budget | `bench/review/matched_baselines.py` |
| Follow-up controls | Copy and transfer, PMD TX repair, model perturbation, NF correctness and recovery | The acquisition inputs and launch scripts are in the pinned evidence branch |

PDR is measured at at most 0.1% loss. Five-second surveys bracket the rate, and five fresh 30-second runs confirm it. A generator shortfall censors a candidate. The plots show medians and the range of the five confirmations. Latency is round trip for delivered packets. For a cross-system latency or CPU comparison, consult the actual offered rates because equal PDR fractions can correspond to different loads.

The original campaign used the same stock Linux 6.8 kernel for all paths. The harness pre-learns the flow MAC addresses on the BlueField-2 switches, pins the DUT queue interrupts, disables PAUSE, and restores host settings after each point. Keep the generator, NIC settings, binaries, CPU layout, frame sizes, and build-specific controls from the acquisition manifests when reproducing a comparison. Management ports and unrelated workloads must be off the test path.

`bench/review/paper_final.py --help` lists the three-stage entry point and its required input paths. Use an isolated test host, configure the cabled roles in `bench/config/amma.env`, and build the generator and baselines through `bench/baselines/`. The archived environment snapshots describe the original testbed. Use separate host-specific configuration for any rerun.
