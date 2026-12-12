#!/bin/bash
cd ~/pr1-e2e
pat='onvm_mgr_comb''in.*segfault'
n0=$(sudo -n dmesg | grep -c "$pat")
./drive.py jobs-kill2.txt | cut -c1-140
for l in kill2-term-bridge-onvm kill3-term-bridge-o2a kill4-kill-bridge-onvm kill5-term-sf-onvm; do
    echo "$l: segv_lines=$(grep -c 'Segmentation fault' logs/$l.log) $(grep -oE 'population changed during [a-z]+' logs/$l.log | head -1)"
done
sudo -n dmesg -T | grep "$pat" | tail -4
echo "new segfaults: $(( $(sudo -n dmesg | grep -c "$pat") - n0 ))"
sudo -n /opt/pr1-e2e/sbin/pr1-e2e status | tail -4
