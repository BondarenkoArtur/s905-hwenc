#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
# Opcode histogram across several AMRISC blobs; shows opcodes absent from the GXL encoder,
# with a few decoded examples in context. usage: ophist.py ref.bin other1.bin [other2.bin ...]
import sys, os, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dis1

def ops(path):
    w = dis1.load(path)
    return w, collections.Counter((x >> 22) & 63 for x in w if x and (x >> 28) == 0)

ref_w, ref = ops(sys.argv[1])
for p in sys.argv[2:]:
    w, c = ops(p)
    bad = sum(1 for x in w if (x >> 28) != 0)
    new = sorted(o for o in c if o not in ref)
    print('== %s: %d words, %d with bits31:28!=0 (data/other), new ops: %s' % (
        os.path.basename(p), len(w), bad, ', '.join('%d(%d)' % (o, c[o]) for o in new)))
    for o in new:
        shown = 0
        for i, x in enumerate(w):
            if x and (x >> 28) == 0 and (x >> 22) & 63 == o:
                ctx = ' | '.join('%s %s' % dis1.decode(w[j], j)[:2] for j in range(max(0, i - 2), min(len(w), i + 3)))
                print('   op%-2d @%-5d %07x  %s' % (o, i, x, ctx))
                shown += 1
                if shown == 3: break
