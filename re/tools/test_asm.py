#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
# Tests for asm.py / dis1.py --asm. Run: python3 re/tools/test_asm.py [firmware_dir]
# Exit status 0 = all passed. Needs the stock blobs (not shipped): default dir
# firmware/ at the top of the repo (firmware/fetch-and-verify.py --all fills it),
# or pass another directory.
import os, re, struct, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import asm, dis1  # noqa: E402

FW = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'firmware')
BLOBS = ['h264_enc_mc_gxl.bin', 'h264_enc_mc_gx.bin', 'h264_enc_mc_gxtv.bin', 'h264_enc_mc_txl.bin',
         'ce_gxl_h264_enc_edc596f8.bin', 'ce_txl_h264_enc_cavlc_47f66437.bin']
GXL = os.path.join(FW, BLOBS[0])
fails = []


def check(ok, what):
    print('%s  %s' % ('PASS' if ok else 'FAIL', what))
    if not ok: fails.append(what)


def assemble(text):
    a = asm.Assembler()
    data, words = a.assemble(text)
    return data, a


def strip(w):
    w = list(w)
    while w and w[-1] == 0: w.pop()
    return w


def words_of(data):
    return list(struct.unpack('<%dI' % (len(data) // 4), data))


def expect_error(text, what):
    try:
        assemble(text)
    except asm.AsmError as e:
        check(True, '%s -> error: %s' % (what, e)); return
    check(False, '%s -> no error' % what)


def expect_warning(text, pat, what):
    try:
        _, a = assemble(text)
    except asm.AsmError as e:
        check(False, '%s -> error %s' % (what, e)); return
    hit = [w for w in a.warnings if re.search(pat, w)]
    check(bool(hit), '%s -> warning: %s' % (what, hit[0] if hit else a.warnings))


def insert_after(src, orig, line):
    """Insert a source line after the line carrying '; @orig'."""
    out, done = [], False
    for l in src.splitlines():
        out.append(l)
        if re.search(r'; @%d\b' % orig, l) and not done:
            out.append(line); done = True
    assert done, orig
    return '\n'.join(out) + '\n'


def reloc_check(stock, new, at, name, ins=None, label_first=False, changed=()):
    """Every word of the stock blob must reappear at its new index with control-flow
    targets and jmpr continuation addresses remapped; nothing else may change.
    ins: {original index: number of words inserted in front of it} (default {at: 1}).
    label_first: the label stays in front of the inserted words (branches to it now
    reach the new code), else the inserted words come before the label.
    changed: original indices that the edit replaced on purpose (skipped)."""
    ins = ins or {at: 1}
    mp = lambda i: i + sum(n for p, n in ins.items() if i >= p)
    mpt = (lambda t: t + sum(n for p, n in ins.items() if t > p)) if label_first else mp
    w0, w1 = dis1.load(stock), words_of(new)
    bad, moved_enc, same_enc, movis = [], 0, 0, 0
    regs, ind = dis1.indirect_targets(w0)
    for i, x in enumerate(w0):
        if i in changed: continue
        j = mp(i)
        y = w1[j]
        m0, o0, t0, _ = dis1.decode(x, i)
        m1, o1, t1, _ = dis1.decode(y, j)
        if t0 is not None:
            o0m = re.sub(r'L(\d+)', lambda g: 'L%d' % mpt(int(g.group(1))), o0)
            if (m0, o0m) != (m1, o1) or t1 != mpt(t0): bad.append((i, o0, o1))
            if x == y: same_enc += 1
            else: moved_enc += 1
        elif (x >> 22) & 63 == 26 and (x & 63) in regs and ((x >> 6) & 0xffff) in ind:
            movis += 1
            if (y >> 6) & 0xffff != mpt((x >> 6) & 0xffff) or (y & 63) != (x & 63): bad.append((i, o0, o1))
        elif x != y:
            bad.append((i, o0, o1))
    n_ins = sum(ins.values())
    check(not bad and len(strip(w1)) == len(w0) + n_ins,
          '%s: %d words inserted at %s, %d branch/call words re-encoded, %d unchanged, '
          '%d jmpr-address movi remapped, %d other words identical%s'
          % (name, n_ins, sorted(ins), moved_enc, same_enc, movis,
             len(w0) - moved_enc - same_enc - movis - len(changed), '' if not bad else '; MISMATCH %s' % bad[:5]))
    return w1


def main():
    # 1. byte-identical round trip, --asm source and plain listing
    for b in BLOBS:
        p = os.path.join(FW, b)
        if not os.path.exists(p):
            check(False, '%s missing' % p); continue
        stock = open(p, 'rb').read()
        data, a = assemble(dis1.asm_source(p))
        check(data == stock and not a.warnings,
              'round trip %s: %d bytes identical, %d warnings' % (b, len(stock), len(a.warnings)))
        import io, contextlib
        buf = io.StringIO()
        sys.argv_save = sys.argv; sys.argv = ['dis1.py', p]
        with contextlib.redirect_stdout(buf): dis1.main()
        sys.argv = sys.argv_save
        ldata, _ = assemble(buf.getvalue())
        check(stock[:len(ldata)] == ldata and not stock[len(ldata):].strip(b'\0'),
              'listing (dis1.py plain output) of %s assembles to the same words' % b)

    src = dis1.asm_source(GXL)
    stock = open(GXL, 'rb').read()

    # 2. no-op edits give an identical file
    e = src.replace('\n        ', '\n\t', 50)                                  # tabs for spaces
    e = e.replace('L1007', 'isr_mb_done')                                       # rename a label everywhere
    e = e.replace('LMEM[0x0f0=cbr_cost_i4]', 'LMEM[cbr_cost_i4]')               # LMEM by name
    e = e.replace('mtsp    MCPU_INTR_MSK, r0', 'mtsp HCODEC_MCPU_INTR_MSK,r0')   # prefix, no spaces
    e = e.replace('movi    r1, #0x0400', 'movi r1, #1024   ; decimal')
    e = insert_after(e, 100, '; a comment line\n\n   ; and another')
    d, a = assemble(e)
    check(d == stock and not a.warnings, 'no-op edits (tabs, label rename, LMEM by name, HCODEC_ prefix, '
          'decimal immediate, comments, blank lines) give an identical file')

    # 3. relocation: one NOP before L42 (after the vector table) and one mid-program
    d, a = assemble(insert_after(src, 41, '        nop'))
    reloc_check(GXL, d, 42, 'reloc early')
    check(len(d) == len(stock), 'reloc early: .size keeps the file at %d bytes' % len(stock))
    # mid-program: pick a word that is not a delay slot, inside isr_mb_done_P's range
    at = 1400
    w0 = dis1.load(GXL)
    while dis1.decode(w0[at - 1], at - 1)[3] in ('cbr', 'jmp', 'call', 'jmpr', 'ret'): at += 1
    d, a = assemble(insert_after(src, at - 1, '        nop'))
    reloc_check(GXL, d, at, 'reloc mid')
    check(not a.warnings, 'reloc mid: no warnings (%s)' % a.warnings)
    # the early insertion makes a NOP in front of L42 unreachable but changes no delay slot
    d2, a2 = assemble(insert_after(src, 41, '        nop'))
    check(not a2.warnings, 'reloc early: no warnings (%s)' % a2.warnings)

    # 4. diagnostics
    expect_warning(insert_after(src, 40, '        jmp     L42'), r'jmp in the delay slot of ret',
                   'jmp placed in the delay slot of ret')
    expect_warning(insert_after(src, 135, '        nop'), r'delay slot of call at word 135',
                   'NOP inserted between call@135 and its delay slot')
    expect_warning(src.replace('        .size   10520', '        .org    4096\n        movi    r0, #1\n'),
                   r'past the 4096-word', 'code at word 4096')
    expect_warning(insert_after(src, 2604, '        .word   0x1400000'), r'unknown opcode 5', '.word with opcode 5')
    expect_error(insert_after(src, 0, '        nop\n' * 20), '20 words inserted before .org 32')
    big = insert_after(src, 866, '        nop\n' * 40)          # inside the 864-875 loop: imm-form branch
    expect_error(big, '40 NOPs inside the 864-875 loop (6-bit branch offset)')
    expect_error(src.replace('call    L42', 'call    Lnowhere'), 'undefined label')
    expect_error(src.replace('movi    r1, #0x0400', 'movi    r1, #0x10000'), 'imm16 out of range')
    expect_error(src.replace('mtsp    MCPU_INTR_MSK, r0', 'mtsp    NO_SUCH_REG, r0'), 'unknown SPR')

    # 5. example patches: apply with the sha256 checks, then check the words statically
    import subprocess, tempfile
    P = os.path.join(HERE, '..', 'patches')
    tmp = tempfile.mkdtemp(dir=os.environ.get('TMPDIR'))

    def apply(blob, patches, expect=None):
        out = os.path.join(tmp, 'out.bin')
        cmd = [sys.executable, os.path.join(HERE, 'fwpatch.py'), 'apply', blob] + \
              [os.path.join(P, p) for p in patches] + ['-o', out] + (['--expect', expect] if expect else [])
        r = subprocess.run(cmd, capture_output=True, text=True)
        return r, (words_of(open(out, 'rb').read()) if r.returncode == 0 else None)

    w0 = words_of(stock)
    diffw = lambda w1: {i: (w0[i], w1[i]) for i in range(len(w0)) if w0[i] != w1[i]}
    r, w1 = apply(GXL, ['gxl-level42.patch'])
    check(r.returncode == 0 and diffw(w1) == {133: (0x6a0a008, 0x6a0a808)},
          'gxl-level42: sha256 checked, only word 133 changes 0x6a0a008 -> 0x6a0a808 (%s)' % r.stdout.strip())
    r, w1 = apply(GXL, ['gxl-mesub-refmv4.patch'])
    check(r.returncode == 0 and diffw(w1) == {637: (0x6800089, 0x6800109)},
          'gxl-mesub-refmv4: only word 637 changes 0x6800089 -> 0x6800109')
    mesub = [627, 639, 647, 655, 663, 673, 685]
    r, w1 = apply(GXL, ['gxl-mesub-host.patch'])
    d = diffw(w1) if w1 else {}
    check(r.returncode == 0 and sorted(d) == mesub and all(v[1] == 0 and dis1.decode(v[0], 0)[0] == 'mtsp'
                                                          for v in d.values()),
          'gxl-mesub-host: exactly the 7 mtsp ME_SUB_* words (%s) become nop' % mesub)
    r, w1 = apply(GXL, ['gxl-heartbeat.patch'])
    hb = {1007: 3, 1852: 3, 2598: 2}
    if r.returncode == 0:
        reloc_check(GXL, struct.pack('<%dI' % len(w1), *w1), None, 'gxl-heartbeat', ins=hb, label_first=True)
        txt = [' '.join(dis1.decode(w1[j], j)[:2]) for j in (1007, 1008, 1009, 1855, 1856, 1857, 2604, 2605)]
        check(txt == ['mfsp r4, HENC_SCRATCH_2', 'addi r4, r4, #1', 'mtsp HENC_SCRATCH_2, r4',
                      'mfsp r3, HENC_SCRATCH_N', 'addi r3, r3, #1', 'mtsp HENC_SCRATCH_N, r3',
                      'mtspi HENC_SCRATCH_2, #0x00', 'mtspi HENC_SCRATCH_N, #0x00'],
              'gxl-heartbeat: inserted words disassemble as written (%s)' % txt)
        check(w1[34] == w0[34] and dis1.decode(w1[34], 34)[2] == 1007 and dis1.decode(w1[38], 38)[2] == 1855,
              'gxl-heartbeat: vector 34 reaches 1007 = the VLC counter; vector 38 reaches 1855 = the QDCT counter (L1852 moved +3)')
    else:
        check(False, 'gxl-heartbeat apply: %s' % r.stderr)
    r, w1 = apply(GXL, ['gxl-level42.patch', 'gxl-mesub-host.patch', 'gxl-heartbeat.patch'])
    if r.returncode == 0:
        reloc_check(GXL, struct.pack('<%dI' % len(w1), *w1), None, 'stacked level42+mesub-host+heartbeat',
                    ins=hb, label_first=True, changed=[133] + mesub)
        check(w1[133] == 0x6a0a808 and all(w1[i] == 0 for i in mesub), 'stacked: level and ME_SUB edits present')
    else:
        check(False, 'stacked apply: %s' % r.stderr)
    r, _ = apply(os.path.join(FW, 'h264_enc_mc_gxtv.bin'), ['gxl-level42.patch'])
    check(r.returncode != 0 and 'patch wants' in r.stderr, 'GXL patch on the GXTV blob is refused: %s' % r.stderr.strip())
    r, _ = apply(GXL, ['gxl-level42.patch'], expect='0' * 64)
    check(r.returncode != 0 and 'expected' in r.stderr, 'wrong --expect is refused')
    r, _ = apply(GXL, ['gxl-mesub-refmv4.patch', 'gxl-mesub-host.patch'])
    check(r.returncode != 0 and 'does not match' in r.stderr,
          'overlapping hunks (refmv4 then mesub-host) are refused, not fuzzed: %s' % r.stderr.strip())

    print('\n%d failures' % len(fails))
    sys.exit(1 if fails else 0)


if __name__ == '__main__':
    main()
