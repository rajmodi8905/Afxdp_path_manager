#!/bin/bash
# Poll amma every 10 min until the stage-4 driver exits or reports an error. Tolerates VPN drops up to 3 h.
fails=0
while true; do
  out=$(timeout 60 ssh -o BatchMode=yes -o ConnectTimeout=20 amma.iitgn.ac.in 'B=~/Afxdp_path_manager/bench/results/review-full-20261203; python3 -c "import json;d=json.load(open(\"$B/matched-continuation-status.json\"));print(d.get(\"stage\"),\"|err=\",d.get(\"error\"))"; pgrep -f "continue_matched_baselines[.]py" >/dev/null && echo RUNNING || echo EXITED; find $B/04-matched-stock-kernel/points -name point.json 2>/dev/null | wc -l' 2>&1)
  if [ $? -ne 0 ]; then fails=$((fails+1)); [ $fails -ge 18 ] && { echo "UNREACHABLE $(date -u +%H:%M)"; exit 2; }; sleep 600; continue; fi
  fails=0
  echo "$(date -u +%H:%M) $(echo $out | tr '\n' ' ')"
  case "$out" in *EXITED*) exit 0;; esac
  case "$out" in *"err= None"*) ;; *) exit 0;; esac
  sleep 600
done
