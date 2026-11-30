#!/bin/bash
# SPDX-License-Identifier: GPL-2.0
# HW21: build this directory as one out-of-tree meson-vdec.ko against the
# running kernel's headers. The upstream Makefile is unchanged and keys on
# CONFIG_VIDEO_MESON_VDEC, so it is set to m here. gcc-wrap and the rebuilt
# modpost are the repo's usual host-tool workarounds (README.md).
set -e
cd "$(dirname "$0")"
HT=${HT:-$(cd .. && pwd)/hosttools}
make -C /lib/modules/$(uname -r)/build M="$PWD" CONFIG_VIDEO_MESON_VDEC=m \
	CC="$HT/gcc-wrap" MODPOST="$HT/modpost" modules
