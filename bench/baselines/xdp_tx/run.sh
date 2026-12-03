#!/usr/bin/env bash
set -euo pipefail

baseline_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
XDP_BASELINE_DIR="$baseline_dir" \
XDP_VARIANT=xdp_tx \
XDP_BENCHMARK=b1-xdp-tx \
XDP_OBJECT_NAME=xdp_tx_kern.o \
exec "$baseline_dir/../xdp_redirect/run.sh" "$@"
