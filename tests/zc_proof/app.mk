# One DPDK (legacy make, 20.05) application. Called from Makefile with APP= SRC= [XDP=1].
ifeq ($(RTE_SDK),)
$(error "Please define RTE_SDK")
endif
RTE_TARGET ?= x86_64-native-linuxapp-gcc
include $(RTE_SDK)/mk/rte.vars.mk

SRCS-y := $(SRC)
CFLAGS += -O2 -g -Wall -Wextra -Werror -DALLOW_EXPERIMENTAL_API -I$(SRCDIR)
ifeq ($(XDP),1)
CFLAGS += -I/usr/local/include
LDLIBS += -L/usr/local/lib -l:libxdp.a -lbpf -lelf -lz
endif

include $(RTE_SDK)/mk/rte.extapp.mk
