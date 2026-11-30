#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Identify the RGB->YUV matrix of the encoder's input stage (HARDEN.md).

  rgbfit.py gen W H PREFIX       write PREFIX.rgb24, PREFIX.rgba (one frame of
                                 flat colour patches) and PREFIX.json
  rgbfit.py fit PREFIX.json DECODED.yuv [bpp]
                                 DECODED.yuv = the encoded frame decoded to raw
                                 yuv420p; bpp 3 (rgb24 input) or 4 (rgba).
                                 Prints a free affine fit Y,U,V = M * bytes + c
                                 and the best standard matrix/range/byte order.
  rgbfit.py selftest             synthetic check of fit (no files kept)

Pure Python (no numpy on the Mac). Patch interiors are averaged so the
encoder's quantisation noise mostly cancels.
"""
import itertools, json, os, random, sys, tempfile

STD = {'bt601': (0.299, 0.114), 'bt709': (0.2126, 0.0722), 'bt2020': (0.2627, 0.0593)}


def patches(w, h):
    s = 120 if w >= 1600 else 80 if w >= 1000 else 40
    rnd = random.Random(13)
    fixed = [(0, 0, 0), (255, 255, 255), (255, 0, 0), (0, 255, 0), (0, 0, 255),
             (255, 255, 0), (0, 255, 255), (255, 0, 255)] + [(v, v, v) for v in range(16, 255, 32)]
    out = []
    for py in range(h // s):
        for px in range(w // s):
            k = len(out)
            rgb = fixed[k] if k < len(fixed) else tuple(rnd.randrange(256) for _ in range(3))
            out.append({'x': px * s, 'y': py * s, 's': s, 'rgb': rgb, 'a': rnd.randrange(256)})
    return out


def gen(w, h, prefix):
    ps = patches(w, h)
    idx = [[None] * w for _ in range(h)]
    for i, p in enumerate(ps):
        for y in range(p['y'], p['y'] + p['s']):
            for x in range(p['x'], p['x'] + p['s']):
                idx[y][x] = i
    with open(prefix + '.rgb24', 'wb') as f3, open(prefix + '.rgba', 'wb') as f4:
        for y in range(h):
            r3, r4 = bytearray(), bytearray()
            for x in range(w):
                i = idx[y][x]
                rgb, a = (ps[i]['rgb'], ps[i]['a']) if i is not None else ((128, 128, 128), 255)
                r3 += bytes(rgb)
                r4 += bytes(rgb) + bytes([a])
            f3.write(r3)
            f4.write(r4)
    json.dump({'w': w, 'h': h, 'patches': ps}, open(prefix + '.json', 'w'))


def measure(meta, yuv):
    w, h = meta['w'], meta['h']
    d = open(yuv, 'rb').read()
    assert len(d) >= w * h * 3 // 2, 'short yuv'
    Y, U, V = d[:w * h], d[w * h:w * h * 5 // 4], d[w * h * 5 // 4:w * h * 3 // 2]
    res = []
    for p in meta['patches']:
        m = p['s'] // 5
        ys = [Y[y * w + x] for y in range(p['y'] + m, p['y'] + p['s'] - m)
              for x in range(p['x'] + m, p['x'] + p['s'] - m)]
        cy0, cx0, cs, cm = p['y'] // 2, p['x'] // 2, p['s'] // 2, p['s'] // 10
        us = [U[y * (w // 2) + x] for y in range(cy0 + cm, cy0 + cs - cm) for x in range(cx0 + cm, cx0 + cs - cm)]
        vs = [V[y * (w // 2) + x] for y in range(cy0 + cm, cy0 + cs - cm) for x in range(cx0 + cm, cx0 + cs - cm)]
        res.append((sum(ys) / len(ys), sum(us) / len(us), sum(vs) / len(vs)))
    return res


def lstsq(X, y):
    n = len(X[0])
    A = [[sum(r[i] * r[j] for r in X) for j in range(n)] + [sum(r[i] * t for r, t in zip(X, y))] for i in range(n)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(A[r][c]))
        A[c], A[p] = A[p], A[c]
        if abs(A[c][c]) < 1e-12:
            return None
        for r in range(n):
            if r != c:
                f = A[r][c] / A[c][c]
                A[r] = [a - f * b for a, b in zip(A[r], A[c])]
    return [A[i][n] / A[i][i] for i in range(n)]


def predict(rgb, kr, kb, full):
    r, g, b = (v / 255 for v in rgb)
    yp = kr * r + (1 - kr - kb) * g + kb * b
    u, v = (b - yp) / (2 * (1 - kb)), (r - yp) / (2 * (1 - kr))
    if full:
        return 255 * yp, 128 + 255 * u, 128 + 255 * v
    return 16 + 219 * yp, 128 + 224 * u, 128 + 224 * v


def fit(meta, meas, bpp):
    ps = meta['patches']
    mem = [list(p['rgb']) + ([p['a']] if bpp == 4 else []) for p in ps]
    out = {'free': {}, 'candidates': []}
    for ch, name in enumerate('YUV'):
        c = lstsq([b + [1] for b in mem], [m[ch] for m in meas])
        res = [m[ch] - sum(a * x for a, x in zip(c, b + [1])) for b, m in zip(mem, meas)]
        out['free'][name] = {'coef': [round(v, 4) for v in c],
                             'rms': round((sum(r * r for r in res) / len(res)) ** 0.5, 3)}
    for perm in itertools.permutations(range(bpp), 3):
        for std, (kr, kb) in STD.items():
            for full in (0, 1):
                e = []
                for b, m in zip(mem, meas):
                    pr = predict([b[perm[0]], b[perm[1]], b[perm[2]]], kr, kb, full)
                    e += [(pr[i] - m[i]) ** 2 for i in range(3)]
                lab = ['X'] * bpp       # memory byte order, X = ignored byte
                for col, i in zip('RGB', perm):
                    lab[i] = col
                order = ''.join(lab)
                out['candidates'].append((round((sum(e) / len(e)) ** 0.5, 3), std,
                                          'full' if full else 'limited', order))
    out['candidates'].sort()
    return out


def report(o):
    for k, v in o['free'].items():
        print('free fit %s = %s  (coef per input byte in memory order, then offset)  rms %.3f'
              % (k, v['coef'], v['rms']))
    print('best standard fits (rms over Y,U,V of all patches; byte order in memory, X = unused):')
    for c in o['candidates'][:6]:
        print('  rms %7.3f  %-7s %-7s %s' % c)


def selftest():
    d = tempfile.mkdtemp()
    meta = {'w': 640, 'h': 360, 'patches': patches(640, 360)}
    rnd = random.Random(5)
    w, h = meta['w'], meta['h']
    Y, U, V = bytearray([128] * (w * h)), bytearray([128] * (w * h // 4)), bytearray([128] * (w * h // 4))
    for p in meta['patches']:
        r, g, b = p['rgb']
        yy, uu, vv = predict((b, g, r), *STD['bt709'], 0)   # hardware reads B,G,R (synthetic)
        for y in range(p['y'], p['y'] + p['s']):
            for x in range(p['x'], p['x'] + p['s']):
                Y[y * w + x] = max(0, min(255, round(yy + rnd.uniform(-2, 2))))
        for y in range(p['y'] // 2, (p['y'] + p['s']) // 2):
            for x in range(p['x'] // 2, (p['x'] + p['s']) // 2):
                U[y * (w // 2) + x] = max(0, min(255, round(uu + rnd.uniform(-2, 2))))
                V[y * (w // 2) + x] = max(0, min(255, round(vv + rnd.uniform(-2, 2))))
    fn = os.path.join(d, 't.yuv')
    open(fn, 'wb').write(bytes(Y + U + V))
    ok = 0
    for bpp in (3, 4):
        o = fit(meta, measure(meta, fn), bpp)
        best = o['candidates'][0]
        ky = o['free']['Y']['coef']
        good = best[1:] == ('bt709', 'limited', 'BGR' if bpp == 3 else 'BGRX') and best[0] < 1.0 and \
            abs(ky[2] - 219 / 255 * 0.2126) < 0.01 and abs(ky[0] - 219 / 255 * 0.0722) < 0.01 and \
            (bpp == 3 or abs(ky[3]) < 0.005)
        print('%s selftest bpp %d: best %s, free Y %s' % ('PASS' if good else 'FAIL', bpp, best, ky))
        ok += good
    os.remove(fn)
    os.rmdir(d)
    return ok == 2


if __name__ == '__main__':
    a = sys.argv[1:]
    if a[:1] == ['gen']:
        gen(int(a[1]), int(a[2]), a[3])
    elif a[:1] == ['fit']:
        meta = json.load(open(a[1]))
        bpp = int(a[3]) if len(a) > 3 else 3
        o = fit(meta, measure(meta, a[2]), bpp)
        report(o)
        if len(a) > 4:
            json.dump(o, open(a[4], 'w'), indent=1)
    elif a[:1] == ['selftest']:
        sys.exit(0 if selftest() else 1)
    else:
        print(__doc__)
        sys.exit(2)
