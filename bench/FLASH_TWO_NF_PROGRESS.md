# FLASH two-NF baseline status

Status: **stopped under the user's vanilla-kernel-only restriction**.
Final two-NF benchmark repetitions completed: **0/12**.
Planned sizes: 64, 128, 512 and 1024 bytes; three 30-second repetitions each.
No new hardware qualification or final measurement was run in this attempt.

The existing and running kernel remains `6.8.0-138-generic`. No kernel was
patched, built, installed, selected for boot or rebooted. No packages were
installed. The previously completed 84-run campaign and its one-NF FLASH results
remain unchanged.

## Upstream investigation

- Official repository: <https://github.com/networkedsystemsIITB/flash>.
- Current `main`: `5bb8c147ea2be0977bc830c597f095b04291c4b0`, the same revision
  already pinned for the previous baseline.
- `dev`: `1e2907f712fe08357fd1a6ec77506605ccab71c0`.
- `monitor-rs`: `8595bfadf9a2fafe6fca96d5818eccc6c1d3d2c4`.
- The documented independent two-NF chain uses `load route` and the companion
  FLASH kernel's `/sys/kernel/flash/<id>/next` interface. This interface is
  absent from the current vanilla kernel. The copy-based instructions also
  refer to the FLASH kernel sysfs mechanism.
- The repository additionally contains `examples/unit-tests/userspace-chain.c`
  and an experimental userspace AF_XDP datapath. This is not the documented
  independent two-NF deployment. The relevant example/datapath files have no
  changes between the inspected main/dev/monitor-rs revisions.
- The freshly fetched main example is byte-identical to the example used in
  the saved local experiments. Those experiments failed validation with
  **0 valid packets out of 100**, including
  `bench/results/stage08-afxdp-us-final-20260929/probe/validation.json`;
  its monitor log records an unknown-command failure. This is historical
  evidence, not a fresh test result or proof that every possible stock-kernel
  configuration must fail.

No supported working vanilla-kernel two-NF baseline was established. Per the
user's instruction, investigation stopped rather than modifying the kernel,
repairing the upstream experimental implementation or inventing a replacement
datapath. The earlier one-NF result must not be relabeled as two NFs.
