#!/bin/sh
# E5 launcher: the unmodified upstream nf_router binary plus the words of
# AFXDP_ONVM_NF_ARGS_<service>; see ../onvm_nf_exec.sh and ../README.md.
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P) || exit 126
exec "$here/../onvm_nf_exec.sh" "$here/build/nf_router" "$@"
