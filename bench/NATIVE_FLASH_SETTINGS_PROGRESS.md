# Native manager: measured FLASH settings verification

Updated UTC: 2026-12-02T05:40:45.985749+00:00. Status: **stopped**.

- Valid final runs: **3/12**; complete sizes: **1/4**.
- Existing AF_XDP ring/frame/batch values already match the measured FLASH baseline.
- No manager configuration or datapath change; this is a repeatability check, not a tuning improvement claim.
- Native: two NFs and one queue. Prior FLASH: one NF and seven queues.
- Same requested offered rates as the previous native cases; three 30-second runs per size.
- Original paper result release is preserved. Kernel unchanged.

Current: `None`.

Results: `/home/raj.modi/Afxdp_path_manager/bench/results/native-flash-settings-20261202`.

Last error: `None`.
