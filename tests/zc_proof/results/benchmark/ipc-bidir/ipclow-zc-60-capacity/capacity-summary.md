# Combined Manager Capacity Test

- Run: `ipclow-zc-60`
- Simultaneous generators: `enp193s0f0np0 -> enp129s0f0np0` and `enp193s0f1np1 -> enp129s0f1np1`
- Generator threads: 1 per link; zero delay; burst 32
- Cross-chain mode: `bidir` (A2O native 0 -> service 2; O2A service 1 -> native 1)
- Duration: 20s per frame size; manager: release, busy-wait, zero-copy

| Wire frame | P0 offered Mpps | P0 manager RX Mpps | P0 manager TX Mpps | P0 TX Gb/s* | P0 pipeline drops | P0 NIC out-of-buffer | P1 offered Mpps | P1 manager RX Mpps | P1 manager TX Mpps | P1 TX Gb/s* | P1 TX drops | P1 NIC out-of-buffer |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 64 | 1.847 | 1.505 | 1.337 | 0.642 | 8979368 | 6715230 | 1.721 | 1.503 | 1.048 | 0.503 | 0 | 4240696 |

\* Manager bit rate uses AF_XDP descriptor bytes and excludes Ethernet FCS/preamble/IFG.

- Port 0 maximum observed: 1.337 Mpps (64-byte wire frames), 0.642 Gb/s (64-byte wire frames).
- Port 1 maximum observed: 1.048 Mpps (64-byte wire frames), 0.503 Gb/s (64-byte wire frames).

A zero-drop row is a lower bound if the generator did not exceed manager capacity. A row with sustained offered traffic above manager TX and corresponding RX/TX/NF/kernel drops identifies saturation. Inspect the CSV and per-frame raw files before calling a value the absolute manager ceiling.
