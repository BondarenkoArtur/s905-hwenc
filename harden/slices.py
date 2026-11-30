#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Check the slice structure of an Annex-B H.264 stream (HARDEN.md).

  slices.py STREAM.h264 WIDTH HEIGHT ROWS [FRAMES]

Every picture must have ceil(mb_height / ROWS) slices whose first_mb_in_slice
are 0, ROWS*mb_width, 2*ROWS*mb_width, ... (in order), all of one slice type.
FRAMES, if given, is the expected picture count. Uses ffmpeg's trace_headers.
Exit 0 = pass. Prints one summary line.
"""
import re, subprocess, sys


def parse(path):
    out = subprocess.run(['ffmpeg', '-v', 'verbose', '-i', path, '-c', 'copy', '-bsf:v', 'trace_headers',
                          '-f', 'null', '-'], capture_output=True, text=True).stderr
    pics, cur, typ = [], None, None
    for line in out.splitlines():
        m = re.search(r'\b(first_mb_in_slice|slice_type)\s+\S+ = (\d+)', line)
        if not m:
            continue
        v = int(m.group(2))
        if m.group(1) == 'first_mb_in_slice':
            if v == 0:
                cur = []
                pics.append(cur)
            cur.append([v, None])
        elif cur:
            cur[-1][1] = v % 5
    return pics


def main(a):
    path, w, h, rows = a[0], int(a[1]), int(a[2]), int(a[3])
    frames = int(a[4]) if len(a) > 4 else None
    mbw, mbh = (w + 15) // 16, (h + 15) // 16
    want = [k * rows * mbw for k in range((mbh + rows - 1) // rows)]
    pics = parse(path)
    bad = []
    for i, p in enumerate(pics):
        firsts = [s[0] for s in p]
        if firsts != want:
            bad.append('pic %d first_mb %s' % (i, firsts[:6] + (['...'] if len(firsts) > 6 else [])))
        if len({s[1] for s in p}) != 1:
            bad.append('pic %d mixed slice types %s' % (i, sorted({s[1] for s in p})))
    if frames is not None and len(pics) != frames:
        bad.append('%d pictures, want %d' % (len(pics), frames))
    if not pics:
        bad.append('no slices found')
    print('%s %s: %d pictures, %d slices/picture expected (first_mb step %d)%s' % (
        'FAIL' if bad else 'PASS', path, len(pics), len(want), rows * mbw,
        '' if not bad else ': ' + '; '.join(bad[:3])))
    return 1 if bad else 0


if __name__ == '__main__':
    if len(sys.argv) < 5:
        print(__doc__)
        sys.exit(2)
    sys.exit(main(sys.argv[1:]))
