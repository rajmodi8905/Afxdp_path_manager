#!/bin/bash
cd ~/pr1-e2e
printf 'dbg - zero_copy_ipc_o2a 64 944223 5 1\n' > jobs-dbg.txt
./drive.py jobs-dbg.txt > dbg.out & dp=$!
sleep 1
sudo -n /var/lib/pr1-e2e/ab/probedbg.sh
wait $dp
cat dbg.out
