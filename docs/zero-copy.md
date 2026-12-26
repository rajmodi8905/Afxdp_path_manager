# Buffer ownership and recovery

In combined mode, the manager reserves a shared 256 MiB DPDK memzone and divides it into two home slices. The default layout has 32,768 aligned 4 KiB frames per slice. Each frame has one permanent DPDK mbuf with a pinned external buffer. ONVM secondary processes map the same memzone through EAL, while native functions use holders containing the packet address and length.

A successful enqueue transfers ownership to the receiving stage. On an ONVM-to-native crossing, the manager exposes the original frame through a native holder. On a native-to-ONVM crossing, it selects the frame's permanent mbuf. Each packet crosses at most once. The TX worker submits the original data address and retains ownership until completion, even when egress uses the other port. Completion returns the frame to its home slice. Refill consumes receive-descriptor debt and bounds the number of posted buffers.

The ONVM boundary accepts single-segment packets with one reference and a valid pinned buffer. Functions must preserve the buffer representation and release packets through the supported library paths. Source compatibility covers tested functions rebuilt against the XPM library. The standard Ethernet MTU was validated in both crossing directions.

## Supervised NF exits

The library stages drops for publication on the NF's TX ring while retaining the owner tag. The manager reclaims published drops and can account for privately held frames after an NF stops. It quiesces surviving users before draining retired rings. If quiescence cannot be verified, the manager retains those rings until shutdown.

Local tests check ownership, ring publication and fail-stop handling. Shutdown audits distinguish free frames, buffers posted to the kernel and TX frames in flight. The recovery model assumes trusted ONVM functions and a surviving manager. The shared region provides no isolation from arbitrary writes. See the [tested fault scope and measurements](evaluation.md).
