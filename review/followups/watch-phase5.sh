#!/bin/bash
# Mac-side watcher for phase 5: prints each new sequence.tsv row from amma; exits when phase 5 is done.
# Tolerates up to 14 h without the VPN (polls every 5 min).
F=Afxdp_path_manager/bench/results/paper-followups-20261214
seen=$(timeout 60 ssh -o BatchMode=yes -o ConnectTimeout=20 amma.iitgn.ac.in "wc -l < $F/sequence.tsv" 2>/dev/null || echo 0)
fails=0
while :; do
  sleep 300
  out=$(timeout 60 ssh -o BatchMode=yes -o ConnectTimeout=20 amma.iitgn.ac.in \
    "tail -n +$((seen+1)) $F/sequence.tsv; echo ==; grep -c 'phase 5 done' $F/logs/phase5.log; systemctl is-active pr1-followups5b" 2>/dev/null)
  if [ -z "$out" ]; then fails=$((fails+1)); [ $fails -ge 168 ] && { echo "UNREACHABLE 14h"; exit 2; }; continue; fi
  fails=0
  rows=$(printf '%s\n' "$out" | awk '/^==$/ {exit} {print}')
  if [ -n "$rows" ]; then printf '%s\n' "$rows"; seen=$((seen + $(printf '%s\n' "$rows" | wc -l))); fi
  done_n=$(printf '%s\n' "$out" | awk 'f {print; exit} /^==$/ {f=1}')
  state=$(printf '%s\n' "$out" | tail -n 1)
  if [ "${done_n:-0}" -ge 2 ] || { [ "$state" != active ] && [ "$state" != activating ]; }; then echo "PHASE5 END state=$state"; exit 0; fi
  [ -n "$rows" ] && exit 0
done
