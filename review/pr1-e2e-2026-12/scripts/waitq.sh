#!/bin/bash
# Poll amma until stage 4 leaves offline build/qualification, errors, or the driver exits.
fails=0
for i in $(seq 1 120); do
  out=$(timeout 60 ssh -o BatchMode=yes -o ConnectTimeout=20 amma.iitgn.ac.in 'B=~/Afxdp_path_manager/bench/results/review-full-20261203; python3 -c "import json;d=json.load(open(\"$B/matched-continuation-status.json\"));print(d.get(\"stage\"),\"|err=\",d.get(\"error\"))"; pgrep -f "continue_matched_baselines[.]py" >/dev/null && echo RUNNING || echo EXITED; ls $B/04-matched-stock-kernel/points/onvm-af-xdp/1/64 2>/dev/null | tail -2' 2>&1)
  if [ $? -ne 0 ]; then fails=$((fails+1)); [ $fails -ge 12 ] && { echo "UNREACHABLE"; exit 2; }; sleep 120; continue; fi
  fails=0
  echo "$(date -u +%H:%M) $out" | tr '\n' ' '; echo
  case "$out" in *EXITED*|*"err= "[!N]*) exit 0;; esac
  stage=$(echo "$out" | head -1 | cut -d' ' -f1)
  case "$stage" in 04-baseline-offline-build|04-manager-offline-build|04-manager-offline-test|04-review-tests|04-harness-tests|04-qualification|04-qualify*) ;; *) exit 0;; esac
  sleep 120
done
