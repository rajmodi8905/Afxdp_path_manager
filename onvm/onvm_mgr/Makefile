#                    openNetVM
#      https://github.com/sdnfv/openNetVM
#
# BSD LICENSE
#
# Copyright(c)
#          2015-2017 George Washington University
#          2015-2017 University of California Riverside
#          2010-2014 Intel Corporation.
# All rights reserved.
#
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the following conditions
# are met:
#
# Redistributions of source code must retain the above copyright
# notice, this list of conditions and the following disclaimer.
# Redistributions in binary form must reproduce the above copyright
# notice, this list of conditions and the following disclaimer in
# the documentation and/or other materials provided with the
# distribution.
# The name of the author may not be used to endorse or promote
# products derived from this software without specific prior
# written permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
# "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
# LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
# A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
# OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
# SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
# LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
# DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
# THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
# (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
# OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

# set this to 0 to disable flow table lookup for incoming packets
ENABLE_FLOW_LOOKUP=1

# ============================================================================
# MODE selection: DPDK (default) or AFXDP
#
#   make                     → builds with DPDK (original openNetVM)
#   make MODE=AFXDP          → builds with AF_XDP datapath
# ============================================================================
MODE ?= DPDK
VALIDATION ?= 0
SANITIZE ?= 0

ONVM_MGR_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))

ifeq ($(RTE_SDK),)
$(error "Please define RTE_SDK environment variable")
endif

# Default target, can be overriden by command line or environment
RTE_TARGET ?= x86_64-native-linuxapp-gcc

include $(RTE_SDK)/mk/rte.vars.mk

ifneq ($(CONFIG_RTE_EXEC_ENV),"linuxapp")
$(error This application can only operate in a linuxapp environment, \
please change the definition of the RTE_TARGET environment variable)
endif

# ---- AF_XDP MODE -----------------------------------------------------------
ifeq ($(MODE),AFXDP)
APP = onvm_mgr_afxdp
SRCS-y := main.c afxdp/onvm_afxdp.c afxdp/onvm_afxdp_frames.c afxdp/onvm_afxdp_ring.c afxdp/onvm_afxdp_chain.c afxdp/onvm_afxdp_nf_registry.c afxdp/nfs/afxdp_simple_forward.c

CFLAGS += -O2 -Wall -Wextra -DUSE_AFXDP -I$(ONVM_MGR_DIR)/afxdp
LDFLAGS += -lxdp -lbpf -lelf -lz -lpthread

# Build the eBPF kernel object before building the app. Use an absolute path
# since DPDK's extapp flow may execute recipes from a different working dir.
all: bpf

.PHONY: bpf	
bpf:
	$(MAKE) -C $(ONVM_MGR_DIR)/afxdp

# ---- COMBINED MODE (AF_XDP + DPDK wrapper) ---------------------------------
else ifeq ($(MODE),COMBINED)
APP = onvm_mgr_combined
SRCS-y := main.c afxdp/onvm_afxdp.c afxdp/onvm_afxdp_frames.c afxdp/onvm_afxdp_ring.c afxdp/onvm_afxdp_chain.c afxdp/onvm_afxdp_nf_registry.c afxdp/nfs/afxdp_simple_forward.c afxdp/onvm_combined_dpdk.c afxdp/onvm_combined_control.c

CFLAGS += -O2 -Wall -Wextra -Werror -DUSE_COMBINED -DUSE_AFXDP -I$(ONVM_MGR_DIR)/afxdp
CFLAGS += -I$(ONVM_MGR_DIR)/../onvm_nflib -I$(ONVM_MGR_DIR)/../lib
LDFLAGS += -lxdp -lbpf -lelf -lz -lpthread

all: bpf

.PHONY: bpf
bpf:
	$(MAKE) -C $(ONVM_MGR_DIR)/afxdp

# ---- DPDK MODE (original) --------------------------------------------------
else

# binary name
APP = onvm_mgr

# all source are stored in SRCS-y
SRCS-y := main.c onvm_init.c onvm_args.c onvm_stats.c onvm_pkt.c onvm_nf.c

INC := onvm_mgr.h onvm_init.h onvm_args.h onvm_stats.h onvm_nf.h onvm_pkt.h

CFLAGS += $(WERROR_FLAGS) -O3 $(USER_FLAGS) -fcommon
CFLAGS += -I$(SRCDIR)/../ -I$(SRCDIR)/../onvm_nflib/ -I$(SRCDIR)/../lib/
LDFLAGS += $(SRCDIR)/../lib/$(RTE_TARGET)/libonvmhelper.a
LDFLAGS += $(SRCDIR)/../onvm_nflib/$(RTE_TARGET)/libonvm.a

ifeq ($(ENABLE_FLOW_LOOKUP), 1)
CFLAGS +=-D FLOW_LOOKUP
endif

endif # MODE == AFXDP

# Reproducible validation build.  Sanitizers are opt-in because ASan and
# DPDK/AF_XDP hugepage mappings are not compatible on every supported host.
ifeq ($(VALIDATION),1)
CFLAGS := $(filter-out -O2 -O3,$(CFLAGS))
CFLAGS += -O1 -g3 -fno-omit-frame-pointer -UNDEBUG -DAFXDP_VALIDATION=1
endif

ifeq ($(SANITIZE),1)
CFLAGS += -fsanitize=address,undefined
LDFLAGS += -fsanitize=address,undefined
endif

ifeq ($(filter AFXDP COMBINED,$(MODE)),$(MODE))
AFXDP_GIT_COMMIT := $(shell git -C $(ONVM_MGR_DIR)/../.. rev-parse --short=12 HEAD 2>/dev/null || echo unknown)
AFXDP_GIT_DIRTY := $(shell test -z "$$(git -C $(ONVM_MGR_DIR)/../.. status --porcelain 2>/dev/null)" && echo clean || echo dirty)
AFXDP_LIBXDP_VERSION := $(shell pkg-config --modversion libxdp 2>/dev/null || echo unknown)
AFXDP_LIBBPF_VERSION := $(shell pkg-config --modversion libbpf 2>/dev/null || echo unknown)
CFLAGS += -DAFXDP_BUILD_COMMIT='"$(AFXDP_GIT_COMMIT)"'
CFLAGS += -DAFXDP_BUILD_TREE_STATE='"$(AFXDP_GIT_DIRTY)"'
CFLAGS += -DAFXDP_BUILD_LIBXDP='"$(AFXDP_LIBXDP_VERSION)"'
CFLAGS += -DAFXDP_BUILD_LIBBPF='"$(AFXDP_LIBBPF_VERSION)"'
CFLAGS += -DAFXDP_REPO_ROOT='"$(ONVM_MGR_DIR)/../.."'
endif

# for newer gcc, e.g. 4.4, no-strict-aliasing may not be necessary
EXTRA_CFLAGS += -fno-strict-aliasing

include $(RTE_SDK)/mk/rte.extapp.mk
