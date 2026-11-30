#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
# Map MPC_E values (from the kmod's timeout print) to the ucode function and poll loop.
# usage: pcwhere.py [--map FILE] 0x735 0x736 ...   (hex or decimal word indices)
#   --map: PCs are from a patched blob; FILE is its `asm.py --map` output, which
#   translates each PC back to the stock word index this map describes.
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dis1

FW = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'firmware', 'h264_enc_mc_gxl.bin')
w = dis1.load(FW)
starts = sorted(dis1.FUNCS)
loops = []
for i, x in enumerate(w):
    m, ops, t, k = dis1.decode(x, i)
    if t is not None and t <= i and k != 'call' and i - t <= 12:
        sprs = [dis1.decode(w[j], j)[1].split(', ')[1] for j in range(t, i + 1)
                if dis1.decode(w[j], j)[0] == 'mfsp']
        if sprs: loops.append((t, i, ','.join(sorted(set(sprs)))))
args = sys.argv[1:]
orig = None
if args[:1] == ['--map']:
    orig = {}
    for l in open(args[1]):
        f = l.split()
        if f[0] == 'word': orig[int(f[1])] = None if f[2] == '-' else int(f[2])
    args = args[2:]
for a in args:
    pc = int(a, 0)
    if orig is not None:
        if orig.get(pc) is not None:
            print('patched PC %d (0x%x) -> stock %d' % (pc, pc, orig[pc])); pc = orig[pc]
        else:
            a_ = max([orig[p] for p in orig if p < pc and orig[p] is not None] or [None])
            b_ = min([orig[p] for p in orig if p > pc and orig[p] is not None] or [None])
            print('patched PC %d (0x%x) -> inserted code between stock %s and %s' % (pc, pc, a_, b_))
            if b_ is None: continue
            pc = b_
    f = max((s for s in starts if s <= pc), default=None)
    lp = [l for l in loops if l[0] <= pc <= l[1] + 1]
    print('PC %d (0x%x): in %d %s' % (pc, pc, f, dis1.FUNCS.get(f, '?')))
    print('    %s' % ' '.join(dis1.decode(w[pc], pc)[:2]) if pc < len(w) else '    (outside ucode)')
    for l in lp:
        print('    poll loop %d-%d on %s' % l)
    if 2569 <= pc <= 2603:
        print('    main loop: waiting for a hardware interrupt or a host command (see RE2-REPORT 2.3)')
