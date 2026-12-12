# FLASH two-NF copy-mode feasibility on the stock kernel

On 2026-12-03 we fetched the user-specified upstream repository. Its HEAD was
`5bb8c147ea2be0977bc830c597f095b04291c4b0`, matching the existing baseline pin.
The current host runs `6.8.0-138-generic` with no `/sys/kernel/flash` interface.
A privileged, non-writing `open(O_WRONLY)` probe of
`/sys/kernel/flash/0/next` returned `ENOENT` (2). The captured probe is in
`results/hardware-review/flash-kernel-probe.json`.

The upstream [monitor implementation](https://github.com/networkedsystemsIITB/flash/blob/5bb8c147ea2be0977bc830c597f095b04291c4b0/lib/flash/monitor/flash_monitor.c#L105)
programs **every** chain route by opening `/sys/kernel/flash/<nf-id>/next` and
exits if that open fails. There is no userspace-copy fallback in this routing
function. The [kernel guide's runtime semantics](https://github.com/networkedsystemsIITB/flash/blob/5bb8c147ea2be0977bc830c597f095b04291c4b0/doc/flash_kernel/flash_kernel.md#runtime-redirection-semantics)
explain that different UMEMs cause copying **within this kernel redirection**;
sharing UMEM selects zero copy. Selecting AF_XDP `XDP_COPY` only changes NIC↔XSK
transfer mode, not socket↔socket routing. The
[README's two-NF example](https://github.com/networkedsystemsIITB/flash/blob/5bb8c147ea2be0977bc830c597f095b04291c4b0/README.md#chaining-af_xdp-applications-with-flash)
loads these kernel routes explicitly.

Therefore the proposed two-NF FLASH copy chain cannot run on this unmodified
kernel using the upstream routing path. No throughput/latency number is
reported for an unconnected chain, and the one-NF baseline remains labeled
as such. A successful result needs a FLASH-enabled kernel and independent
UMEMs, followed by path/hop identity qualification and the same generator,
chain and core budget as the manager. Installing/booting that kernel is a
separate disruptive host change, not a prerequisite we can bypass by choosing
copy mode.

Upstream also has an experimental `examples/unit-tests/userspace-chain.c`.
That is a distinct userspace-ring example, not this kernel-copy route; the
archived harness disables it because its pinned runtime crashed before
returning packets. Implementing a new userspace copy relay would create a new
baseline and needs its own validation, rather than silently changing what
“FLASH” measures.

The feasibility conclusion is based on the exact upstream call path and the
host interface probe. We did not launch two NFs and pretend that parallel
sockets constitute a verified serial chain.
