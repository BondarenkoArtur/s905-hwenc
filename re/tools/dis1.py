#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
# AMRISC (Amlogic HCODEC MCPU) disassembler, second pass (RE2-REPORT.md).
# Builds on cyrozap/amlogic-video-codec-re (0BSD) and re/tools/dis0.py.
#
# Encoding (28-bit words, LE):  op = [27:22]
#   R  = register fields: D=[5:0]  B=[11:6]  A=[17:12]
#   reg ALU (op8..15):   rA = rD <op> rB
#   imm ALU (op16..23):  rB = rD <op> #imm10[21:12]
#   cond branch (40..47): bit21=1: rD ? #imm8[13:6], off=sx6[19:14]
#                         bit21=0: rD ? rB,        off=sx8[19:12]
#   jmp/call (48/49): off=sx13[18:6]      (1 delay slot, always executed)
#   cond branch delay slot: the next word always executes, except that a
#   jump/call/ret in it is cancelled when the branch is taken (RE2-REPORT.md inference).
# Confidence of each mnemonic is in MNEM_CONF; see RE2-REPORT.md section 1.
import struct, sys, os, collections, hashlib

HERE = os.path.dirname(os.path.abspath(__file__))
SPR = {}
for l in open(os.path.join(HERE, '..', 'hcodec_regmap.txt')):
    a, n = l.split()
    SPR[int(a, 16)] = n[7:] if n.startswith('HCODEC_') else n

# LMEM word map (16-bit words) built in RE2-REPORT.md from ucode dataflow; see report section 4.
LMEM = {
    0x000: 'intr_msk_save', 0x001: 'qp_picture', 0x004: 'log2_max_poc_lsb', 0x005: 'log2_max_frame_num',
    0x006: 'frame_num', 0x007: 'idr_pic_id', 0x008: 'poc_lsb', 0x00a: 'top_dma_begin', 0x00b: 'top_dma_end',
    0x00c: 'pic_w_mbs_m1', 0x00d: 'pic_h_mbs_m1', 0x00e: 'anc0_buffer_id', 0x00f: 'enc_header_ready',
    0x011: 'fixed_slice_cfg', 0x012: 'slice_mb_left', 0x014: 'ie_me_mode', 0x015: 'top_intra_cnt',
    0x026: 'cbr_bits_acc', 0x027: 'cbr_bits_acc2', 0x028: 'cbr_tbl_saved', 0x029: 'cbr_short_shift',
    0x02a: 'cbr_long_mb_num', 0x02b: 'cbr_long_th', 0x02c: 'cbr_tbl_id',
    0x034: 'cbr_mbsize0', 0x035: 'mb_done_flag', 0x036: 'pic_active',
}
for k in range(0x0c0, 0x0f0): LMEM.setdefault(k, 'cbr_qp[%d]' % (k - 0x0c0))
for k, n in zip(range(0x0f0, 0x0f8), ['cbr_cost_i4', 'cbr_cost_i16', 'cbr_cost_me', 'cbr_fz_i4',
                                       'cbr_fz_i16', 'cbr_fz_me', 'cbr_mark_55aa', 'cbr_mark_aa55']):
    LMEM[k] = n

LMEM.update({0x002: 'qdct_mb_x', 0x003: 'qdct_mb_y', 0x009: 'picture_type', 0x010: 'qdct_slice_mb_cnt',
             0x013: 'mbs_left_in_row', 0x016: 'deferred_me_status', 0x020: 'dump_wptr', 0x021: 'last_mb_bits',
             0x022: 'lmem_022', 0x023: 'sad_fifo_idx', 0x024: 'cbr_last_dir', 0x025: 'cbr_last_mb_bytes',
             0x02d: 'cbr_reg_col', 0x02e: 'cbr_reg_rowbase', 0x02f: 'cbr_reg_x_in', 0x030: 'cbr_reg_y_in',
             0x031: 'cbr_reg_w', 0x032: 'cbr_reg_h', 0x033: 'cbr_mb_x'})
LMEM[0x026] = 'cbr_mb_bytes_delta'; LMEM[0x027] = 'cbr_dev_s16'; LMEM[0x028] = 'cbr_holdoff'
LMEM[0x034] = 'cbr_region_target'
for k in range(0x100, 0x200): LMEM.setdefault(k, 'cbr_region_tgt[%d]' % (k - 0x100))

