ifeq ($(RTE_SDK),)
$(error "Please define RTE_SDK")
endif

RTE_TARGET ?= x86_64-native-linuxapp-gcc
include $(RTE_SDK)/mk/rte.vars.mk

APP = nf_drop_recovery_test
SRCS-y := main.c
CFLAGS += -O2 -g3 -Wall -Wextra -Werror -Wno-unused-function -Wno-unused-parameter
CFLAGS += -DALLOW_EXPERIMENTAL_API
CFLAGS += -I$(SRCDIR)/../../onvm/onvm_nflib -I$(SRCDIR)/../../onvm/lib

include $(RTE_SDK)/mk/rte.extapp.mk
