#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Draw the project website's charts as SVG from the tables next to this script. Python 3 standard
library only.

    python3 data/charts/charts.py OUTDIR [LIST]   write every chart (or those named in LIST) into OUTDIR
    python3 data/charts/charts.py --sources       print each chart with the table it reads

The tables (rd.csv, stream60.csv, soak_1080.csv, soak_720_ucodeb.csv) hold exactly the plotted
values; README.md in this directory says where each comes from. The SVGs have their text as
<text>, a light panel that turns dark under prefers-color-scheme, system fonts, no script, no
links, no url(), no comments and no metadata. Same tables, same bytes.
"""
import csv, math, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
FONT = 'system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif'
# series colours: light panel, then dark panel
COLORS = [('#0b5cad', '#6cb6ff'), ('#c45200', '#ffa657'), ('#2e7d32', '#7ee787'), ('#c62828', '#ff7b72'),
          ('#6a3fa0', '#d2a8ff'), ('#795548', '#d0a77f'), ('#c2185b', '#ff80bf')]
STYLE = ('svg{--bg:#ffffff;--fg:#1d1f21;--mu:#5a5f66;--gr:#e1e4e8;--ax:#8a9097;%s}'
         '@media (prefers-color-scheme:dark){svg{--bg:#1f2226;--fg:#e3e5e8;--mu:#a0a6ad;--gr:#33383e;--ax:#6b727a;%s}}'
         '.bg{fill:var(--bg)}text{fill:var(--fg);font-family:%s;font-size:13px}.mu{fill:var(--mu);font-size:12px}'
         '.ti{font-size:15px;font-weight:600}.gr{stroke:var(--gr);stroke-width:1}.ax{stroke:var(--ax);stroke-width:1}'
         '.ref{stroke:var(--mu);stroke-width:1;stroke-dasharray:5 4}' % (
             ''.join('--c%d:%s;' % (i, c[0]) for i, c in enumerate(COLORS)),
             ''.join('--c%d:%s;' % (i, c[1]) for i, c in enumerate(COLORS)), FONT)
         + ''.join('.l%d{stroke:var(--c%d);fill:none}.f%d{fill:var(--c%d)}.b%d{fill:var(--c%d);fill-opacity:.25}'
                   % (i, i, i, i, i, i) for i in range(len(COLORS)))
         + '.mk{stroke:var(--bg);stroke-width:1}')


def num(v):
    s = '%.1f' % v
    return s[:-2] if s.endswith('.0') else s


def num2(v):
    return '%.2f' % v


def esc(s):
    return s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


class Svg:
    def __init__(self, w, h, title):
        self.w, self.h, self.title, self.parts = w, h, title, []

    def add(self, s): self.parts.append(s)

    def text(self, x, y, s, cls='', anchor='start', rotate=False):
        a = ' class="%s"' % cls if cls else ''
        a += ' text-anchor="%s"' % anchor if anchor != 'start' else ''
        a += ' transform="rotate(-90 %s %s)"' % (num(x), num(y)) if rotate else ''
        self.add('<text x="%s" y="%s"%s>%s</text>' % (num(x), num(y), a, esc(s)))

    def line(self, x1, y1, x2, y2, cls):
        self.add('<path class="%s" d="M%s %sH%s"/>' % (cls, num(x1), num(y1), num(x2)) if y1 == y2 else
                 '<path class="%s" d="M%s %sV%s"/>' % (cls, num(x1), num(y1), num(y2)) if x1 == x2 else
                 '<path class="%s" d="M%s %sL%s %s"/>' % (cls, num(x1), num(y1), num(x2), num(y2)))

    def poly(self, pts, cls, width=1.5, dash=None):
        if len(pts) < 2: return
        d = 'M' + 'L'.join('%s %s' % (num(x), num(y)) for x, y in pts)
        self.add('<path class="%s" stroke-width="%s"%s stroke-linejoin="round" d="%s"/>'
                 % (cls, num(width), ' stroke-dasharray="%s"' % dash if dash else '', d))

    def band(self, lo, hi, cls):
        """filled area between two polylines with the same x values"""
        if len(lo) < 2: return
        pts = lo + hi[::-1]
        self.add('<path class="%s" d="M%sZ"/>' % (cls, 'L'.join('%s %s' % (num(x), num(y)) for x, y in pts)))

    def markers(self, pts, shape, cls, r=4.0):
        d = []
        for x, y in pts:
            if shape == 'o': d.append('M%s %sa%s %s 0 1 0 %s 0a%s %s 0 1 0 %s 0' % (num(x - r), num(y), num(r), num(r), num(2 * r), num(r), num(r), num(-2 * r)))
            elif shape == 's': d.append('M%s %sh%sv%sh%sZ' % (num(x - r), num(y - r), num(2 * r), num(2 * r), num(-2 * r)))
            elif shape == '^': d.append('M%s %sL%s %sL%s %sZ' % (num(x), num(y - r * 1.2), num(x + r * 1.1), num(y + r * 0.8), num(x - r * 1.1), num(y + r * 0.8)))
            elif shape == 'v': d.append('M%s %sL%s %sL%s %sZ' % (num(x), num(y + r * 1.2), num(x + r * 1.1), num(y - r * 0.8), num(x - r * 1.1), num(y - r * 0.8)))
            elif shape == 'd': d.append('M%s %sL%s %sL%s %sL%s %sZ' % (num(x), num(y - r * 1.4), num(x + r * 1.1), num(y), num(x), num(y + r * 1.4), num(x - r * 1.1), num(y)))
            elif shape == 'p': d.append('M%s %sL%s %sL%s %sL%s %sL%s %sZ' % (num(x), num(y - r * 1.2), num(x + r * 1.15), num(y - r * 0.35), num(x + r * 0.7), num(y + r), num(x - r * 0.7), num(y + r), num(x - r * 1.15), num(y - r * 0.35)))
        if d: self.add('<path class="mk %s" d="%s"/>' % (cls, ''.join(d)))

    def ring(self, pts, cls, r=6.0):
        """open circles (an outline in the stroke colour of cls)"""
        d = ''.join('M%s %sa%s %s 0 1 0 %s 0a%s %s 0 1 0 %s 0' % (num(x - r), num(y), num(r), num(r), num(2 * r), num(r), num(r), num(-2 * r))
                    for x, y in pts)
        if d: self.add('<path class="%s" stroke-width="2" d="%s"/>' % (cls, d))

    def render(self):
        return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="%d" height="%d">\n<title>%s</title>\n'
                '<style>%s</style>\n<rect class="bg" width="%d" height="%d" rx="6"/>\n%s\n</svg>\n'
                % (self.w, self.h, self.w, self.h, esc(self.title), STYLE, self.w, self.h, '\n'.join(self.parts)))


def nice_step(span, n):
    raw = span / max(n, 1)
    mag = 10 ** math.floor(math.log10(raw))
    for m in (1, 2, 2.5, 5, 10):
        if m * mag >= raw: return m * mag
    return 10 * mag


def lin_ticks(lo, hi, n=5):
    st = nice_step(hi - lo, n)
    t, out = math.ceil(lo / st - 1e-9) * st, []
    while t <= hi + 1e-9:
        out.append(round(t, 6)); t += st
    return out


def tick_label(v):
    return ('%d' % round(v)) if abs(v - round(v)) < 1e-6 else ('%g' % v)


class Panel:
    """one plot area with linear y and linear or log x"""
    def __init__(self, svg, x0, y0, w, h, xr, yr, xlog=False):
        self.s, self.x0, self.y0, self.w, self.h, self.xr, self.yr, self.xlog = svg, x0, y0, w, h, xr, yr, xlog

    def X(self, v):
        lo, hi = self.xr
        f = (math.log(v) - math.log(lo)) / (math.log(hi) - math.log(lo)) if self.xlog else (v - lo) / (hi - lo)
        return self.x0 + f * self.w

    def Y(self, v):
        lo, hi = self.yr
        return self.y0 + self.h - (v - lo) / (hi - lo) * self.h

    def pts(self, xs, ys): return [(self.X(x), self.Y(y)) for x, y in zip(xs, ys)]

    def frame(self, xticks, yticks, xlabel=None, ylabel=None, xfmt=tick_label, yfmt=tick_label):
        s = self.s
        for t in yticks: s.line(self.x0, self.Y(t), self.x0 + self.w, self.Y(t), 'gr')
        for t in xticks: s.line(self.X(t), self.y0, self.X(t), self.y0 + self.h, 'gr')
        s.line(self.x0, self.y0 + self.h, self.x0 + self.w, self.y0 + self.h, 'ax')
        s.line(self.x0, self.y0, self.x0, self.y0 + self.h, 'ax')
        for t in yticks: s.text(self.x0 - 6, self.Y(t) + 4, yfmt(t), 'mu', 'end')
        if xfmt:
            for t in xticks: s.text(self.X(t), self.y0 + self.h + 16, xfmt(t), 'mu', 'middle')
        if xlabel: s.text(self.x0 + self.w / 2, self.y0 + self.h + 34, xlabel, 'mu', 'middle')
        if ylabel: s.text(self.x0 - 44, self.y0 + self.h / 2, ylabel, 'mu', 'middle', rotate=True)


def legend(svg, x, y, items, dy=19):
    """items: (label, colour index, marker or None, line width or None, dash or None, band[, second line])"""
    yy = y
    for it in items:
        label, c, mk, lw, dash, band = it[:6]
        if band: svg.add('<rect class="b%d" x="%s" y="%s" width="22" height="10"/>' % (c, num(x), num(yy - 5)))
        if lw: svg.poly([(x, yy), (x + 22, yy)], 'l%d' % c, lw, dash)
        if mk == 'r': svg.ring([(x + 11, yy)], 'l%d' % c)
        elif mk: svg.markers([(x + 11, yy)], mk, 'f%d' % c)
        svg.text(x + 30, yy + 4, label)
        if len(it) > 6:
            yy += 15
            svg.text(x + 30, yy + 4, it[6], 'mu')
        yy += dy


# ---------------------------------------------------------------- data

def read_table(name):
    with open(os.path.join(HERE, name), encoding='utf-8', newline='') as f:
        return list(csv.DictReader(f))


def series(rows, name, *cols):
    """rows of one series from a series,t_s,min,value,max table, as tuples of floats"""
    out = [tuple(float(r[c]) for c in cols) for r in rows if r['series'] == name]
    if not out: sys.exit('charts: no %s rows' % name)
    return out


# ---------------------------------------------------------------- charts

RD_SERIES = [('hw_cbr', 'HW CBR', 0, 'o', 3.0), ('hw_cqp', 'HW constant QP', 1, 's', 1.6),
             ('x264_ultrafast', 'x264 ultrafast', 2, '^', 1.2), ('x264_superfast', 'x264 superfast', 3, 'v', 1.2),
             ('x264_veryfast', 'x264 veryfast', 4, 'd', 1.2), ('x264_medium', 'x264 medium', 5, 'p', 1.2)]
RD_NAME = {'csgo_1080': 'CS:GO 1080p30 (fast motion)', 'csgo_720': 'CS:GO 720p30 (fast motion)',
           'hs_1080': 'Hearthstone 1080p30 (static UI and text)', 'hs_720': 'Hearthstone 720p30 (static UI and text)'}
RD_CLIP = {'csgo_1080': ('CS:GO', '1080p'), 'csgo_720': ('CS:GO', '720p'),
           'hs_1080': ('Hearthstone', '1080p'), 'hs_720': ('Hearthstone', '720p')}


def rd_chart(clip):
    allrows = [r for r in read_table('rd.csv') if (r['clip'], r['resolution']) == RD_CLIP[clip]]
    rows = [r for r in allrows if r['series'] in dict((x[0], 1) for x in RD_SERIES)]
    if not rows: sys.exit('charts: no rows for %s %s in rd.csv' % RD_CLIP[clip])

    def one(name, setting):
        m = [(float(r['kbit_s']), float(r['vmaf'])) for r in allrows if (r['series'], r['setting']) == (name, setting)]
        if len(m) != 1: sys.exit('charts: rd.csv needs exactly one %s %s row' % (name, setting))
        return m[0]
    tuned = q40 = None
    if any(r['series'].startswith('tuned_') for r in allrows):
        tuned = {'f_best_q38': one('tuned_cqp', '38'), 'f_best_q42': one('tuned_cqp', '42'),
                 'f_best_cbr6000': one('tuned_cbr_qmax46', '6000')}
        q40 = one('before_cbr_qmax40', '6000') + one('tuned_cbr_qmax40', '6000')
    pts = [(float(r['kbit_s']) / 1000, float(r['vmaf'])) for r in rows]
    if tuned: pts += [(v[0] / 1000, v[1]) for k, v in tuned.items() if k.startswith('f_best')]
    if q40: pts += [(q40[0] / 1000, q40[1]), (q40[2] / 1000, q40[3])]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    xr = (min(xs) / 1.25, max(xs) * 1.25)
    yr = (5 * math.floor(min(ys) / 5 - 0.2), 100)
    s = Svg(820, 440, 'Quality against bitrate: ' + RD_NAME[clip])
    p = Panel(s, 62, 40, 470, 340, xr, yr, xlog=True)
    xt = [t for t in (0.5, 1, 2, 3, 5, 7, 10, 15, 20, 30, 50, 70, 100) if xr[0] <= t <= xr[1]]
    p.frame(xt, lin_ticks(yr[0], yr[1], 6), 'actual video bitrate, Mbit/s (log scale)', 'VMAF v0.6.1, mean')
    if yr[0] < 90:
        s.line(p.x0, p.Y(90), p.x0 + p.w, p.Y(90), 'ref')
        s.text(p.x0 + 4, p.Y(90) - 4, 'VMAF 90', 'mu')
    s.text(12, 24, RD_NAME[clip], 'ti')
    items = []
    for enc, label, c, mk, lw in RD_SERIES:
        # in run order: CBR and x264 by target, constant QP from QP 42 down to 18 (its bitrate is not
        # monotonic in QP on static content, so sorting by bitrate would draw a false curve)
        sr = sorted((r for r in rows if r['series'] == enc), key=lambda r: -int(r['setting']) if enc == 'hw_cqp' else int(r['setting']))
        if not sr: continue
        q = p.pts([float(r['kbit_s']) / 1000 for r in sr], [float(r['vmaf']) for r in sr])
        s.poly(q, 'l%d' % c, lw)
        s.markers(q, mk, 'f%d' % c, 4.5 if enc == 'hw_cbr' else 4)
        if enc == 'hw_cqp':
            for r, (x, y), dy in ((sr[0], q[0], 16), (sr[-1], q[-1], -9)):
                s.text(x + 7, y + dy, 'QP %s' % r['setting'], 'mu')
        items.append((label + (' (before tuning)' if tuned and enc.startswith('hw') else ''), c, mk, lw, None, False))
    if tuned:
        tq = sorted([tuned['f_best_q42'], tuned['f_best_q38']])
        q = p.pts([a / 1000 for a, _ in tq], [b for _, b in tq])
        s.poly(q, 'l6', 2.2, '6 3')
        s.markers(q, 'd', 'f6', 5)
        cb = tuned['f_best_cbr6000']
        s.markers(p.pts([cb[0] / 1000], [cb[1]]), 's', 'f6', 4.5)
        # headline: CBR 6000 with the QP cap at 40 for both settings (re/STICK-REPORT.md section 6)
        (b0, v0), (b1, v1) = p.pts([q40[0] / 1000], [q40[1]])[0], p.pts([q40[2] / 1000], [q40[3]])[0]
        s.ring([(b0, v0)], 'l6', 6.5)
        s.poly([(b0 - 8, v0), (b1 + 11, v1)], 'l6', 1.6)
        s.add('<path class="f6" d="M%s %sl7 -4v8Z"/>' % (num(b1 + 8), num(v1)))
        s.markers([(b1, v1)], 'o', 'f6', 6)
        s.text(b0 + 9, v0 + 22, '−%d%% bits' % round(100 * (1 - q40[2] / q40[0])), 'mu')
        items += [('HW tuned, constant QP 38/42', 6, 'd', 2.2, '6 3', False),
                  ('HW tuned, QP cap 40', 6, 'o', None, None, False,
                   'CBR 6000: %d kbit/s, VMAF %s' % (q40[2], num2(q40[3]))),
                  ('HW before tuning, QP cap 40', 6, 'r', None, None, False,
                   'CBR 6000: %d kbit/s, VMAF %s' % (q40[0], num2(q40[1]))),
                  ('HW tuned, QP cap 46', 6, 's', None, None, False,
                   'CBR 6000: %d kbit/s, VMAF %s' % (cb[0], num2(cb[1])))]
    legend(s, 552, 56, items)
    return s.render()


def soak_chart(table, title, target):
    """table: run_end (t_s = time of the last frame), then per-bucket bitrate_kbps (1-s windows), qp and
    lag_s as t_s,min,value(mean),max, then the 5-s samples temp_c, henc_cpu_pct, board_cpu_pct"""
    rows = read_table(table)
    dur = series(rows, 'run_end', 't_s')[0][0]
    dt = 10.0 if dur > 900 else 2.0
    bw = series(rows, 'bitrate_kbps', 't_s', 'min', 'value', 'max')
    bq = series(rows, 'qp', 't_s', 'min', 'value', 'max')
    bl = series(rows, 'lag_s', 't_s', 'min', 'value', 'max')
    xm = dur / 60
    xr = (0, xm * 1.01)
    xt = lin_ticks(0, xm, 7)
    s = Svg(760, 660, title)
    s.text(12, 24, title, 'ti')
    H, gap, top = 104, 34, 62
    lo = min(min(b[1] for b in bw), target)
    hi = max(max(b[3] for b in bw), target)
    yr = (nice_step(hi - lo, 4) * math.floor(lo / nice_step(hi - lo, 4)), nice_step(hi - lo, 4) * math.ceil(hi / nice_step(hi - lo, 4)))
    p = Panel(s, 70, top, 650, H, xr, yr)
    p.frame(xt, lin_ticks(yr[0], yr[1], 4), None, 'kbit/s', xfmt=None)
    s.band(p.pts([b[0] / 60 for b in bw], [b[1] for b in bw]), p.pts([b[0] / 60 for b in bw], [b[3] for b in bw]), 'b0')
    s.poly(p.pts([b[0] / 60 for b in bw], [b[2] for b in bw]), 'l0', 1.6)
    s.line(p.x0, p.Y(target), p.x0 + p.w, p.Y(target), 'ref')
    s.text(p.x0 + p.w - 4, p.Y(target) - 5, 'target %d' % target, 'mu', 'end')
    legend(s, 80, top - 12, [('1-s windows: range and mean per %d s' % dt, 0, None, 1.6, None, True)])
    # QP
    q0, q1 = min(b[1] for b in bq), max(b[3] for b in bq)
    yq = (2 * math.floor(q0 / 2 - 0.5), 2 * math.ceil(q1 / 2 + 0.5))
    p = Panel(s, 70, top + (H + gap), 650, H, xr, yq)
    p.frame(xt, lin_ticks(yq[0], yq[1], 4), None, 'QP', xfmt=None)
    s.band(p.pts([b[0] / 60 for b in bq], [b[1] for b in bq]), p.pts([b[0] / 60 for b in bq], [b[3] for b in bq]), 'b1')
    s.poly(p.pts([b[0] / 60 for b in bq], [b[2] for b in bq]), 'l1', 1.6)
    legend(s, 80, top + (H + gap) - 12, [('per-frame QP: range and mean per %d s' % dt, 1, None, 1.6, None, True)])
    # lag
    l1 = max(b[3] for b in bl)
    yl = (min(0, min(b[1] for b in bl)), l1 * 1.1 if l1 > 0 else 1)
    yl = (yl[0], nice_step(yl[1] - yl[0], 4) * math.ceil(yl[1] / nice_step(yl[1] - yl[0], 4)))
    p = Panel(s, 70, top + 2 * (H + gap), 650, H, xr, yl)
    p.frame(xt, lin_ticks(yl[0], yl[1], 4), None, 'lag, s', xfmt=None)
    s.poly(p.pts([b[0] / 60 for b in bl], [b[3] for b in bl]), 'l4', 1.6)
    legend(s, 80, top + 2 * (H + gap) - 12, [('behind real time (largest per %d s)' % dt, 4, None, 1.6, None, False)])
    # monitor
    ser = [('SoC temperature, °C', 'temp_c', 3), ('henc CPU, % of one core', 'henc_cpu_pct', 2),
           ('whole board CPU, % of 4 cores', 'board_cpu_pct', 5)]
    mon = {k: series(rows, k, 't_s', 'value') for _, k, _ in ser}
    allv = [v for _, k, _ in ser for _, v in mon[k]]
    ym = (0, 10 * math.ceil(max(allv) / 10 + 0.2))
    p = Panel(s, 70, top + 3 * (H + gap), 650, H, xr, ym)
    p.frame(xt, lin_ticks(ym[0], ym[1], 4), 'minutes (wall clock)', '°C / %')
    for label, k, c in ser:
        s.poly(p.pts([t / 60 for t, _ in mon[k]], [v for _, v in mon[k]]), 'l%d' % c, 1.6)
    for i, (label, k, c) in enumerate(ser):
        x = 80 + i * 215
        s.poly([(x, top + 3 * (H + gap) - 12), (x + 22, top + 3 * (H + gap) - 12)], 'l%d' % c, 1.6)
        s.text(x + 28, top + 3 * (H + gap) - 8, label)
    return s.render()


def stream_chart():
    """stream60.csv: bitrate_1s_kbps (range of 1-s windows per 10 s: t_s,min,max), bitrate_10s_kbps and
    lag_max_ms (t_s,value)"""
    rows = read_table('stream60.csv')
    bb = [(t, lo, None, hi) for t, lo, hi in series(rows, 'bitrate_1s_kbps', 't_s', 'min', 'max')]
    b10 = series(rows, 'bitrate_10s_kbps', 't_s', 'value')
    lag = series(rows, 'lag_max_ms', 't_s', 'value')
    s = Svg(760, 400, '60-minute 720p30 stream: bitrate at the receiving side and encoder lag')
    s.text(12, 24, '60-minute 720p30 CBR 6000 stream', 'ti')
    xr, xt = (0, 61), lin_ticks(0, 60, 6)
    p = Panel(s, 70, 46, 650, 160, xr, (5000, 7000))
    p.frame(xt, [5000, 5500, 6000, 6500, 7000], None, 'kbit/s', xfmt=None)
    s.band(p.pts([b[0] / 60 for b in bb], [b[1] for b in bb]), p.pts([b[0] / 60 for b in bb], [b[3] for b in bb]), 'b0')
    s.poly(p.pts([t / 60 for t, _ in b10], [v for _, v in b10]), 'l0', 1.8)
    legend(s, 80, 62, [('1-s windows, range per 10 s', 0, None, None, None, True), ('10-s windows', 0, None, 1.8, None, False)])
    cap = 50.0
    p = Panel(s, 70, 244, 650, 100, xr, (0, cap))
    p.frame(xt, [0, 10, 20, 30, 40, 50], 'minutes of video', 'lag, ms')
    lt = [t / 60 for t, _ in lag]
    lv = [v for _, v in lag]
    s.poly(p.pts(lt, [min(v, cap) for v in lv]), 'l4', 1.6)
    over = [(x, v) for x, v in zip(lt, lv) if v > cap]
    for x, v in over:
        s.text(p.X(x) + 8, p.Y(cap) + 14, 'start-up: %s ms (off scale)' % num(v), 'mu')
    legend(s, 300, 262, [('encoder lag behind the wall clock, largest per 10 s', 4, None, 1.6, None, False)])
    return s.render()


CHARTS = {
    'rd_csgo_1080.svg': (lambda: rd_chart('csgo_1080'), 'rd.csv'),
    'rd_csgo_720.svg': (lambda: rd_chart('csgo_720'), 'rd.csv'),
    'rd_hs_1080.svg': (lambda: rd_chart('hs_1080'), 'rd.csv'),
    'rd_hs_720.svg': (lambda: rd_chart('hs_720'), 'rd.csv'),
    'soak_1080.svg': (lambda: soak_chart('soak_1080.csv', '31-minute soak: CS:GO 1080p30, CBR 6000 target, paced, FLV mux', 6000),
                      'soak_1080.csv'),
    'soak_720_ucodeb.svg': (lambda: soak_chart('soak_720_ucodeb.csv', '5-minute soak, ucode B: CS:GO 720p30, CBR 6000, paced, FLV mux', 6000),
                            'soak_720_ucodeb.csv'),
    'stream60.svg': (stream_chart, 'stream60.csv'),
}


def read_list(path):
    names = [l.strip() for l in open(path, encoding='utf-8') if l.strip() and not l.startswith('#')]
    for n in names:
        if not re.fullmatch(r'charts/[a-z0-9_]+\.(svg|png)', n): sys.exit('charts: bad entry %r in %s' % (n, path))
    return names


def main():
    a = sys.argv[1:]
    if a == ['--sources']:
        for k, (_, src) in sorted(CHARTS.items()): print('%s: %s' % (k, src))
        return 0
    if len(a) not in (1, 2) or a[0].startswith('-'): sys.stderr.write(__doc__); return 2
    out = a[0]
    names = read_list(a[1]) if len(a) == 2 else ['charts/' + k for k in sorted(CHARTS)]
    os.makedirs(out, exist_ok=True)
    for n in names:
        base = n.split('/', 1)[1]
        if base not in CHARTS: sys.exit('charts: no generator for %s' % n)
        with open(os.path.join(out, base), 'w', encoding='utf-8', newline='\n') as f: f.write(CHARTS[base][0]())
    print('charts: wrote %d charts into %s' % (len(names), out))
    return 0


if __name__ == '__main__':
    sys.exit(main())