# Function / entry names (RE2-REPORT.md). Value: short description printed as a banner.
FUNCS = {
    0: 'reset: r1=0x400 rpt clear LMEM?, then boot calls 42/1936/83, mask=0xfff1, ei, jmp main_loop',
    32: 'vector bit0 VB_FULL -> isr_vb_full', 34: 'vector bit1 VLC MB done -> isr_mb_done (delay: r8=VLC_INT_CONTROL)',
    36: 'vector bit2 (sw, MCPU_INTR_REQ=4) -> isr_cmd', 38: 'vector bit3 QDCT -> isr_qdct',
    40: 'isr_exit: ret + ei in delay slot', 42: 'init_vlc_state (boot)', 49: 'apply_deferred_qdct_top_ctl (from HENC_SCRATCH_M)',
    58: 'load_pic_params: HENC_SCRATCH_5..E -> LMEM', 83: 'empty function', 85: 'vlc_push_element_and_wait',
    90: 'isr_cmd: dispatch ENCODER_STATUS 1=SPS 2=PPS 3=IDR slice 4=P slice', 113: 'sps_writer',
    195: 'pps_writer', 269: 'calc_pic_dims (clears enc_header_ready)', 283: 'idr_picture_start (slice hdr, HW setup, r6=1045)',
    470: 'p_picture_start (HW setup incl. ME_SUB_* constants, slice hdr, r6=1389)', 845: 'isr_restore_mask_exit',
    849: 'se_to_ue (r8 = signed Exp-Golomb codeNum)', 857: 'init_top_info_I (LMEM 0x300 + DRAM assist+0x4000)',
    913: 'init_top_info_P', 1007: 'isr_mb_done: RC bookkeeping, MB bits, then jmpr r6',
    1045: 'mb_done_I (jmpr r6 target)', 1389: 'mb_done_P (jmpr r6 target)', 1672: 'save_top_info_P',
    1709: 'flush_top_info_P (DMA)', 1756: 'load_top_info_P', 1845: 'isr_vb_full: spin until VLC_VB_CONTROL[12:11]==0',
    1852: 'isr_qdct: Q_QUANT_CONTROL=1, jmpr r7', 1855: 'qdct_next_mb (jmpr r7 target)', 1936: 'boot_init_mc_port',
    1948: 'init_mc_dblk_geometry', 1983: 'dblk_reset', 1991: 'wait_mc_idle (bounded 4095)', 2006: 'wait_dblk_idle (bounded 4095)',
    2018: 'new_slice_header_I (multi-slice)', 2082: 'end_slice_P: flush MB_SKIP_RUN, trailing bits, new slice hdr',
    2144: 'write_slice_qp_delta', 2155: 'read_mvs (16x VLC_MV -> r35..r50)', 2177: 'dump_mvs_8x8',
    2253: 'rc_frame_init (CBR state, DMA region targets)', 2300: 'rc_long_step (cumulative deviation, +-1 table)',
    2343: 'rc_load_table r0 (DMA 128B CBR table, 24x QUANT_TABLE_DATA, 6 cost regs)', 2501: 'rc_short_step (per-MB byte delta)',
    2529: 'rc_region_walk (next region target -> LMEM 0x34)', 2569: 'main_loop (base level, polls ENCODER_STATUS)',
}

def sx(v, b): return v - (1 << b) if v & (1 << (b - 1)) else v
def spr(a): return SPR.get(a, 'spr_%03x' % a)
def lm(a): return 'LMEM[0x%03x%s]' % (a, ('=' + LMEM[a]) if a in LMEM else '')

RR = {8: 'add', 9: 'sub', 10: 'and', 11: 'or', 12: 'xor', 13: 'shl', 14: 'shr', 15: 'op15?'}
RI = {16: 'addi', 17: 'subi', 18: 'andi', 19: 'ori', 20: 'xori', 21: 'shli', 22: 'shri', 23: 'sari'}
CB = {40: 'bz?', 41: 'bne', 42: 'beq', 43: 'bgt', 44: 'ble', 45: 'bge', 46: 'blt', 47: 'bnz'}
CTRL = (48, 49, 50, 51)

