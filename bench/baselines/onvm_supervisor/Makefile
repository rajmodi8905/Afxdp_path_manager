# SPDX-License-Identifier: BSD-3-Clause
# Built with the pinned stock OpenNetVM SDK, like bench/baselines/open_netvm/Makefile.
RTE_SDK ?= $(error RTE_SDK must point to pinned DPDK)
RTE_TARGET ?= x86_64-afxdp-onvm-linuxapp-gcc
ONVM_HOME ?= $(error ONVM_HOME must point to pinned OpenNetVM)
APP := nf_supervisor
SRCS-y := nf_supervisor.c

include $(RTE_SDK)/mk/rte.vars.mk

CFLAGS += -O2 -fcommon -Wall -Wno-error
CFLAGS += -I$(ONVM_HOME)/onvm/onvm_nflib
CFLAGS += -I$(ONVM_HOME)/onvm/lib

include $(RTE_SDK)/mk/rte.extapp.mk
