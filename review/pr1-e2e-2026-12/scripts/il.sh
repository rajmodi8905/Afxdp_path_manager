#!/bin/bash
# Interleaved: none / cb / none / dummy / fb / none at 1.888 Mpps O2A, 5 s each.
N=enp193s0f0np0; cd ~/pr1-e2e
rep=6
for m in none 08:c0:eb:bf:ef:cb none 02:00:00:00:00:01 08:c0:eb:bf:ef:fb none 08:c0:eb:bf:ef:ca; do
    [[ $m == none ]] || sudo -n bridge fdb add $m dev $N self permanent
    printf 'il - zero_copy_ipc_o2a 64 1888446 5 %s\n' $rep > jobs-il.txt
    r=$(./drive.py jobs-il.txt)
    [[ $m == none ]] || sudo -n bridge fdb del $m dev $N self
    echo "$m :: $(echo "$r" | grep -oE "rx_mpps=[0-9.]+ loss=[0-9.]+")"
    rep=$((rep+1))
done
bridge fdb show dev $N self | diff fdb-before.txt - && echo FDB_RESTORED
