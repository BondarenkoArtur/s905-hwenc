#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
# Cross-references: who branches/calls/jumps to each address given on the command line.
import os, struct, sys, collections
FW = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'firmware', 'h264_enc_mc_gxl.bin')
data = open(FW, 'rb').read()
w = struct.unpack('<%dI' % (len(data) // 4), data)
def sx(v, b): return v - (1 << b) if v & (1 << (b - 1)) else v
T = collections.defaultdict(list)
for i, x in enumerate(w):
    o = (x >> 22) & 63
    if o in (48, 49):
        T[i + sx((x >> 6) & 0x1fff, 13)].append('%d:%s' % (i, 'call' if o == 48 else 'jmp'))
    elif 40 <= o <= 47:
        t = i + (sx((x >> 14) & 0x3f, 6) if (x >> 21) & 1 else sx((x >> 12) & 0xff, 8))
        T[t].append('%d:b%d' % (i, o))
if len(sys.argv) > 1 and sys.argv[1] == 'range':
    a, b = int(sys.argv[2]), int(sys.argv[3])
    for t in sorted(T):
        if a <= t <= b: print(t, ' '.join(T[t]))
else:
    for a in sys.argv[1:]:
        print(a, ' '.join(T.get(int(a), [])))
