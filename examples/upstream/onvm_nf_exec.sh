#!/bin/sh
# Launch an unmodified upstream ONVM example NF under the XPM combined manager.
#
# The manager execs the executable that AFXDP_ONVM_NF_BINARIES names for a
# service id with a fixed argv:
#   <exe> <EAL args> -- -r <service> -- [-d <service+1>] -p 4294967295
# (no -d for the last ONVM stage). Upstream NFs need more NF arguments, e.g.
# payload_scan -s TERM, and -d on the last stage. This launcher appends the
# words of AFXDP_ONVM_NF_ARGS_<service> to that argv and execs BINARY, so the
# NF keeps the manager's PID, log descriptors and supervision. getopt takes a
# repeated option's last value, so the appended words override the defaults.
#
# usage: onvm_nf_exec.sh BINARY <manager argv...>
# The words are split on whitespace with globbing disabled; quotes inside
# AFXDP_ONVM_NF_ARGS_<service> are not interpreted.
set -eu
[ "$#" -ge 1 ] || { echo "onvm_nf_exec: missing NF binary" >&2; exit 126; }
binary=$1
shift
service=
state=eal
for arg do
    case $state in
        eal) if [ "$arg" = -- ]; then state=nflib; fi ;;
        nflib) if [ "$arg" = -r ]; then state=service; else break; fi ;;
        service) service=$arg; break ;;
    esac
done
case $service in
    ''|*[!0-9]*)
        echo "onvm_nf_exec: no numeric '-- -r <service>' in the manager argv" >&2
        exit 126 ;;
esac
eval "extra=\${AFXDP_ONVM_NF_ARGS_$service-}"
set -f
# shellcheck disable=SC2086 # splitting the configured words is intended
exec "$binary" "$@" $extra
