#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
# Put back the two host settings the review-3 queue changes. Safe to repeat.
echo auto >/sys/bus/usb/devices/usb3/power/control
for interface in enp129s0f0np0 enp129s0f1np1; do
    ethtool --show-priv-flags "$interface" | grep -Eq '^xdp_tx_mpwqe *: on' ||
        ethtool --set-priv-flags "$interface" xdp_tx_mpwqe on
done
