#!/bin/bash
# Continue Harsh's Codex P2/P3 campaign (tree sigmetrics2027-p0-resume) with its own prepared plans and the
# same conditions as its earlier blocks (afxdpbench slice, performance governor, no extra host isolation):
#   I6 pacing (qualification, then 18 points), then P3 copy vs transfer at 1.2 Mpps (qualification, then 36 points).
set -u
D=/home/raj.modi/Afxdp_path_manager/bench/.build/sigmetrics2027-p0-resume
R=$D/bench/results/p0-resume
S=$R/xpm-next-sequence.tsv
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=safe.directory GIT_CONFIG_VALUE_0=$D SUDO_UID=1005 SUDO_GID=1005 PYTHONDONTWRITEBYTECODE=1
cd $D
for n in enp129s0f0np0 enp129s0f1np1 enp193s0f0np0 enp193s0f1np1; do
  ! ip -d link show $n | grep -q prog/xdp || { echo "HALT leftover-xdp $n" >> $S; exit 1; }
done
run() {  # name plan duration
  local start=$(TZ=Asia/Kolkata date +%FT%T)
  /usr/bin/python3 research/sigmetrics_revision/campaigns/p2-ingress/sweep.py run --points $R/$2 \
    --inputs $R/inputs --binaries $D/bin --output $R/$1 --duration $3 --port1-rx-core 28 \
    --continue-on-failure --hardware-lock /home/raj.modi/Afxdp_path_manager/bench/results/.paper-hardware.lock >> $R/$1.log 2>&1
  local rc=$?
  printf '%s\t%s\t%s\t%s\n' $1 $start "$(TZ=Asia/Kolkata date +%FT%T)" $rc >> $S
}
run e1-pacing-01-qual e1-pacing-01-qualification-plan.json 5
run e1-pacing-01 e1-pacing-01-plan.json 30
run e2-common-01-qual e2-common-01-qual-plan.json 5
run e2-common-01 e2-common-01-plan.json 30
chown -R raj.modi: $R