def decode(x, i):
    """Return (mnemonic, operand text, branch target or None, kind)."""
    op = (x >> 22) & 63
    D, B, A = x & 63, (x >> 6) & 63, (x >> 12) & 63
    if x == 0: return 'nop', '', None, 'nop'
    if op == 1: return 'ei?', '', None, 'misc'
    if op == 2: return 'di?', '', None, 'misc'
    if op in RR: return RR[op], 'r%d, r%d, r%d' % (A, D, B), None, 'alu'
    if op in RI: return RI[op], 'r%d, r%d, #%d' % (B, D, (x >> 12) & 0x3ff), None, 'alu'
    if op == 24: return 'mtsp', '%s, r%d' % (spr((x >> 8) & 0xfff), D), None, 'spr'
    if op == 25: return 'mfsp', 'r%d, %s' % (D, spr((x >> 8) & 0xfff)), None, 'spr'
    if op == 26: return 'movi', 'r%d, #0x%04x' % (D, (x >> 6) & 0xffff), None, 'alu'
    if op == 27: return 'movhi', 'r%d, #0x%04x' % (D, (x >> 6) & 0xffff), None, 'alu'
    if op == 28:
        if (x >> 21) & 1: return 'ld', 'r%d, [MINDEX%d]+' % (D, B), None, 'mem'
        return 'ld', 'r%d, [r%d]' % (D, B), None, 'mem'
    if op == 29: return 'st', 'r%d, [r%d]' % (D, B), None, 'mem'
    if op == 30:
        return ('lds' if (x >> 20) & 1 else 'ld'), 'r%d, %s' % (D, lm((x >> 6) & 0xfff)), None, 'mem'
    if op == 31: return 'st', 'r%d, %s' % (D, lm((x >> 6) & 0xfff)), None, 'mem'
    if op == 32: return 'mtspi', '%s, #0x%02x' % (spr((x >> 8) & 0xfff), x & 0xff), None, 'spr'
    if op in (36, 37):
        pos, wid = (x >> 17) & 31, (x >> 12) & 31
        if op == 36: return 'ext', 'r%d, r%d, %d, %d' % (B, D, pos, wid or 32), None, 'alu'
        return 'ins', 'r%d[%d+:%d], r%d' % (B, pos, wid or 32, D), None, 'alu'
    if op == 38: return 'bset', 'r%d, r%d, #%d' % (A, D, B), None, 'alu'
    if op == 39: return 'bclr', 'r%d, r%d, #%d' % (A, D, B), None, 'alu'
    if op in CB:
        if (x >> 21) & 1:
            t = i + sx((x >> 14) & 0x3f, 6); src = '#%d' % ((x >> 6) & 0xff)
        else:
            t = i + sx((x >> 12) & 0xff, 8); src = 'r%d' % B
        return CB[op], 'r%d, %s, L%d' % (D, src, t), t, 'cbr'
    if op in (48, 49):
        t = i + sx((x >> 6) & 0x1fff, 13)
        return ('call' if op == 48 else 'jmp'), 'L%d' % t, t, op == 48 and 'call' or 'jmp'
    if op == 50: return 'jmpr', 'r%d' % D, None, 'jmpr'
    if op == 51: return 'ret', '', None, 'ret'
    if op == 52: return 'rpt?', 'r%d' % D, None, 'misc'
    if op == 56: return 'mul?', 'r%d, r%d' % (D, B), None, 'alu'
    if op == 60: return 'mfmul?', 'r%d' % B, None, 'alu'
    if op == 58: return 'mul2?', 'A=%d B=%d D=%d' % (A, B, D), None, 'alu'
    if op == 63: return 'getbits?', 'r%d, #%d' % (B, A), None, 'alu'   # decoder ucodes only
    if op == 62: return 'getexpg?', 'r%d' % B, None, 'alu'             # decoder ucodes only
    return 'op%d' % op, 'A=%d B=%d D=%d hi=%x' % (A, B, D, (x >> 18) & 15), None, 'unk'

