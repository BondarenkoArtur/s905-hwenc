# SPDX-License-Identifier: GPL-2.0-or-later
obj-m += amvenc.o
KDIR ?= /lib/modules/$(shell uname -r)/build
# The ophub kernel was built with gcc 15 / glibc 2.38 host tools; Debian
# bookworm has gcc 12 / glibc 2.36. ../hosttools has a gcc wrapper and a
# locally rebuilt modpost (see README). Both are used only once
# ../hosttools/modpost has been built; otherwise the kernel's own compiler
# settings and modpost are used.
HT := $(abspath $(CURDIR)/../hosttools)
HOSTOPTS ?= $(if $(wildcard $(HT)/modpost),CC=$(HT)/gcc-wrap MODPOST=$(HT)/modpost)

all:
	$(MAKE) -C $(KDIR) M=$(CURDIR) $(HOSTOPTS) modules

clean:
	$(MAKE) -C $(KDIR) M=$(CURDIR) clean
