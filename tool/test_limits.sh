#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Host tests for kmod/amvenc_limits.h (HARDEN.md). Exit 0 = all pass.
set -e
cd "$(dirname "$0")"
T=${TMPDIR:-/tmp}/test_limits.$$
cc -O2 -Wall -Wextra -o "$T" test_limits.c
"$T" && r=0 || r=$?
rm -f "$T"
exit $r
