#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Per-frame macroblock-type statistics of an H.264 stream, from ffmpeg's
`-debug mb_type` dump (single-threaded decode, so lines are not interleaved).

    mbstat.py in.h264 [--frames] [--json out.json]

Classes from ffmpeg's mb_type characters (libavcodec debug):
  intra: i (I4x4), I (I16x16), A (acpred), P (PCM)
  skip:  S
  inter: > (L0), < (L1), X (bi), d/D (direct), g/G (GMC)
Prints totals over P frames: intra/inter/skip %, I4 vs I16, and inter
partition (16x16 / 16x8 / 8x16 / 8x8) shares.
"""
import json
import re
import subprocess
import sys

INTRA, SKIP = set('iIAP'), set('S')
INTER = set('><XdDgG')
CELLS = re.compile(r'^(?:[iIAPS><XdDgG?][ +\-|][ =])+[iIAPS><XdDgG?]?[ +\-|]?\s*$')
ROW = re.compile(r'^\s*(\d+) (.*)$')  # '  16 i  I ...'


def stats(path):
    p = subprocess.run(['ffmpeg', '-hide_banner', '-nostats', '-threads', '1', '-debug', 'mb_type',
                        '-i', path, '-f', 'null', '-'], capture_output=True, text=True, errors='replace')
    # ffmpeg probes the stream with a second decoder context first; keep only
    # the context that decodes the most frames (the real decode)
    byctx, cur, header = {}, None, False
    for line in p.stderr.splitlines():
        k = line.find('] ')
        if not line.startswith('[h264') or k < 0:
            continue
        ctx, body = line[:k], line[k + 2:]
        if body.startswith('New frame, type: '):
            cur = dict(type=body[17:18], intra=0, i4=0, i16=0, inter=0, skip=0, other=0,
                       p16x16=0, p16x8=0, p8x16=0, p8x8=0)
            byctx.setdefault(ctx, []).append(cur)
            header = True
            continue
        if not byctx.get(ctx) or byctx[ctx][-1] is not cur:
            continue
        if cur is None:
            continue
        if not body.strip() or set(body) <= set('0123456789 '):
            continue          # column-number header (newer ffmpeg)
        m = ROW.match(body)   # newer ffmpeg prefixes the row's pixel y
        cells = m.group(2) if m else body
        if not CELLS.match(cells):
            continue          # some other debug message
        for j in range(0, len(cells) - 2, 3):
            c, seg = cells[j], cells[j + 1]
            if c in INTRA:
                cur['intra'] += 1
                cur['i4' if c == 'i' else 'i16'] += 1
            elif c in SKIP:
                cur['skip'] += 1
            elif c in INTER:
                cur['inter'] += 1
                cur[{'+': 'p8x8', '-': 'p16x8', '|': 'p8x16'}.get(seg, 'p16x16')] += 1
            elif c != ' ':
                cur['other'] += 1
    frames = max(byctx.values(), key=len) if byctx else []
    e = subprocess.run(['ffmpeg', '-v', 'error', '-i', path, '-f', 'null', '-'],
                       capture_output=True, text=True, errors='replace')
    errs = len([l for l in e.stderr.splitlines() if l.strip()])
    return frames, errs


def main():
    path = sys.argv[1]
    frames, errs = stats(path)
    pf = [f for f in frames if f['type'] == 'P']
    tot = {k: sum(f[k] for f in pf) for k in ('intra', 'i4', 'i16', 'inter', 'skip', 'other',
                                              'p16x16', 'p16x8', 'p8x16', 'p8x8')}
    n = tot['intra'] + tot['inter'] + tot['skip'] + tot['other']
    inter = max(tot['inter'], 1)
    res = dict(file=path, frames=len(frames), p_frames=len(pf), mbs_per_p=(n / len(pf)) if pf else 0,
               intra_pct=100 * tot['intra'] / n if n else 0, inter_pct=100 * tot['inter'] / n if n else 0,
               skip_pct=100 * tot['skip'] / n if n else 0, other=tot['other'],
               i4_share=100 * tot['i4'] / max(tot['intra'], 1),
               p16x16_share=100 * tot['p16x16'] / inter, p8x8_share=100 * tot['p8x8'] / inter,
               decode_error_lines=errs)
    print('P frames %(p_frames)d/%(frames)d, %(mbs_per_p).0f MB each: intra %(intra_pct).1f%% inter %(inter_pct).1f%% '
          'skip %(skip_pct).1f%% (other %(other)d); I4 share of intra %(i4_share).0f%%; '
          '16x16 share of inter %(p16x16_share).0f%%, 8x8 %(p8x8_share).0f%%; decode error lines %(decode_error_lines)d' % res)
    if '--frames' in sys.argv:
        for i, f in enumerate(frames):
            print(i, f['type'], 'intra', f['intra'], 'inter', f['inter'], 'skip', f['skip'])
    if '--json' in sys.argv:
        json.dump(dict(summary=res, frames=frames), open(sys.argv[sys.argv.index('--json') + 1], 'w'))


if __name__ == '__main__':
    main()
