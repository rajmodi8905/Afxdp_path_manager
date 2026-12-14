#!/bin/bash
# Exit (waking the session) when a follow-up step finishes, the unit stops, or amma is unreachable for 3 h.
F=/home/raj.modi/Afxdp_path_manager/bench/results/paper-followups-20261214
last=""; fails=0
while true; do
  out=$(timeout 60 ssh -o BatchMode=yes -o ConnectTimeout=20 amma.iitgn.ac.in "systemctl is-active pr1-followups; nice -n 19 wc -l < $F/sequence.tsv" 2>/dev/null)
  if [ -z "$out" ]; then fails=$((fails+1)); [ $fails -ge 18 ] && { echo "UNREACHABLE 3h"; exit 2; }; sleep 600; continue; fi
  fails=0
  if [ -n "$last" ] && [ "$out" != "$last" ]; then echo "$(TZ=Asia/Kolkata date +%T) CHANGE:"; echo "$out"; exit 0; fi
  case "$out" in inactive*|failed*) echo "$(TZ=Asia/Kolkata date +%T) STOPPED:"; echo "$out"; exit 1;; esac
  last="$out"; sleep 600
done
