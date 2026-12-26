# SPDX-License-Identifier: BSD-3-Clause
CLANG ?= clang
CC ?= cc
ARCH_INC := -I/usr/include/$(shell uname -m)-linux-gnu
BPF_CFLAGS := -O2 -g -target bpf -D__BPF_TRACING__ $(ARCH_INC)
USER_CFLAGS := -O2 -g -std=c11 -Wall -Wextra -Werror
LIBBPF_CFLAGS := $(shell pkg-config --cflags libbpf)
LIBBPF_LIBS := $(shell pkg-config --libs libbpf)
LOADER_DEFINES := -DPROGRAM_NAME='"xdp_tx_same"' -DMODE_NAME='"xdp_tx"'

.PHONY: all clean

all: xdp_tx_kern.o loader

xdp_tx_kern.o: xdp_tx_kern.c
	$(CLANG) $(BPF_CFLAGS) -c $< -o $@

loader: ../xdp_redirect/loader.c
	$(CC) $(USER_CFLAGS) $(LOADER_DEFINES) $(LIBBPF_CFLAGS) $< -o $@ \
		$(LIBBPF_LIBS) -lelf -lz

clean:
	rm -f xdp_tx_kern.o loader
