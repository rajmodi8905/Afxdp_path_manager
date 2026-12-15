# Evaluation harness

`paper_final.py` coordinates the loss/load sweep (`ndrpdr.py`), chain-length sweep (`chains.py`), and matched baseline runs (`matched_baselines.py`). The controllers retain acquisition manifests, search history, selected point identities and cleanup outcomes. Use their `--help` output for parameters and [the evaluation protocol](../../docs/paper-final-campaign.md) for the testbed and acceptance rules.

`copy_profiles.py` runs paired copy/zero-copy groups and `report_copy_profiles.py` checks their profiles. `nfkill_timeline.py` reads timestamped failure traces. The [paper exporters](../../paper/README.md#regenerate-the-evaluation) consume completed campaign records offline.
