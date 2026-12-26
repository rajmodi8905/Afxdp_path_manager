# Outstanding review-3 measurements

These runs close the hardware gaps listed in PR #4. All times are IST.

## Where things are on amma

| Item | Location |
|---|---|
| Clean clone of this branch | `~/xpm-r3/harness` |
| Stage status and logs | `~/xpm-r3/status.tsv`, `~/xpm-r3/<stage>.log` |
| Host settings before the runs | `~/xpm-r3/host-before.txt` |
| Adapter and ONVM results | `<25 Dec tree>/source/bench/results/revision-review3/` |
| All other results | `~/xpm-r3/harness/bench/results/review3/` |

The 25 December tree is `~/Afxdp_path_manager/bench/.build/pr3-priority-20261225`.
Its source and binaries are used unchanged. Low-load qualification output sits
beside the results, in folders ending in `-qualify`.

## Stages, in order

1. `adapter-session-2`: XPM against both adapters, 64 to 1518 B, same rules as 25 December.
2. `egress-inline`: tests the cause of the 192-256 B rate drop (below).
3. `modern-budget32`, `modern-budget0`: DPDK 24.11 AF_XDP PMD with and without busy polling.
4. `mlx5-1024`, `xdpsock-128`: reference entries that are dashes in the paper.
5. `onvm-pmd-1nf`: XPM against OpenNetVM on the repaired AF_XDP PMD, one NF, kernel -149.
6. `flash-native`: one-NF FLASH against one-NF XPM, kernel -149.
7. `adapter-session-3`: as stage 1.
8. `onvm-pmd-4nf`: as stage 5 with four NFs.

The queue runs as the systemd unit `xpm-r3-queue` and needs no login session.
A failed stage is recorded and the next one starts, unless the host is not
clean. No point starts after 11:00 on 28 December. Root access ends at 13:47.

## The rate drop at 192-256 B

mlx5 copies a transmit frame into the send descriptor when 128 or more
transmissions are outstanding and the frame holds at most 252 bytes (256 with
FCS). The registered outcomes are in
`reproduce/inputs/egress-inline-predictions.json`, committed before the runs.
The test switches the driver flag `xdp_tx_mpwqe` on the two DUT benchmark ports
between trials and restores it on exit.

## The USB suspend loop

The empty USB hub `usb3` on amma can loop in runtime suspend and take a whole
CPU. From about 11:06 on 26 December it held CPU 12, which hosts a generator
worker. `audit_generator_cpus.py` finds the affected trials:

- `xdpsock` at 128 B in `session-1-final` (28 of 29) and `session-1-targeted` (6 of 6);
- `testpmd_macswap` at 1024 B in `session-1-targeted` and `session-1-completion` (12 of 12);
- every `modern_afxdp_macswap` trial (82 of 82).

The adapter, one-NF, copy/transfer, and model campaigns were not affected. The
queue sets the hub's `power/control` to `on` and returns it to `auto` at the end.

## When the queue ends

1. Run `audit_generator_cpus.py` on every result folder. Discard affected trials.
2. Check the settings against `host-before.txt`.
3. Export the results into `reproduce/inputs/` and regenerate the tables.
4. Update the adapter-session table, the reference table, the ONVM and FLASH
   comparisons, and the discussion of the 128-256 B drop. Report the outcome of
   every registered prediction, including any that fail.
