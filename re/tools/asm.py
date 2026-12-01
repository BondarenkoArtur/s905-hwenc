#!/usr/bin/env python3
# SPDX-License-Identifier: 0BSD
# AMRISC (Amlogic HCODEC MCPU) assembler (ASM-REPORT.md). Input: the source format that
# `dis1.py --asm` writes (also accepts the plain dis1.py listing). Output: a raw
# little-endian blob of 32-bit words (28 bits used), as loaded by amvenc.
#
# Syntax (one statement per line, ';' starts a comment):
#   Lname:                     label (any identifier followed by ':')
#   mnemonic operands [| 0xN]  instruction; '| 0xN' ORs extra raw bits in
#   .org N                     pad with zero words up to word N (error if past it)
#   .word 0xN                  raw word
#   .size N                    pad the output file with zero bytes to N bytes
# Operands: rN, #imm (decimal, 0x hex, negative, or a label for movi),
#   SPR names from hcodec_regmap.txt without HCODEC_ (or spr_XXX / 0xXXX),
#   LMEM[0xNNN], LMEM[0xNNN=name] or LMEM[name], [rB], [MINDEXn]+, labels.
# Encodings and the delay-slot rule: RE2-REPORT.md section 1 and dis1.py.
import argparse, hashlib, os, re, struct, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import dis1  # noqa: E402

IMEM_WORDS = 4096                     # HCODEC_IMEM_DMA_COUNT = 0x1000 (kmod/amvenc.c)
SPR_BY_NAME = {n: a for a, n in dis1.SPR.items()}
LMEM_BY_NAME = {n: a for a, n in dis1.LMEM.items()}
RR = {m: o for o, m in dis1.RR.items()}
RI = {m: o for o, m in dis1.RI.items()}
CB = {m.rstrip('?'): o for o, m in dis1.CB.items()}
KNOWN_OPS = set([0, 1, 2, 24, 25, 26, 27, 28, 29, 30, 31, 32, 36, 37, 38, 39, 48, 49, 50, 51, 52,
                 56, 58, 60, 62, 63]) | set(dis1.RR) | set(dis1.RI) | set(dis1.CB)
XFER = ('jmp', 'call', 'jmpr', 'ret')       # one delay slot, always executed
JMP_CC = 0x380000                           # bits 21:19 = 111 on every jmp/jmpr in all blobs


class AsmError(Exception):
    pass


def num(s):
    s = s.strip()
    return int(s, 0)


def reg(s):
    m = re.fullmatch(r'r(\d+)', s.strip())
    if not m or int(m.group(1)) > 63: raise AsmError('bad register %r' % s)
    return int(m.group(1))


def spr(s):
    s = s.strip()
    if s in SPR_BY_NAME: return SPR_BY_NAME[s]
    if s.startswith('HCODEC_') and s[7:] in SPR_BY_NAME: return SPR_BY_NAME[s[7:]]
    m = re.fullmatch(r'spr_([0-9a-fA-F]+)', s)
    if m: return int(m.group(1), 16)
    if re.fullmatch(r'0x[0-9a-fA-F]+', s): return int(s, 16)
    raise AsmError('unknown SPR %r' % s)


def lmem(s):
    m = re.fullmatch(r'LMEM\[(.*)\]', s.strip())
    if not m: raise AsmError('bad LMEM operand %r' % s)
    body = m.group(1)
    h = re.match(r'(0x[0-9a-fA-F]+)(=.*)?$', body)
    if h: a = int(h.group(1), 16)
    elif body in LMEM_BY_NAME: a = LMEM_BY_NAME[body]
    else: raise AsmError('unknown LMEM name %r' % body)
    if a > 0xfff: raise AsmError('LMEM address %#x > 0xfff' % a)
    return a


def split_ops(s):
    """Split operands on top-level commas."""
    out, depth, cur = [], 0, ''
    for ch in s:
        if ch == '[': depth += 1
        elif ch == ']': depth -= 1
        if ch == ',' and depth == 0:
            out.append(cur.strip()); cur = ''
        else:
            cur += ch
    if cur.strip(): out.append(cur.strip())
    return out


