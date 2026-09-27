# SPDX-License-Identifier: BSD-3-Clause
CLANG ?= clang
CC ?= cc
ARCH_INC := -I/usr/include/$(shell uname -m)-linux-gnu
BPF_CFLAGS := -O2 -g -target bpf -D__BPF_TRACING__ $(ARCH_INC)
USER_CFLAGS := -O2 -g -std=c11 -Wall -Wextra -Werror
LIBBPF_CFLAGS := $(shell pkg-config --cflags libbpf)
LIBBPF_LIBS := $(shell pkg-config --libs libbpf)

.PHONY: all clean

all: xdp_redirect_kern.o loader

xdp_redirect_kern.o: xdp_redirect_kern.c
	$(CLANG) $(BPF_CFLAGS) -c $< -o $@

loader: loader.c
	$(CC) $(USER_CFLAGS) $(LIBBPF_CFLAGS) $< -o $@ $(LIBBPF_LIBS) -lelf -lz

clean:
	rm -f xdp_redirect_kern.o loader
