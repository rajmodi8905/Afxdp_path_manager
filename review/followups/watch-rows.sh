#!/bin/bash
# Wait until amma's follow-up sequence.tsv gains a row beyond the first $1 rows, then print the new rows.
# Polls every 5 min; tolerates up to 14 h of failed polls (VPN off).
n=${1:?row count}; fails=0
while :; do
  out=$(timeout 60 ssh -o BatchMode=yes -o ConnectTimeout=20 amma.iitgn.ac.in \
    'cat ~/Afxdp_path_manager/bench/results/paper-followups-20261214/sequence.tsv' 2>/dev/null)
  if [ -n "$out" ]; then
    fails=0
    rows=$(printf '%s\n' "$out" | wc -l)
    [ "$rows" -gt "$n" ] && { printf '%s\n' "$out" | tail -n +$((n + 1)); exit 0; }
  else
    fails=$((fails + 1)); [ $fails -ge 168 ] && { echo "UNREACHABLE 14h"; exit 2; }
  fi
  sleep 300
done
