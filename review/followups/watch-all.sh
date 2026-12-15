#!/bin/bash
# Exit (waking the session) when sequence.tsv gains a row, when no follow-up phase unit is
# running any more, or when amma is unreachable for 14 h (VPN may be off overnight). Polls every 10 min, niced.
F=/home/raj.modi/Afxdp_path_manager/bench/results/paper-followups-20261214
last=""; fails=0
while true; do
  out=$(timeout 60 ssh -o BatchMode=yes -o ConnectTimeout=20 amma.iitgn.ac.in \
    "for u in pr1-followups pr1-followups2 pr1-followups3 pr1-followups4; do systemctl is-active \$u; done | grep -cxE 'active|activating|deactivating' | tr '\n' ' '; nice -n 19 wc -l < $F/sequence.tsv" 2>/dev/null)
  if [ -z "$out" ]; then fails=$((fails+1)); [ $fails -ge 84 ] && { echo "UNREACHABLE 14h"; exit 2; }; sleep 600; continue; fi
  fails=0
  if [ -n "$last" ] && [ "$out" != "$last" ]; then echo "$(TZ=Asia/Kolkata date +%T) CHANGE: $out"; exit 0; fi
  case "$out" in 0\ *) echo "$(TZ=Asia/Kolkata date +%T) ALL STOPPED: $out"; exit 1;; esac
  last="$out"; sleep 600
done
