#!/usr/bin/env bash
set -euo pipefail
cat >&2 <<'EOF'
AF_XDP-US is unavailable at the pinned FLASH SHA: its upstream experimental
userspace-chain example crashed on the amma host before returning packets.
No result is emitted, and this must not be described as FLASH zero-copy chaining.
EOF
exit 78
