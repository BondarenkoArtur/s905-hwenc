#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
# HW15: build the throttle candidate patches for the stock GXL encoder ucode.
#
#   mkthrottle.py BLOB [-d re/patches] [--only NAME]
#
# Stock throttle (RE2 2.1, THROTTLE2.md 1): the QDCT ISR parks the next
# QDCT_TOP_CONTROL value in HENC_SCRATCH_M (@1912); the main loop (@2574)
# calls @49, which writes it only when next_qdct_x <= vlc_x + 1, comparing x
# (VLC_MB_INFO[15:4]) only. Candidates edit the dis1.py --asm source of BLOB
# and are written as gxl-throttle-NAME.patch by fwpatch.py make.
import argparse, os, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dis1  # noqa: E402

ISR_OLD = ('        bset    r10, r10, #31                    ; @1911\n'
           '        mtsp    HENC_SCRATCH_M, r10              ; @1912\n')
ADD1 = '        addi    r1, r1, #1                       ; @51\n'
R7_I = '        movi    r7, #L1855                       ; @416\n'
R7_P = '        movi    r7, #L1855                       ; @796\n'


def fast_path(n, i_only=False):
    """QDCT ISR applies the command itself when next_x <= vlc_x + n, else defers to @49 as stock."""
    s = ISR_OLD.splitlines(True)[0]
    if i_only:
        s += ('        beq     r21, #0, Lthr_go                 ; hw15: P picture (r21=0): no throttle\n'
              '        nop\n')
    s += ('        ext     r8, r10, 8, 12                   ; hw15: next QDCT mb x (as @49)\n'
          '        mfsp    r9, VLC_MB_INFO\n'
          '        ext     r9, r9, 4, 12                    ; hw15: VLC mb x (as @50)\n'
          '        addi    r9, r9, #%d                       ; hw15: allowed lead (stock @51: 1)\n' % n +
          '        bgt     r8, r9, Lthr_defer               ; hw15: too far ahead: defer, as stock\n'
          '        nop\n'
          'Lthr_go:\n'
          '        mtsp    QDCT_TOP_CONTROL, r10            ; hw15: apply now from the ISR\n'
          '        jmp     L1913\n'
          '        nop\n'
          'Lthr_defer:\n'
          '        mtsp    HENC_SCRATCH_M, r10              ; @1912\n')
    return s


def edit(src, old, new):
    if src.count(old) != 1:
        sys.exit('mkthrottle.py: expected exactly one match for %r' % old.strip())
    return src.replace(old, new)


def candidates(src):
    c = {}
    c['none'] = (edit(src, ISR_OLD, ISR_OLD.replace(
        'mtsp    HENC_SCRATCH_M, r10              ; @1912',
        'mtsp    QDCT_TOP_CONTROL, r10            ; @1912 hw15: no throttle (as ucode A)')),
        ['Diagnostic: no QDCT/VLC throttle. The QDCT ISR writes QDCT_TOP_CONTROL directly, as ucode A does;',
         'HENC_SCRATCH_M is never set, so the main-loop apply (@49) is dead. One word changed (@1912).'])
    c['fast1'] = (edit(src, ISR_OLD, fast_path(1)),
                  ['Throttle invariant unchanged (next QDCT x <= VLC x + 1 at the moment QDCT_TOP_CONTROL is written),',
                   'but the QDCT ISR applies the command itself when the test already passes; otherwise it defers',
                   'to the main loop exactly as stock. Uses r8/r9, the ISR scratch registers. 9 inserted words.'])
    for n in (2, 4):
        e = edit(src, ISR_OLD, fast_path(n))
        e = edit(e, ADD1, ADD1.replace('#1  ', '#%d  ' % n).replace('; @51', '; @51 hw15: lead %d' % n))
        c['lead%d' % n] = (e, ['QDCT may run up to %d MBs ahead of VLC within a row (stock: 1). Fast path as fast1, and' % n,
                               'the main-loop apply (@51) uses the same lead.'])
    e = edit(src, ISR_OLD, fast_path(1, i_only=True))
    e = edit(e, R7_I, R7_I + '        movi    r21, #1                          ; hw15: IDR picture: throttle on\n')
    e = edit(e, R7_P, R7_P + '        movi    r21, #0                          ; hw15: P picture: throttle off\n')
    c['ionly'] = (e, ['Throttle on IDR pictures only (stock invariant, fast path as fast1). P pictures apply the QDCT',
                      'command straight from the ISR, as ucode A. r21 (unused in stock) = 1 at IDR start @416, 0 at P start @796.'])
    return c


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('blob')
    ap.add_argument('-d', '--dir', default=os.path.join(HERE, '..', 'patches'))
    ap.add_argument('--only')
    a = ap.parse_args()
    src = dis1.asm_source(a.blob)
    tmp = tempfile.mkdtemp(dir=os.environ.get('TMPDIR'))
    for name, (text, desc) in candidates(src).items():
        if a.only and name != a.only: continue
        s = os.path.join(tmp, name + '.s')
        open(s, 'w').write(text)
        cmd = [sys.executable, os.path.join(HERE, 'fwpatch.py'), 'make', a.blob, s,
               '-o', os.path.join(a.dir, 'gxl-throttle-%s.patch' % name)]
        for d in ['HW15 ' + desc[0]] + desc[1:]: cmd += ['--desc', d]
        subprocess.run(cmd, check=True)


if __name__ == '__main__':
    main()
