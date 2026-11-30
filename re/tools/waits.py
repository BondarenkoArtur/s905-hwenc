#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
# Find polling loops: a backward branch/jump whose body (target..branch) reads an SPR.
# Prints the loop range, the SPRs read, the exit test, and whether a counter bounds it.
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dis1

w = dis1.load(sys.argv[1] if len(sys.argv) > 1 else
              os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'firmware', 'h264_enc_mc_gxl.bin'))
for i, x in enumerate(w):
    m, ops, t, k = dis1.decode(x, i)
    if t is None or t > i or k == 'call' or i - t > 12:
        continue
    body = range(t, i + 2)
    sprs, tests, counter = [], [], False
    for j in body:
        mj, oj, tj, kj = dis1.decode(w[j], j)
        if mj == 'mfsp': sprs.append(oj.split(', ')[1])
        if kj == 'cbr': tests.append('%s %s' % (mj, oj))
        if mj in ('subi', 'addi') and j != t and 'r' in oj: counter = counter or mj == 'subi'
    if sprs:
        print('%4d-%-4d %-4s polls %-40s test: %-45s %s' % (
            t, i, m, ','.join(sorted(set(sprs))), '; '.join(tests),
            'BOUNDED (down-counter)' if counter else 'UNBOUNDED'))
