#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
# Source-level ucode patches: a unified diff of the `dis1.py --asm` source of a
# stock blob, with a header that pins the input and output sha256.
#
#   fwpatch.py src   BLOB [-o OUT.s]                    write the editable source
#   fwpatch.py make  BLOB EDITED.s|PATCHED.bin -o P.patch --desc TEXT
#                                                       diff + assemble + write the header
#   fwpatch.py apply BLOB P.patch [P2.patch ...] -o OUT.bin [--expect SHA256]
#
# apply: check BLOB's sha256 against each patch's Base-sha256, disassemble,
# apply the hunks (exact context, no fuzz), assemble with warnings as errors,
# and check the result against Result-sha256 (one patch) or --expect (several).
import argparse, difflib, hashlib, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import asm, dis1  # noqa: E402

sha = lambda b: hashlib.sha256(b).hexdigest()


def die(msg):
    sys.exit('fwpatch.py: %s' % msg)


def used_words(data):
    """Index of the last non-zero word + 1."""
    w = [data[i:i + 4] for i in range(0, len(data), 4)]
    return max([i + 1 for i, x in enumerate(w) if x != b'\0\0\0\0'] or [0])


def read_patch(path):
    text = open(path).read()
    hdr = dict(re.findall(r'^# ([A-Za-z0-9-]+): (.*)$', text.split('\n---', 1)[0], re.M))
    hunks, cur = [], None
    for line in text.splitlines():
        m = re.match(r'@@ -(\d+)(?:,\d+)? \+\d+(?:,\d+)? @@', line)
        if m:
            cur = [int(m.group(1)), [], []]; hunks.append(cur); continue
        if cur is None or line.startswith(('---', '+++')): continue
        if line.startswith(' '): cur[1].append(line[1:]); cur[2].append(line[1:])
        elif line.startswith('-'): cur[1].append(line[1:])
        elif line.startswith('+'): cur[2].append(line[1:])
        elif line == '': cur[1].append(''); cur[2].append('')      # blank context line
        elif line.startswith('\\'): pass
    return hdr, hunks


def apply_hunks(lines, hunks, name):
    off = 0
    for start, old, new in hunks:
        want = start - 1 + off
        hits = [i for i in range(len(lines) - len(old) + 1) if lines[i:i + len(old)] == old]
        if not hits: die('%s: hunk at line %d does not match the source (wrong blob or dis1.py changed)' % (name, start))
        i = min(hits, key=lambda h: abs(h - want))
        lines[i:i + len(old)] = new
        off += len(new) - len(old) + (i - want)
    return lines


def assemble(text, what):
    a = asm.Assembler()
    try:
        data, _ = a.assemble(text)
    except asm.AsmError as e:
        die('%s: %s' % (what, e))
    if a.warnings:
        die('%s: assembler warnings:\n  %s' % (what, '\n  '.join(a.warnings)))
    return data


def cmd_src(a):
    s = dis1.asm_source(a.blob)
    (open(a.out, 'w') if a.out else sys.stdout).write(s)


def cmd_make(a):
    base = open(a.blob, 'rb').read()
    src = dis1.asm_source(a.blob)
    if a.edited.endswith('.bin'):            # a patched binary: diff its disassembly
        edited = dis1.asm_source(a.edited, like=a.blob)
    else:
        edited = open(a.edited).read()
    data = assemble(edited, a.edited)
    name = os.path.splitext(os.path.basename(a.blob))[0] + '.s'
    diff = ''.join(difflib.unified_diff(src.splitlines(True), edited.splitlines(True),
                                        'a/' + name, 'b/' + name, n=3))
    if not diff: die('no difference')
    hdr = ['# AMRISC source patch (apply with re/tools/fwpatch.py apply BLOB THIS.patch -o OUT.bin)',
           '# Base: %s' % os.path.basename(a.blob),
           '# Base-sha256: %s' % sha(base),
           '# Source-sha256: %s' % sha(src.encode()),
           '# Result-sha256: %s' % sha(data),
           '# Result-words-used: %d of %d' % (used_words(data), asm.IMEM_WORDS)]
    for d in a.desc or []: hdr.append('# Description: %s' % d)
    open(a.out, 'w').write('\n'.join(hdr) + '\n' + diff)
    print('%s: %d bytes, result sha256 %s' % (a.out, len(diff), sha(data)))


def cmd_apply(a):
    base = open(a.blob, 'rb').read()
    src = dis1.asm_source(a.blob)
    lines = src.split('\n')
    hdrs = []
    for p in a.patches:
        hdr, hunks = read_patch(p)
        hdrs.append(hdr)
        if hdr.get('Base-sha256') != sha(base):
            die('%s: blob sha256 %s, patch wants %s (%s)' % (p, sha(base), hdr.get('Base-sha256'), hdr.get('Base')))
        if hdr.get('Source-sha256') != sha(src.encode()):
            print('fwpatch.py: note: %s was made from a different dis1.py output; applying by context' % p,
                  file=sys.stderr)
        lines = apply_hunks(lines, hunks, p)
    text = '\n'.join(lines)
    data = assemble(text, 'patched source')
    want = a.expect or (hdrs[0].get('Result-sha256') if len(hdrs) == 1 else None)
    if want and sha(data) != want: die('result sha256 %s, expected %s' % (sha(data), want))
    open(a.out, 'wb').write(data)
    if a.source_out: open(a.source_out, 'w').write(text)
    print('%s: %d bytes, sha256 %s%s' % (a.out, len(data), sha(data), ' (matches)' if want else ' (no expected hash given)'))


def main():
    ap = argparse.ArgumentParser(description='AMRISC source patches')
    sp = ap.add_subparsers(dest='cmd', required=True)
    s = sp.add_parser('src'); s.add_argument('blob'); s.add_argument('-o', '--out')
    m = sp.add_parser('make'); m.add_argument('blob'); m.add_argument('edited')
    m.add_argument('-o', '--out', required=True); m.add_argument('--desc', action='append')
    p = sp.add_parser('apply'); p.add_argument('blob'); p.add_argument('patches', nargs='+')
    p.add_argument('-o', '--out', required=True); p.add_argument('--expect')
    p.add_argument('--source-out', help='also write the patched source here')
    a = ap.parse_args()
    {'src': cmd_src, 'make': cmd_make, 'apply': cmd_apply}[a.cmd](a)


if __name__ == '__main__':
    main()