def field(v, bits, what, signed=False):
    lo, hi = (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if signed else (0, (1 << bits) - 1)
    if not lo <= v <= hi: raise AsmError('%s %d out of range %d..%d' % (what, v, lo, hi))
    return v & ((1 << bits) - 1)


class Assembler:
    def __init__(self):
        self.labels = {}
        self.warnings = []
        self.origins = []                   # per output word: original index from '; @N', or None

    def imm(self, s, bits, what, allow_neg=False):
        s = s.strip()
        if not s.startswith('#'): raise AsmError('expected #immediate, got %r' % s)
        s = s[1:]
        if s in self.labels: return self.labels[s]
        if re.fullmatch(r'[A-Za-z_]\w*', s): raise AsmError('undefined label %r' % s)
        v = num(s)
        if allow_neg and v < 0: v += 1 << bits
        return field(v, bits, what)

    def target(self, s):
        s = s.strip()
        if s not in self.labels: raise AsmError('undefined label %r' % s)
        return self.labels[s]

    def encode(self, m, ops, pc):
        m = m.rstrip('?')
        o = split_ops(ops)
        n = len(o)

        def need(k):
            if n != k: raise AsmError('%s takes %d operands, got %d' % (m, k, n))
        if m == 'nop': need(0); return 0
        if m == 'ei': need(0); return 1 << 22
        if m == 'di': need(0); return 2 << 22
        if m == 'ret': need(0); return 51 << 22
        if m in RR:
            need(3); return RR[m] << 22 | reg(o[0]) << 12 | reg(o[2]) << 6 | reg(o[1])
        if m in RI:
            need(3); return RI[m] << 22 | self.imm(o[2], 10, 'imm10') << 12 | reg(o[0]) << 6 | reg(o[1])
        if m == 'mtsp': need(2); return 24 << 22 | field(spr(o[0]), 12, 'spr') << 8 | reg(o[1])
        if m == 'mfsp': need(2); return 25 << 22 | field(spr(o[1]), 12, 'spr') << 8 | reg(o[0])
        if m in ('movi', 'movhi'):
            need(2)
            return (26 if m == 'movi' else 27) << 22 | self.imm(o[1], 16, 'imm16', True) << 6 | reg(o[0])
        if m == 'mtspi':
            need(2); return 32 << 22 | field(spr(o[0]), 12, 'spr') << 8 | self.imm(o[1], 8, 'imm8')
        if m in ('ld', 'lds', 'st'):
            need(2)
            d, src = reg(o[0]), o[1]
            if src.startswith('LMEM['):
                if m == 'st': return 31 << 22 | lmem(src) << 6 | d
                return 30 << 22 | (1 << 20 if m == 'lds' else 0) | lmem(src) << 6 | d
            mi = re.fullmatch(r'\[MINDEX(\d+)\]\+', src)
            if mi and m == 'ld': return 28 << 22 | 1 << 21 | field(int(mi.group(1)), 6, 'MINDEX') << 6 | d
            mr = re.fullmatch(r'\[(r\d+)\]', src)
            if mr and m != 'lds': return (28 if m == 'ld' else 29) << 22 | reg(mr.group(1)) << 6 | d
            raise AsmError('bad %s operand %r' % (m, src))
        if m == 'ext':
            need(4)
            wid = num(o[3])
            return (36 << 22 | field(num(o[2]), 5, 'pos') << 17 | field(0 if wid == 32 else wid, 5, 'width') << 12
                    | reg(o[0]) << 6 | reg(o[1]))
        if m == 'ins':
            need(2)
            mi = re.fullmatch(r'(r\d+)\[(\w+)\+:(\w+)\]', o[0])
            if not mi: raise AsmError('ins wants rB[pos+:width], rD')
            wid = num(mi.group(3))
            return (37 << 22 | field(num(mi.group(2)), 5, 'pos') << 17 | field(0 if wid == 32 else wid, 5, 'width') << 12
                    | reg(mi.group(1)) << 6 | reg(o[1]))
        if m in ('bset', 'bclr'):
            need(3)
            return (38 if m == 'bset' else 39) << 22 | reg(o[0]) << 12 | self.imm(o[2], 6, 'bit') << 6 | reg(o[1])
        if m in CB:
            need(3)
            off = self.target(o[2]) - pc
            if o[1].startswith('#'):
                return (CB[m] << 22 | 1 << 21 | field(off, 6, 'branch offset (imm form)', True) << 14
                        | self.imm(o[1], 8, 'imm8') << 6 | reg(o[0]))
            return CB[m] << 22 | field(off, 8, 'branch offset (reg form)', True) << 12 | reg(o[1]) << 6 | reg(o[0])
        if m in ('call', 'jmp'):
            need(1)
            off = field(self.target(o[0]) - pc, 13, 'call/jmp offset', True)
            return (48 << 22 | off << 6) if m == 'call' else (49 << 22 | JMP_CC | off << 6)
        if m == 'jmpr': need(1); return 50 << 22 | JMP_CC | reg(o[0])
        if m == 'rpt': need(1); return 52 << 22 | reg(o[0])
        if m == 'mul': need(2); return 56 << 22 | reg(o[1]) << 6 | reg(o[0])
        if m == 'mfmul': need(1); return 60 << 22 | reg(o[0]) << 6
        if m == 'getexpg': need(1); return 62 << 22 | reg(o[0]) << 6
        if m == 'getbits': need(2); return 63 << 22 | self.imm(o[1], 6, 'nbits') << 12 | reg(o[0]) << 6
        if m == 'mul2':
            f = dict(kv.split('=') for kv in ops.split())
            return 58 << 22 | int(f['A']) << 12 | int(f['B']) << 6 | int(f['D'])
        raise AsmError('unknown mnemonic %r' % m)

    def parse(self, text):
        """Return statements [(lineno, kind, a, b, orig_index)] and fill self.labels."""
        stmts, pc = [], 0
        for ln, line in enumerate(text.splitlines(), 1):
            orig = re.search(r';.*@(\d+)', line)
            orig = int(orig.group(1)) if orig else None
            line = line.split(';', 1)[0].rstrip()
            # Plain dis1.py listing: "  123  6800000   movi    r0, #0x0000" or "  18. 0000000   nop"
            lst = re.match(r'\s*(\d+)[ .]\s([0-9a-f]{7})\s+(.*)$', line)
            if lst:
                orig, line = int(lst.group(1)), '        ' + lst.group(3)
            while True:
                lab = re.match(r'\s*([A-Za-z_]\w*):(.*)$', line)
                if not lab: break
                name = lab.group(1)
                if name in self.labels: raise AsmError('line %d: duplicate label %s' % (ln, name))
                self.labels[name] = pc
                line = lab.group(2)
            s = line.strip()
            if not s: continue
            mn, _, ops = s.partition(' ')
            ops = ops.strip()
            if mn == '.org':
                n = num(ops)
                if n < pc: raise AsmError('line %d: .org %d but already at word %d' % (ln, n, pc))
                stmts.append((ln, 'org', n, None, None)); pc = n; continue
            if mn == '.size':
                stmts.append((ln, 'size', num(ops), None, None)); continue
            if mn == '.word':
                stmts.append((ln, 'word', num(ops), None, orig)); pc += 1; continue
            if mn.startswith('.'): raise AsmError('line %d: unknown directive %s' % (ln, mn))
            extra = 0
            if '|' in ops:
                ops, ex = ops.rsplit('|', 1); ops = ops.strip(); extra = num(ex)
            stmts.append((ln, 'insn', mn, (ops, extra), orig)); pc += 1
        return stmts

    def assemble(self, text):
        stmts = self.parse(text)
        words, size, prev = [], None, None      # prev = (mnemonic, orig, pc) of the previous word
        for ln, kind, a, b, orig in stmts:
            if kind == 'org':
                self.origins.extend([None] * (a - len(words)))
                words.extend([0] * (a - len(words))); prev = None; continue
            if kind == 'size':
                size = a; continue
            pc = len(words)
            try:
                if kind == 'word':
                    x, mn = a, None
                    if x >> 28: raise AsmError('.word %#x wider than 28 bits' % x)
                    if (x >> 22) & 63 not in KNOWN_OPS or (x >> 22) & 63 == 0 and x:
                        self.warnings.append('line %d: .word %#09x has unknown opcode %d' % (ln, x, (x >> 22) & 63))
                    mn = dis1.decode(x, pc)[0]
                else:
                    mn = a.rstrip('?')
                    x = self.encode(a, b[0], pc) | b[1]
            except (AsmError, ValueError, KeyError) as e:
                raise AsmError('line %d: %s' % (ln, e))
            if prev:
                pm, porig, ppc = prev
                if pm in XFER and mn in XFER:
                    self.warnings.append('line %d: %s in the delay slot of %s at word %d (undefined)' % (ln, mn, pm, ppc))
                if porig is not None and (pm in XFER or pm in CB) and orig != porig + 1:
                    self.warnings.append('line %d: delay slot of %s at word %d (orig @%d) is no longer orig @%d'
                                         % (ln, pm, ppc, porig, porig + 1))
            prev = (mn, orig, pc)
            words.append(x)
            self.origins.append(orig)
        nz = [i for i, x in enumerate(words) if x]
        if nz and nz[-1] >= IMEM_WORDS:
            self.warnings.append('code reaches word %d, past the %d-word instruction memory' % (nz[-1], IMEM_WORDS))
        data = struct.pack('<%dI' % len(words), *words)
        if size is not None:
            if len(data) > size: raise AsmError('.size %d but code is %d bytes' % (size, len(data)))
            data += b'\0' * (size - len(data))
        return data, words


def main():
    ap = argparse.ArgumentParser(description='AMRISC assembler')
    ap.add_argument('src'); ap.add_argument('-o', '--out', required=True)
    ap.add_argument('--map', help='write "word ADDR ORIG|-" and "label NAME ADDR" lines here (pcwhere.py --map)')
    ap.add_argument('--strict', action='store_true', help='exit 2 if there are warnings')
    args = ap.parse_args()
    a = Assembler()
    try:
        data, words = a.assemble(open(args.src).read())
    except AsmError as e:
        sys.exit('asm.py: %s: %s' % (args.src, e))
    for w in a.warnings: print('asm.py: warning: %s' % w, file=sys.stderr)
    open(args.out, 'wb').write(data)
    if args.map:
        with open(args.map, 'w') as f:
            for i, o in enumerate(a.origins): f.write('word %d %s\n' % (i, '-' if o is None else o))
            for n, v in sorted(a.labels.items(), key=lambda kv: kv[1]): f.write('label %s %d\n' % (n, v))
    nz = sum(1 for x in words if x)
    print('%s: %d words (%d non-zero, %d free of %d), %d bytes, sha256 %s'
          % (args.out, len(words), nz, IMEM_WORDS - len(words), IMEM_WORDS, len(data), hashlib.sha256(data).hexdigest()))
    if args.strict and a.warnings: sys.exit(2)


if __name__ == '__main__':
    main()
