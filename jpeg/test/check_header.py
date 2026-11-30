#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Mac-side check of the vendor JPEG header and LUT code, before any stick run.

For each size and quality (Annex K tables, -t 1) it runs host_vendor, then:
 1. parses the header: SOI, DQT, DHT, SOF0 and SOS, and that it ends on a
    multiple of 8 bytes (the vendor pads with 0xff fill bytes);
 2. compares the DQT and DHT tables with what libjpeg (cjpeg -quality Q
    -baseline, 4:2:0) writes for the same quality;
 3. splices our header in front of libjpeg's scan data and checks that
    djpeg decodes the result to the same pixels as libjpeg's own file;
 4. rebuilds the Huffman LUT words (canonical codes) and the quant LUT
    words independently and compares them with the register writes.

    check_header.py HOST_VENDOR SRC.ppm-or-video TMPDIR
"""
import os
import subprocess
import sys

SIZES = [(1920, 1080), (1280, 720), (640, 480), (176, 144)]
QUALS = [10, 50, 75, 90, 100]


def segments(b):
    """(marker, payload) list up to and including SOS; then scan bytes"""
    assert b[:2] == b'\xff\xd8', 'no SOI'
    i, out = 2, []
    while True:
        while b[i] == 0xff and b[i + 1] == 0xff:   # fill bytes
            i += 1
        assert b[i] == 0xff, 'marker expected at %d' % i
        m = b[i + 1]
        n = b[i + 2] << 8 | b[i + 3]
        out.append((m, b[i + 4:i + 2 + n]))
        i += 2 + n
        if m == 0xda:
            return out, i


def tables(segs):
    q, h, sof = {}, {}, None
    for m, p in segs:
        if m == 0xdb:
            j = 0
            while j < len(p):
                assert p[j] >> 4 == 0
                q[p[j] & 15] = list(p[j + 1:j + 65])
                j += 65
        elif m == 0xc4:
            j = 0
            while j < len(p):
                tc_th = p[j]
                cnt = list(p[j + 1:j + 17])
                vals = list(p[j + 17:j + 17 + sum(cnt)])
                h[tc_th] = (cnt, vals)
                j += 17 + sum(cnt)
        elif m == 0xc0:
            sof = p
    return q, h, sof


def canon(cnt, vals):
    code, out = 0, []
    k = 0
    for ln in range(1, 17):
        for _ in range(cnt[ln - 1]):
            out.append((vals[k], ln, code))
            code += 1
            k += 1
        code <<= 1
    return out


def lut_words(cnt, vals, ac):
    n = 162 if ac else 12
    lut = [0] * n
    for v, ln, code in canon(cnt, vals):
        if ac:
            run, size = v >> 4, v & 15
            addr = 0 if v == 0 else 161 if v == 0xf0 else 1 + 16 * (size - 1) + run
        else:
            addr = v
        lut[addr] = (ln - 1) << 16 | code
    return lut


def recip(q):          # vendor reciprocal() table, read from vendor_jpegenc.inc
    return RECIP[q] if q in RECIP else 257


def load_recip():
    t, cur = {}, None
    src = open(os.path.join(os.path.dirname(__file__), '..', 'vendor_jpegenc.inc')).read()
    body = src[src.index('static u32 reciprocal(u32 q)'):src.index('} /* reciprocal */')]
    for line in body.splitlines():
        line = line.strip()
        if line.startswith('case '):
            cur = int(line[5:-1])
        elif line.startswith('q_recip =') and cur is not None:
            t[cur] = int(line.split('=')[1].strip(' ;'))
            cur = None
    return t


RECIP = {}


def main():
    global RECIP
    host, src, tmp = sys.argv[1:4]
    RECIP = load_recip()
    bad = 0
    # how the vendor reciprocal relates to 65535/q (documented in JPEG.md)
    off = [q for q in range(1, 256) if RECIP.get(q, 257) != round(65535 / q)]
    print('reciprocal: %d entries, differs from round(65535/q) at q=%s' % (len(RECIP), off[:20]))
    for w, h in SIZES:
        ppm = os.path.join(tmp, 'src_%dx%d.ppm' % (w, h))
        if not os.path.exists(ppm):
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-ss', '10', '-i', src, '-frames:v', '1',
                            '-vf', 'scale=%d:%d' % (w, h), ppm], check=True)
        for q in QUALS:
            hb, lt = os.path.join(tmp, 'h.bin'), os.path.join(tmp, 'lut.txt')
            subprocess.run([host, str(w), str(h), str(q), '1', hb, lt], check=True,
                           stderr=subprocess.DEVNULL)
            ours = open(hb, 'rb').read()
            ref = subprocess.run(['cjpeg', '-quality', str(q), '-baseline', '-sample', '2x2',
                                  '-dct', 'int', ppm], check=True, capture_output=True).stdout
            s1, end1 = segments(ours)
            s2, end2 = segments(ref)
            q1, h1, sof1 = tables(s1)
            q2, h2, sof2 = tables(s2)
            errs = []
            if end1 != len(ours):
                errs.append('header has %d bytes after SOS' % (len(ours) - end1))
            if len(ours) % 8:
                errs.append('header length %d not a multiple of 8' % len(ours))
            if q1 != q2:
                errs.append('DQT differs')
            if h1 != h2:
                errs.append('DHT differs')
            hh, ww = sof1[1] << 8 | sof1[2], sof1[3] << 8 | sof1[4]
            if (ww, hh) != (w, h) or sof1[5] != 3 or sof1[7] != 0x22 or sof1[10] != 0x11:
                errs.append('SOF %r' % sof1)
            spliced = ours + ref[end2:]
            sp = os.path.join(tmp, 'spliced.jpg')
            open(sp, 'wb').write(spliced)
            a = subprocess.run(['djpeg', '-ppm', sp], capture_output=True)
            b = subprocess.run(['djpeg', '-ppm'], input=ref, capture_output=True)
            if a.returncode or a.stdout != b.stdout:
                errs.append('spliced decode differs (%s)' % a.stderr.decode().strip())
            # register writes
            wr = [l.split() for l in open(lt) if l.startswith('0x')]
            regs = [(int(r, 16), int(v, 16)) for r, v in wr]
            qd = [v for r, v in regs if r == 0x1f29]
            hd = [v for r, v in regs if r == 0x1d5b]
            exp_q = []
            for t in (0, 1):
                nat = [0] * 64
                zz = ZIGZAG
                for j in range(64):
                    nat[zz[j]] = q1[t][j]
                exp_q += [recip(nat[i]) | recip(nat[i + 1]) << 16 for i in range(0, 64, 2)]
            if qd != exp_q:
                errs.append('quant LUT words differ')
            exp_h = (lut_words(*h1[0x00], False) + lut_words(*h1[0x01], False) +
                     lut_words(*h1[0x10], True) + lut_words(*h1[0x11], True))
            if hd != exp_h:
                errs.append('Huffman LUT words differ (%d vs %d)' % (len(hd), len(exp_h)))
            print('%4dx%-4d q%-3d header %d B: %s' % (w, h, q, len(ours), 'OK' if not errs else '; '.join(errs)))
            bad += bool(errs)
    print('FAIL' if bad else 'ALL OK')
    return 1 if bad else 0


ZIGZAG = [0, 1, 8, 16, 9, 2, 3, 10, 17, 24, 32, 25, 18, 11, 4, 5, 12, 19, 26, 33, 40, 48, 41, 34,
          27, 20, 13, 6, 7, 14, 21, 28, 35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44,
          51, 58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63]

if __name__ == '__main__':
    sys.exit(main())
