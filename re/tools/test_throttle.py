#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
# HW15: static tests of the gxl-throttle-*.patch candidates.
# Run: python3 re/tools/test_throttle.py [firmware_dir]   (exit 0 = all passed)
# Each patch must apply with its sha256 checks, move every stock word with its
# branch targets remapped (test_asm.reloc_check), and the inserted words must
# disassemble to the intended code with branch targets on the intended words.
import os, struct, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dis1  # noqa: E402
import test_asm as T  # noqa: E402  (reads sys.argv[1] as the firmware dir)

P = os.path.join(HERE, '..', 'patches')
tmp = tempfile.mkdtemp(dir=os.environ.get('TMPDIR'))


def apply(name):
    out = os.path.join(tmp, name + '.bin')
    r = subprocess.run([sys.executable, os.path.join(HERE, 'fwpatch.py'), 'apply', T.GXL,
                        os.path.join(P, 'gxl-throttle-%s.patch' % name), '-o', out],
                       capture_output=True, text=True)
    T.check(r.returncode == 0 and '(matches)' in r.stdout, '%s: applies, result sha256 matches (%s%s)'
            % (name, r.stdout.strip(), r.stderr.strip()))
    return open(out, 'rb').read() if r.returncode == 0 else None


def text(w, j):
    m, o, t, _ = dis1.decode(w[j], j)
    return ('%s %s' % (m, o)).strip(), t


def fast_words(lead, i_only):
    s = (['beq r21, #0', 'nop'] if i_only else []) + \
        ['ext r8, r10, 8, 12', 'mfsp r9, VLC_MB_INFO', 'ext r9, r9, 4, 12', 'addi r9, r9, #%d' % lead,
         'bgt r8, r9', 'nop', 'mtsp QDCT_TOP_CONTROL, r10', 'jmp', 'nop']
    return s


def check_fast(name, data, lead, i_only, ins):
    w0 = dis1.load(T.GXL)
    w1 = T.words_of(data)
    changed = [51] if lead != 1 else []
    T.reloc_check(T.GXL, data, None, name, ins=ins, changed=changed)
    mp = lambda i: i + sum(n for p, n in ins.items() if i >= p)
    base = mp(1912) - ins[1912]                   # first inserted word in the ISR
    want = fast_words(lead, i_only)
    got = [text(w1, base + k) for k in range(len(want))]
    ok = all(g[0].startswith(x) for g, x in zip(got, want))
    T.check(ok, '%s: ISR inserted words read %s' % (name, [g[0] for g in got]))
    tg = {g[0].split()[0] + str(k): g[1] for k, g in enumerate(got) if g[1] is not None}
    k_bgt = want.index('bgt r8, r9'); k_go = want.index('mtsp QDCT_TOP_CONTROL, r10'); k_jmp = k_go + 1
    T.check(got[k_bgt][1] == mp(1912) and text(w1, mp(1912))[0] == 'mtsp HENC_SCRATCH_M, r10',
            '%s: bgt (too far ahead) reaches the stock defer word mtsp HENC_SCRATCH_M @%d' % (name, mp(1912)))
    T.check(got[k_jmp][1] == mp(1913) and text(w1, mp(1913))[0] == 'mfsp r8, QDCT_INT_STATUS',
            '%s: jmp after the apply reaches stock 1913 (bit-2 ME path) @%d' % (name, mp(1913)))
    if i_only:
        T.check(got[0][1] == base + k_go, '%s: beq r21 (P picture) reaches the apply word' % name)
        for p, v in ((415, 1), (795, 0)):
            T.check(text(w1, mp(p) + 2)[0] == 'movi r21, #0x%04x' % v,
                    '%s: r21=%d set after the r6/r7 setup of picture start @%d (%s)' % (name, v, p, text(w1, mp(p) + 2)[0]))
        uses = [j for j in range(len(dis1.load(T.GXL))) if ' r21' in ' ' + text(w0, j)[0].replace(',', ' ')]
        T.check(not uses, '%s: stock code never touches r21 (%s)' % (name, uses))
    T.check(text(w1, 51)[0] == 'addi r1, r1, #%d' % lead, '%s: main-loop apply @51 uses lead %d (%s)'
            % (name, lead, text(w1, 51)[0]))
    # nothing else uses r8/r9 between 1912 and the ISR's next write of r8 (1913 mfsp r8) / r9 (1918 ext r9)
    T.check(text(w0, 1913)[0].startswith('mfsp r8,') and text(w0, 1918)[0].startswith('ext r9,'),
            '%s: r8/r9 are dead after 1912 in stock (rewritten at 1913/1918 before any read)' % name)


def main():
    w0 = dis1.load(T.GXL)
    d = apply('none')
    if d:
        w1 = T.words_of(d)
        diff = [i for i in range(len(w0)) if w0[i] != w1[i]]
        T.check(diff == [1912] and text(w1, 1912)[0] == 'mtsp QDCT_TOP_CONTROL, r10' and
                text(w0, 1912)[0] == 'mtsp HENC_SCRATCH_M, r10',
                'none: only word 1912 changes, mtsp HENC_SCRATCH_M -> mtsp QDCT_TOP_CONTROL (%s)' % diff)
        writes = [j for j in range(len(w1)) if text(w1, j)[0].startswith(('mtsp HENC_SCRATCH_M', 'mtspi HENC_SCRATCH_M'))]
        T.check(all(text(w1, j)[0].startswith('mtspi HENC_SCRATCH_M, #0x00') for j in writes),
                'none: HENC_SCRATCH_M is only ever cleared, so the @49 apply is dead (%s)' % writes)
    for name, lead, i_only, ins in (('fast1', 1, False, {1912: 9}), ('lead2', 2, False, {1912: 9}),
                                    ('lead4', 4, False, {1912: 9}),
                                    ('ionly', 1, True, {417: 1, 797: 1, 1912: 11})):
        d = apply(name)
        if d: check_fast(name, d, lead, i_only, ins)
    print('\n%d failures' % len(T.fails))
    sys.exit(1 if T.fails else 0)


if __name__ == '__main__':
    main()
