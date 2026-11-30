# SPDX-License-Identifier: GPL-2.0-or-later
obj-m += amvjpeg.o
# register indices are shared with the H.264 module (read only from here)
ccflags-y += -I$(src)/../kmod
KDIR ?= /lib/modules/$(shell uname -r)/build
# same ophub host-tool workarounds as ../kmod (see README), used only once
# $(HT)/modpost has been built
HT ?= $(abspath $(CURDIR)/../hosttools)
HOSTOPTS ?= $(if $(wildcard $(HT)/modpost),CC=$(HT)/gcc-wrap MODPOST=$(HT)/modpost)

all:
	$(MAKE) -C $(KDIR) M=$(CURDIR) $(HOSTOPTS) modules

hjpeg: hjpeg.c amvjpeg.h
	$(CC) -O2 -Wall -Wextra -o $@ hjpeg.c

clean:
	$(MAKE) -C $(KDIR) M=$(CURDIR) clean
	rm -f hjpeg
