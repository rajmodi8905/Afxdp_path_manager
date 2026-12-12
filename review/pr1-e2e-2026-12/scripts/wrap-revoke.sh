#!/bin/bash
# Retire the pr1-e2e wrapper grant now, WITHOUT its cleanup/irqbalance steps (Harsh's stages are running).
set -u
echo "job active: $(systemctl is-active pr1-e2e-job.service)"
echo "users of /opt/pr1-e2e: $(sudo -n lsof +D /opt/pr1-e2e 2>/dev/null | tail -n +2 | wc -l)"
sudo -n rm -f /etc/sudoers.d/90-pr1-e2e
sudo -n systemctl disable --now pr1-e2e-revoke.timer 2>&1 | tail -1
sudo -n rm -f /etc/systemd/system/pr1-e2e-revoke.timer /etc/systemd/system/pr1-e2e-revoke.service
sudo -n systemctl daemon-reload
sudo -n rm -rf /opt/pr1-e2e
sudo -n rm -f /run/pr1-e2e.lock /usr/local/sbin/pr1-e2e-revoke
sudo -n visudo -c | tail -2
ls /etc/sudoers.d/; systemctl list-timers --all --no-pager | grep pr1 
ps -eo pid,etime,args | grep -E "continue_|stage2_tail|chains.py" | grep -v grep | wc -l
