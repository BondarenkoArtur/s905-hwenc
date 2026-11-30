#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
# Every special register (HCODEC/DOS) the ucode reads or writes, with word indices.
import sys, os, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dis1
w = dis1.load(sys.argv[1] if len(sys.argv) > 1 else
              os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'firmware', 'h264_enc_mc_gxl.bin'))
R, W = collections.defaultdict(list), collections.defaultdict(list)
for i, x in enumerate(w):
    op = (x >> 22) & 63
    if op in (24, 25, 32):
        n = dis1.spr((x >> 8) & 0xfff)
        (R if op == 25 else W)[n].append(i)
names = sorted(set(R) | set(W))
print('%-26s %-40s %s' % ('register', 'written at', 'read at'))
for n in names:
    f = lambda l: ','.join(map(str, l[:8])) + ('..(%d)' % len(l) if len(l) > 8 else '')
    print('%-26s %-40s %s' % (n, f(W[n]), f(R[n])))
