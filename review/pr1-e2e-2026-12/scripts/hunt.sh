#!/bin/bash
# Repeat O2A 1.888 Mpps with the MAC probe until a bad-state run is caught (max 6).
cd ~/pr1-e2e
for rep in 1 2 3 4 5 6; do
    printf 'hunt - zero_copy_ipc_o2a 64 1888446 5 %s\n' $rep > jobs-hunt.txt
    ./drive.py jobs-hunt.txt > hunt-$rep.out & dp=$!
    sleep 1
    sudo -n /var/lib/pr1-e2e/ab/macprobe.sh /var/lib/pr1-e2e/ab/mac-$rep.txt
    wait $dp; cat hunt-$rep.out | head -2 | cut -c1-160; sudo -n grep -v "^#" /var/lib/pr1-e2e/ab/mac-$rep.txt | head -1
    r=$(grep -oE "rx_mpps=[0-9.]+ loss=[0-9.]+" hunt-$rep.out)
    echo "rep $rep :: $r"
    sudo -n /var/lib/pr1-e2e/ab/agg.py /var/lib/pr1-e2e/ab/mac-$rep.txt
    loss=$(echo "$r" | sed -E 's/.*loss=([0-9]+).*/\1/')
    [[ ${loss:-0} -ge 5 ]] && { echo "BAD STATE CAUGHT at rep $rep"; break; }
done
