#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
# Build a GXL ucode CBR buffer (0xa00 bytes) that turns ON the ucode's MB-level rate control.
# Layout and semantics from the static RE in RE2-REPORT.md section 3 and Amlogic libvpcodec
# Fill_CBR_Table / Prepare_CBR_BitsTable. Output is in host byte order AFTER the
# ConvertTable2Risc u16x4 reversal, i.e. ready to memcpy into the cbr_info buffer.
#
#   table t (t=0..15) at t*128: 3 x 32 QP bytes (I4, I16, inter), QP = clamp(qp + (t - start) + off[i])
#                               six u16 costs (I4, I16, ME, FZ_I4, FZ_I16, FZ_ME), 0x55aa, 0xaa55, 16 zero bytes
#   0x800: 256 u16 region targets, bytes-per-MB * 256 (8.8 fixed point), row-major
#
# usage: mkcbr.py out.bin --qp 30 --kbps 6000 --fps 30 --w 1920 --h 1080 [--region 6x6] [--flat]
import argparse, struct

COSTS = (0x655, 0x560, 0x520, 0x675, 0x570, 0x530)   # vendor defaults (encoder.c / gxvenclib_fast.cpp)

def convert_table_2_risc(buf):
    # vendor ConvertTable2Risc: reverse every group of four u16
    out = bytearray(buf)
    for g in range(0, len(buf), 8):
        u = struct.unpack_from('<4H', buf, g)
        struct.pack_into('<4H', out, g, *u[::-1])
    return bytes(out)

def build(qp, start, tgt_bytes_per_mb, n_regions, flat):
    b = bytearray(0xa00)
    for t in range(16):
        q = qp if flat else qp + (t - start)
        q = max(0, min(51, q))
        base = t * 128
        b[base:base + 96] = bytes([q]) * 96
        struct.pack_into('<8H', b, base + 96, *COSTS, 0x55aa, 0xaa55)
    v = max(0, min(0xffff, int(round(tgt_bytes_per_mb * 256))))
    for r in range(256):
        struct.pack_into('<H', b, 0x800 + 2 * r, v if r < n_regions else 0xffff)
    return convert_table_2_risc(bytes(b))

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('out'); ap.add_argument('--qp', type=int, required=True)
    ap.add_argument('--kbps', type=float, required=True); ap.add_argument('--fps', type=float, default=30)
    ap.add_argument('--w', type=int, required=True); ap.add_argument('--h', type=int, required=True)
    ap.add_argument('--region', default='6x6', help='region WxH in MBs (keep W==H, see report: J halves are swapped)')
    ap.add_argument('--start', type=int, default=8); ap.add_argument('--long-th', type=int, default=4)
    ap.add_argument('--long-mb', type=int, default=2); ap.add_argument('--short-shift', type=int, default=12)
    ap.add_argument('--flat', action='store_true', help='all tables at --qp (RC moves but QP cannot change)')
    a = ap.parse_args()
    mbw, mbh = (a.w + 15) // 16, (a.h + 15) // 16
    rw, rh = (int(x) for x in a.region.split('x'))
    cols, rows = -(-mbw // rw), -(-mbh // rh)
    if cols * rows > 256:
        raise SystemExit('too many regions (%d > 256): use bigger regions' % (cols * rows))
    tgt = a.kbps * 1000 / 8 / a.fps / (mbw * mbh)
    open(a.out, 'wb').write(build(a.qp, a.start, tgt, cols * rows, a.flat))
    # ucode reads J low16 as region WIDTH and J high16 as region HEIGHT (vendor names are swapped)
    print('MBs %dx%d, regions %dx%d (%d), target %.2f B/MB' % (mbw, mbh, cols, rows, cols * rows, tgt))
    print('H264_ENC_CBR_CTL (SCRATCH_G)         = 0x%08x' % ((a.start << 28) | (a.short_shift << 24) | (a.long_mb << 16) | a.long_th))
    print('H264_ENC_CBR_REGION_SIZE (SCRATCH_J) = 0x%08x  (high=region h, low=region w)' % ((rh << 16) | rw))

if __name__ == '__main__':
    main()
