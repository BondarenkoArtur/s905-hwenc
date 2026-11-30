# SPDX-License-Identifier: GPL-2.0-or-later
# amvenc_v4l2.ko: V4L2 mem2mem front end on ../kmod/amvenc.c (see ../V4L2.md).
# Never load together with amvenc.ko (the second one refuses).
obj-m += amvenc_v4l2.o
KDIR ?= /lib/modules/$(shell uname -r)/build
# same ophub host-tool workarounds as ../kmod/Makefile (README), used only
# once ../hosttools/modpost has been built
HT := $(abspath $(CURDIR)/../hosttools)
HOSTOPTS ?= $(if $(wildcard $(HT)/modpost),CC=$(HT)/gcc-wrap MODPOST=$(HT)/modpost)

all:
	$(MAKE) -C $(KDIR) M=$(CURDIR) $(HOSTOPTS) modules

clean:
	$(MAKE) -C $(KDIR) M=$(CURDIR) clean