def load(path):
    data = open(path, 'rb').read()
    w = list(struct.unpack('<%dI' % (len(data) // 4), data))
    while w and w[-1] == 0: w.pop()
    return w

def indirect_targets(w):
    # movi r6/r7 values that are later used by jmpr (continuation addresses)
    regs = set((x & 63) for x in w if (x >> 22) & 63 == 50)
    out = set()
    for i, x in enumerate(w):
        if (x >> 22) & 63 == 26 and (x & 63) in regs:
            v = (x >> 6) & 0xffff
            if v < len(w): out.add(v)
    return regs, out

def reach(w, entries):
    seen = set(); dly = set(); todo = list(entries)
    while todo:
        i = todo.pop()
        while 0 <= i < len(w) and i not in seen:
            seen.add(i)
            m, _, t, k = decode(w[i], i)
            if k == 'cbr':
                todo.append(t); i += 1; continue
            if k in ('jmp', 'call', 'jmpr', 'ret'):
                dly.add(i + 1)               # delay slot executes
                if k in ('jmp', 'call'): todo.append(t)
                if k == 'call': i += 2; continue
                break
            i += 1
    return seen | dly

GXL_SHA256 = '9a2a1e62a81fb60f9762f40d07e2e409546cb4e359d6dfec51d4686c2ff26684'
VECTORS = (32, 34, 36, 38)   # hardware entry points: reset 0, interrupt vectors 32 + 2*bit

def asm_source(path, like=None):
    """Assembler source (input format of re/tools/asm.py) for the blob at path.

    Differences from the listing: no address/hex columns, every branch, call and
    jmpr-continuation address is a label, the unreachable zero padding before the
    vector table becomes `.org 32`, vector slots are pinned with `.org`, and the
    file length is kept with `.size`. Each line ends with `; @N`, its original word
    index, which also keeps lines unique so source patches apply unambiguously.
    like: take the header name and banners from this blob instead (used to turn a
    patched binary into a diff against its stock source)."""
    data = open(path, 'rb').read()
    raw = list(struct.unpack('<%dI' % (len(data) // 4), data[:len(data) // 4 * 4]))
    w = load(path)
    regs, ind = indirect_targets(w)
    live = reach(w, [0, 32, 34, 36, 38, 40] + sorted(ind))
    end = max(len(w), max(i for i in live if i < len(raw)) + 1)
    labels = set(ind) | set(VECTORS)
    xref = collections.defaultdict(list)
    for i in range(end):
        m, _, t, k = decode(raw[i], i)
        if t is not None:
            labels.add(t); xref[t].append('%s@%d' % (m, i))
    import asm                             # lazy: asm imports this module
    A = asm.Assembler()
    A.labels = {'L%d' % t: t for t in labels}
    fallbacks = []
    pad = VECTORS[0]                       # drop unreachable zero words just before the vectors
    while pad > 0 and raw[pad - 1] == 0 and (pad - 1) not in live: pad -= 1
    # FUNCS/LMEM names were derived from the GXL blob; banners are only printed for it.
    ref = open(like, 'rb').read() if like else data
    banners = FUNCS if hashlib.sha256(ref).hexdigest() == GXL_SHA256 else {}
    # The header names the blob by sha256, not file name, so the text (and patch context)
    # does not depend on what the user called the file.
    out = ['; AMRISC source of blob sha256 %s (dis1.py --asm). Assemble with re/tools/asm.py.'
           % hashlib.sha256(ref).hexdigest()[:16],
           '; Labels L<n> are named after the ORIGINAL word index; "; @n" = original index.',
           '; Data layout: 28-bit words, little-endian, %d bytes.' % len(data)]
    for i in range(end):
        if pad <= i < VECTORS[0]: continue
        if i in VECTORS: out.append('        .org    %d' % i)
        if i in banners: out.append(";\n; ==== %d: %s" % (i, banners[i]))
        if i in labels:
            out.append('L%d:%s; <- %s' % (i, ' ' * max(1, 8 - len(str(i))),
                       ', '.join(xref[i][:6]) + (' ...' if len(xref[i]) > 6 else '') if xref[i] else 'entry'))
        x = raw[i]
        m, ops, t, k = decode(x, i)
        op = (x >> 22) & 63
        if k == 'unk':
            text = '.word   0x%07x' % x
        else:
            if op == 26 and (x & 63) in regs and ((x >> 6) & 0xffff) in ind:
                ops = 'r%d, #L%d' % (x & 63, (x >> 6) & 0xffff)     # code address for jmpr
            text = '%-7s %s' % (m, ops)
            # Safety net: a word whose bits the text does not fully describe keeps them
            # as '| 0xN' (or becomes .word). None of the six GX-family encoder blobs need it.
            try:
                enc = A.encode(m, ops, i)
            except asm.AsmError:
                enc = None
            if enc != x:
                text = ('%s | 0x%x' % (text, x & ~enc)) if enc is not None and enc & ~x == 0 else '.word   0x%07x' % x
                fallbacks.append(i)
        out.append('        %-40s ; @%d%s' % (text.rstrip(), i, '' if i in live else ' (unreached)'))
    out.append('        .size   %d' % len(data))
    if fallbacks:
        sys.stderr.write('dis1.py --asm: %d words kept as raw bits: %s\n' % (len(fallbacks), fallbacks[:20]))
    return '\n'.join(out) + '\n'

def main():
    if len(sys.argv) > 1 and sys.argv[1] == '--asm':
        sys.stdout.write(asm_source(sys.argv[2])); return
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'firmware', 'h264_enc_mc_gxl.bin')
    w = load(path)
    regs, ind = indirect_targets(w)
    xref = collections.defaultdict(list)
    for i, x in enumerate(w):
        m, _, t, k = decode(x, i)
        if t is not None: xref[t].append('%s@%d' % (m, i))
    for t in ind: xref[t].append('jmpr-target')
    entries = [0, 32, 34, 36, 38, 40] + sorted(ind)
    live = reach(w, entries)
    print('; AMRISC listing (dis1.py). Entry points: reset 0, vectors 32/34/36/38, indirect %s' % sorted(ind))
    print('; "." in column 6 = not reached from any entry point (dead or data)')
    for i, x in enumerate(w):
        m, ops, t, k = decode(x, i)
        if i in FUNCS:
            print(';\n; ==== %d: %s' % (i, FUNCS[i]))
        if i in xref:
            print('L%d:%s; <- %s' % (i, ' ' * max(1, 8 - len(str(i))), ', '.join(xref[i][:8]) + (' ...' if len(xref[i]) > 8 else '')))
        print('%5d%s %07x   %-7s %s' % (i, ' ' if i in live else '.', x, m, ops))

if __name__ == '__main__':
    main()
