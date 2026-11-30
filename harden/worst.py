#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Worst-frame table for kmod/amvenc_limits.h from the noise sweep (HARDEN.md).

  worst.py DIR      DIR holds henc -l logs n_<content><H>_q<QP>.csv (stick/noise.sh)

Prints, per QP, the largest I and P frame in bytes per macroblock for each
content, the table value (max over everything at this QP or any higher QP, so
it never rises with QP, rounded up), and a C initialiser.
"""
import csv, glob, math, os, re, sys

MBS = {1080: 120 * 68, 720: 80 * 45}


def main(d):
    best = {}                       # qp -> {(content, type): bpm}
    for fn in glob.glob(os.path.join(d, 'n_*_q*.csv')):
        m = re.match(r'n_([a-z]+)(\d+)_q(\d+)\.csv', os.path.basename(fn))
        c, h, q = m.group(1) + m.group(2), int(m.group(2)), int(m.group(3))
        for r in csv.DictReader(open(fn)):
            bpm = int(r['bytes']) / MBS[h]
            k = (c, r['type'])
            best.setdefault(q, {})[k] = max(best.get(q, {}).get(k, 0), bpm)
    keys = sorted({k for v in best.values() for k in v})
    print('qp ' + ' '.join('%9s' % ('%s/%s' % k) for k in keys) + '   table')
    table, run = {}, 0
    for q in range(51, -1, -1):
        if q in best:
            run = max([run] + list(best[q].values()))
        table[q] = math.ceil(run) if q in best or run else None
    for q in range(52):
        if q in best:
            print('%2d ' % q + ' '.join('%9.1f' % best[q][k] if k in best[q] else '%9s' % '-' for k in keys)
                  + '   %d' % table[q])
    missing = [q for q in range(52) if table[q] is None]
    if missing:
        print('missing QPs:', missing)
        return 1
    print('C table:')
    vals = [table[q] for q in range(52)]
    for i in range(0, 52, 10):
        print('\t' + ' '.join('%d,' % v for v in vals[i:i + 10]))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
