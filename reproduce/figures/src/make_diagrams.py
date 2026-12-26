#!/usr/bin/env python3
"""Draw the paper's schematic figures.

Each figure uses one self-contained HTML
page per diagram with an inline SVG, orthogonal connectors with r=8 elbows,
masked arrow labels with a 6px gap, at most two accent elements, geometry on a
4px grid, and an accessible <title>/<desc>. Two deliberate departures for
print: the paper colour is white (the journal page is white), and each figure
is laid out at the width it is printed at, with the type ramp chosen so that
node names print at about 8-9 pt and labels at about 6 pt.

Usage: make_diagrams.py OUT_DIR [--pdf]
Writes OUT_DIR/src/<slug>.html; with --pdf also prints OUT_DIR/<slug>.pdf
through headless Chrome (vector output with embedded fonts).
"""
import argparse
import math
import subprocess
import os
import shutil
import sys
import tempfile
from pathlib import Path

# Colors are set for a white journal page. The accent is
# the blue used for "ours" in every plot of the paper.
PAPER = '#ffffff'
INK = '#1d2433'
MUTED = '#4a5568'
SOFT = '#566175'
ACCENT = '#1f77b4'
SANS = "'Geist', system-ui, sans-serif"
MONO = "'Geist Mono', ui-monospace, monospace"
SERIF = "'Instrument Serif', 'Noto Serif', serif"
FONT_LINK = ('<link href="https://fonts.googleapis.com/css2?family=Instrument+Serif:ital@0;1'
             '&family=Geist:wght@400;500;600&family=Geist+Mono:wght@400;500;600'
             '&family=Noto+Serif:ital@0;1&display=swap" rel="stylesheet">')


def rgba(hex_color, alpha):
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return f'rgba({r},{g},{b},{alpha})'


# Node type -> (fill, stroke, dash), from style-guide.md "Node type -> treatment".
TREAT = {
    'focal': (rgba(ACCENT, 0.08), ACCENT, None),
    'backend': ('#ffffff', INK, None),
    'store': (rgba(INK, 0.05), MUTED, None),
    'external': (rgba(INK, 0.03), rgba(INK, 0.30), None),
    'input': (rgba(MUTED, 0.10), SOFT, None),
    'optional': (rgba(INK, 0.02), rgba(INK, 0.20), '4,3'),
}


def ceil4(v):
    return int(math.ceil(v / 4.0) * 4)


def esc(text):
    return text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def mono_width(text, size, tracking=0.06):
    # style-guide.md width budget: 0.62em per mono character, plus tracking.
    return len(text) * (0.62 + tracking) * size


class Canvas:
    def __init__(self, slug, title, desc, width, height, ramp):
        self.slug, self.title, self.desc = slug, title, desc
        self.w, self.h, self.ramp = width, height, ramp
        self.zones, self.arrows, self.labels, self.nodes = [], [], [], []

    # -- primitives -------------------------------------------------------
    def zone(self, x, y, w, h, text):
        fs = self.ramp['eyebrow']
        lw = ceil4(mono_width(text, fs, 0.14) + 8)
        self.zones.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="8" fill="{rgba(INK, 0.02)}" '
            f'stroke="{rgba(INK, 0.10)}" stroke-width="0.8"/>\n'
            f'<rect x="{x + 12}" y="{y + 4}" width="{lw}" height="{fs + 5}" rx="2" fill="{PAPER}"/>\n'
            f'<text x="{x + 12 + lw / 2}" y="{y + 4 + fs + 1}" fill="{SOFT}" font-size="{fs}" '
            f'font-family="{MONO}" font-weight="500" text-anchor="middle" letter-spacing="0.14em">{esc(text)}</text>')

    def path(self, d, accent=False, dashed=False):
        color, marker = (ACCENT, 'arrow-accent') if accent else (MUTED, 'arrow')
        dash = ' stroke-dasharray="5,4"' if dashed else ''
        width = 1.4 if accent else (1 if dashed else 1.2)
        self.arrows.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}"{dash} '
                           f'marker-end="url(#{self.slug}-{marker})"/>')

    def label(self, cx, cy, text, accent=False):
        """Masked arrow label centred at (cx, cy); callers keep a 6px gap to the stroke."""
        fs = self.ramp['arrow']
        w = ceil4(mono_width(text, fs) + 8)
        h = fs + 4
        color = ACCENT if accent else SOFT
        self.labels.append(
            f'<rect x="{cx - w / 2}" y="{cy - h / 2}" width="{w}" height="{h}" rx="2" fill="{PAPER}"/>\n'
            f'<text x="{cx}" y="{cy + fs * 0.36}" fill="{color}" font-size="{fs}" font-family="{MONO}" '
            f'text-anchor="middle" letter-spacing="0.06em">{esc(text)}</text>')
        return w, h

    def callout(self, x, y, markup, anchor, leader, dot, accent=False):
        """Italic-serif aside with a dashed leader and a landing dot (primitive-annotation.md)."""
        color = ACCENT if accent else MUTED
        lead = rgba(ACCENT, 0.5) if accent else rgba(INK, 0.30)
        self.labels.append(
            f'<path d="{leader}" fill="none" stroke="{lead}" stroke-width="1" stroke-dasharray="4,3"/>\n'
            f'<circle cx="{dot[0]}" cy="{dot[1]}" r="2" fill="{color}"/>\n'
            f'<text x="{x}" y="{y}" fill="{color}" font-size="{self.ramp["callout"]}" font-style="italic" '
            f'font-family="{SERIF}" text-anchor="{anchor}">{markup}</text>')

    def node(self, x, y, w, h, name, subs=(), kind='backend', rx=6):
        fill, stroke, dash = TREAT[kind]
        fn, fsub = self.ramp['name'], self.ramp['sub']
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ''
        total = fn * 1.2 + len(subs) * fsub * 1.35
        top = y + (h - total) / 2
        cx = x + w / 2
        parts = [f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{PAPER}"/>',
                 f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" '
                 f'stroke="{stroke}" stroke-width="1"{dash_attr}/>',
                 f'<text x="{cx}" y="{top + fn * 0.92:.1f}" fill="{INK}" font-size="{fn}" font-weight="600" '
                 f'font-family="{SANS}" text-anchor="middle">{esc(name)}</text>']
        for i, sub in enumerate(subs):
            base = top + fn * 1.2 + fsub * 1.35 * i + fsub * 1.0
            parts.append(f'<text x="{cx}" y="{base:.1f}" fill="{MUTED}" font-size="{fsub}" '
                         f'font-family="{MONO}" text-anchor="middle">{esc(sub)}</text>')
        self.nodes.append('\n'.join(parts))

    # -- output -----------------------------------------------------------
    def svg(self):
        s = self.slug
        markers = ''.join(
            f'<marker id="{s}-{mid}" markerWidth="8" markerHeight="6" refX="7" refY="3" orient="auto">'
            f'<polygon points="0 0, 8 3, 0 6" fill="{color}"/></marker>\n'
            for mid, color in (('arrow', MUTED), ('arrow-accent', ACCENT)))
        body = '\n'.join(['<!-- zones -->', *self.zones, '<!-- connectors (before nodes) -->', *self.arrows,
                          '<!-- arrow labels -->', *self.labels, '<!-- nodes -->', *self.nodes])
        return (f'<svg viewBox="0 0 {self.w} {self.h}" xmlns="http://www.w3.org/2000/svg" role="img" '
                f'aria-labelledby="{s}-title {s}-desc">\n'
                f'<title id="{s}-title">{esc(self.title)}</title>\n'
                f'<desc id="{s}-desc">{esc(self.desc)}</desc>\n'
                f'<defs>\n{markers}</defs>\n'
                f'<rect width="100%" height="100%" fill="{PAPER}"/>\n{body}\n</svg>')

    def page(self, eyebrow):
        return f'''<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{esc(self.title)}</title>
  {FONT_LINK}
  <style>
    *, *::before, *::after {{ box-sizing: border-box; margin: 0; padding: 0; }}
    :root {{ --color-paper: {PAPER}; --color-ink: {INK}; --color-muted: {MUTED}; --color-accent: {ACCENT}; }}
    body {{ font-family: {SANS}; background: var(--color-paper); color: var(--color-ink);
           min-height: 100vh; display: flex; align-items: center; justify-content: center; padding: 3rem 2rem; }}
    .frame {{ max-width: 1200px; width: 100%; }}
    .diagram-container {{ width: 100%; overflow-x: auto; }}
    .eyebrow {{ font-family: {MONO}; font-size: 0.66rem; font-weight: 500; letter-spacing: 0.18em;
               text-transform: uppercase; color: var(--color-muted); margin-bottom: 0.5rem; }}
    h1 {{ font-family: {SERIF}; font-size: 2rem; font-weight: 400; letter-spacing: -0.02em;
         line-height: 1.15; color: var(--color-ink); margin-bottom: 1.5rem; }}
    svg {{ width: 100%; min-width: {self.w}px; display: block; }}
    @media print {{ .diagram-container {{ overflow-x: visible; }} svg {{ min-width: 0; }} }}
  </style>
</head>
<body>
  <div class="frame">
    <p class="eyebrow">{esc(eyebrow)} · Diagram Design</p>
    <h1>{esc(self.title)}</h1>
    <div class="diagram-container">
{self.svg()}
    </div>
  </div>
</body>
</html>
'''

    def print_page(self):
        return f'''<!DOCTYPE html>
<html><head><meta charset="UTF-8">{FONT_LINK}
<style>@page {{ size: {self.w}px {self.h}px; margin: 0; }}
html, body {{ margin: 0; padding: 0; background: {PAPER}; }}
svg {{ width: {self.w}px; height: {self.h}px; display: block; }}</style></head>
<body>{self.svg()}</body></html>
'''


def elbow(x1, y1, x2, y2, first='h', r=8):
    """One-bend orthogonal path from (x1, y1) to (x2, y2) with a quarter-arc corner."""
    sx = 1 if x2 > x1 else -1
    sy = 1 if y2 > y1 else -1
    if first == 'h':
        return (f'M{x1},{y1} H{x2 - sx * r} Q{x2},{y1} {x2},{y1 + sy * r} V{y2}')
    return f'M{x1},{y1} V{y2 - sy * r} Q{x1},{y2} {x1 + sx * r},{y2} H{x2}'


# ---------------------------------------------------------------------------
def architecture():
    """Fig. 1. Printed at \\textwidth (ACM ~395 pt, so 1 unit ~ 0.70 pt)."""
    c = Canvas('xpm-architecture', 'XPM architecture',
               'Architecture of XPM: a native AF_XDP NF chain on port 0 and an unmodified ONVM NF chain on '
               'port 1 share one UMEM; A2O and O2A crossings transfer ownership of the same frame without a copy.',
               568, 312, dict(name=12, sub=9, arrow=9, eyebrow=8))
    # Columns: RX | chain | guard | TX.  Lanes: port 0 (native), port 1 (ONVM).
    rx_x, ch_x, gd_x, tx_x = 28, 148, 300, 444
    rx_w, ch_w, gd_w, tx_w = 96, 128, 120, 96
    l0, l1, nh = 40, 172, 48            # node tops per lane, node height
    c.zone(16, 8, 536, 92, 'PORT 0 · SLICE A')
    c.zone(16, 140, 536, 92, 'PORT 1 · SLICE B')

    m0, m1 = l0 + nh // 2, l1 + nh // 2
    c.path(f'M{rx_x + rx_w},{m0} H{ch_x}')
    c.path(f'M{ch_x + ch_w},{m0} H{tx_x}')
    c.path(f'M{rx_x + rx_w},{m1} H{ch_x}')
    c.path(f'M{ch_x + ch_w},{m1} H{gd_x}')
    c.path(f'M{gd_x + gd_w},{m1} H{tx_x}')
    # A2O: native chain bottom -> ONVM chain top (shared x). O2A: guard top -> native chain bottom.
    a2o_x = ch_x + 40
    o2a_x = ch_x + 88
    gd_cx = gd_x + gd_w // 2
    c.path(f'M{a2o_x},{l0 + nh} V{l1}', accent=True)
    y_mid = 120
    c.path(f'M{gd_cx},{l1} V{y_mid + 8} Q{gd_cx},{y_mid} {gd_cx - 8},{y_mid} H{o2a_x + 8} '
           f'Q{o2a_x},{y_mid} {o2a_x},{y_mid - 8} V{l0 + nh}', accent=True)
    lw, lh = c.label(0, -100, 'A2O · NO COPY', accent=True)          # measure only
    c.labels.pop()
    c.label(a2o_x - 8 - lw / 2, (l0 + nh + l1) / 2, 'A2O · NO COPY', accent=True)
    c.label((o2a_x + gd_cx) / 2, y_mid - 6 - lh / 2, 'O2A · NO COPY', accent=True)

    c.node(rx_x, l0, rx_w, nh, 'Socket 0 · RX', ['AF_XDP, port 0'])
    c.node(ch_x, l0, ch_w, nh, 'Native NF chain', ['holders on rings'])
    c.node(tx_x, l0, tx_w, nh, 'Socket 0 · TX', ['AF_XDP, port 0'])
    c.node(rx_x, l1, rx_w, nh, 'Socket 1 · RX', ['AF_XDP, port 1'])
    c.node(ch_x, l1, ch_w, nh, 'ONVM NF chain', ['permanent mbufs'])
    c.node(gd_x, l1, gd_w, nh, 'Boundary guard', ['checks each mbuf'])
    c.node(tx_x, l1, tx_w, nh, 'Socket 1 · TX', ['AF_XDP, port 1'])
    uw, sw_, kw_ = 200, 164, 156       # 200 + 164 + 156 + 2 * 8 = 536; varied widths, UMEM widest
    c.node(16, 248, uw, 56, 'One shared UMEM', ['slice A: frames of port 0', 'slice B: frames of port 1'],
           kind='store')
    c.node(16 + uw + 8, 248, sw_, 56, 'NF supervisor', ['grace period, restart', 'owner-tag sweep, audit'])
    c.node(16 + uw + 8 + sw_ + 8, 248, kw_, 56, 'Kernel owns both NICs', ['stock mlx5 driver',
           'XDP redirect to AF_XDP'], kind='external')
    return c, 'Architecture'


def ownership():
    """Frame-ownership state machine. Printed at \\columnwidth (IEEE 252 pt, 1 unit ~ 0.53 pt)."""
    c = Canvas('xpm-frame-states', 'Frame-ownership states',
               'State machine of a UMEM frame in XPM: each state names the frame\'s single owner, and every '
               'transfer, including the A2O and O2A crossings, is one transition.',
               472, 496, dict(name=16, sub=11, arrow=11, eyebrow=9))
    nx, mx, dx = 40, 192, 344            # Native | middle | DPDK columns
    nw, mw = 112, 112
    ycol = dict(free=24, fill=104, a2o=184, o2a=264, tx=344, comp=424)
    h = 48
    mcx = mx + mw // 2                    # 248
    ncx, dcx = nx + nw // 2, dx + nw // 2  # 96, 400
    row_top, row_bot = ycol['a2o'], ycol['o2a'] + h   # tall Native/DPDK span 184..312

    def mid(key):
        return ycol[key] + h // 2

    fs = c.ramp['arrow']
    gap = 6
    # Free -> Fill
    c.path(f'M{mcx},{ycol["free"] + h} V{ycol["fill"]}')
    w, lh = c.label(0, -100, 'POST')
    c.labels.pop()
    c.label(mcx + 8 + w / 2, (ycol['free'] + h + ycol['fill']) / 2, 'POST')
    # Fill -> Native / DPDK
    y = mid('fill')
    c.path(elbow(mx, y, ncx, row_top, 'h'))
    c.path(elbow(mx + mw, y, dcx, row_top, 'h'))
    c.label((ncx + mx) / 2, y - gap - lh / 2, 'RX PORT 0')
    c.label((dcx + mx + mw) / 2, y - gap - lh / 2, 'RX PORT 1')
    # A2O crossing: Native -> IpcA2O -> DPDK
    y = mid('a2o')
    c.path(f'M{nx + nw},{y} H{mx}')
    c.path(f'M{mx + mw},{y} H{dx}')
    c.label((nx + nw + mx) / 2, y - gap - lh / 2, 'ENQ')
    c.label((mx + mw + dx) / 2, y - gap - lh / 2, 'DEQ')
    # O2A crossing: DPDK -> IpcO2A -> Native, with rollback IpcO2A -> DPDK on a failed enqueue
    y = mid('o2a')
    c.path(f'M{dx},{y - 8} H{mx + mw}')
    c.path(f'M{mx + mw},{y + 8} H{dx}', dashed=True)
    c.path(f'M{mx},{y} H{nx + nw}')
    c.label((mx + mw + dx) / 2, y - 8 - gap - lh / 2, 'ENQ')
    c.label((mx + mw + dx) / 2, y + 8 + gap + lh / 2, 'UNDO')
    c.label((nx + nw + mx) / 2, y - gap - lh / 2, 'DEQ')
    # Native / DPDK -> Tx
    y = mid('tx')
    c.path(elbow(ncx, row_bot, mx, y, 'v'))
    c.path(elbow(dcx, row_bot, mx + mw, y, 'v'))
    c.label((ncx + mx) / 2, y - gap - lh / 2, 'SEND')
    c.label((dcx + mx + mw) / 2, y - gap - lh / 2, 'SEND')
    # Tx -> Completion
    c.path(f'M{mcx},{ycol["tx"] + h} V{ycol["comp"]}')
    w, _ = c.label(0, -100, 'NIC DONE')
    c.labels.pop()
    c.label(mcx + 8 + w / 2, (ycol['tx'] + h + ycol['comp']) / 2, 'NIC DONE')
    # Completion -> Free, around the left side
    yc, yf, lane = mid('comp'), mid('free'), 20
    c.path(f'M{mx},{yc} H{lane + 8} Q{lane},{yc} {lane},{yc - 8} V{yf + 8} Q{lane},{yf} {lane + 8},{yf} H{mx}')
    c.label((lane + 8 + mx) / 2, yf - gap - lh / 2, 'HOME SLICE')

    st = dict(rx=8)
    c.node(mx, ycol['free'], mw, h, 'Free', ['allocator'], **st)
    c.node(mx, ycol['fill'], mw, h, 'Fill', ['kernel + NIC'], kind='external', **st)
    c.node(nx, row_top, nw, row_bot - row_top, 'Native', ['one native NF', 'via a holder'], **st)
    c.node(dx, row_top, nw, row_bot - row_top, 'DPDK', ['one ONVM NF or', 'port-1 thread,', 'as its mbuf'],
           **st)
    c.node(mx, ycol['a2o'], mw, h, 'IPC A2O', ['crossing ring'], kind='focal', **st)
    c.node(mx, ycol['o2a'], mw, h, 'IPC O2A', ['crossing ring'], kind='focal', **st)
    c.node(mx, ycol['tx'], mw, h, 'TX', ['kernel + NIC'], kind='external', **st)
    c.node(mx, ycol['comp'], mw, h, 'Completion', ['manager'], **st)
    return c, 'State machine'


def pipeline():
    """Model stages of one queue (Section 4). Printed at \\textwidth in the SIGMETRICS version only."""
    c = Canvas('xpm-model-stages', 'Stages of a single-queue NF chain',
               'Tandem pipeline of one queue: the kernel stage on the queue interrupt core does all kernel-side '
               'work and runs only on demand, while the manager threads and NFs busy-poll; the slowest stage '
               'bounds capacity.',
               560, 216, dict(name=12, sub=9, arrow=9, eyebrow=8, callout=14))
    kx, kw, rxx, nfx, txx = 16, 128, 176, 296, 448
    sw, nfw, y, h = 96, 128, 56, 56
    m = y + h // 2
    c.path(f'M{kx + kw},{m} H{rxx}')
    c.path(f'M{rxx + sw},{m} H{nfx}')
    c.path(f'M{nfx + nfw},{m} H{txx}')
    tx_cx, ret_y = txx + sw // 2, 136
    c.path(f'M{tx_cx},{y + h} V{ret_y - 8} Q{tx_cx},{ret_y} {tx_cx - 8},{ret_y} H{kx + kw - 8} '
           f'Q{kx + kw - 16},{ret_y} {kx + kw - 16},{ret_y - 8} V{y + h}')
    _, lh = c.label((nfx + nfw / 2), ret_y + 6 + 6.5, 'TX RING')
    nic_y = 160
    c.path(f'M{kx + 40},{nic_y} V{y + h}')
    c.path(f'M{kx + 56},{y + h} V{nic_y}')
    c.label(kx + 40 - 8 - 10, (y + h + nic_y) / 2, 'RX')
    c.label(kx + 56 + 8 + 10, (y + h + nic_y) / 2, 'TX')
    sub = '<tspan baseline-shift="sub" font-size="10">'
    c.callout(16, 24, f'on demand: D{sub}K</tspan> = core time / packets', 'start',
              f'M{kx + 64},{32} V{y - 4}', (kx + 64, y - 4), accent=True)
    c.callout(544, 24, 'busy-poll: D = profiled cycles / packets moved', 'end',
              f'M{nfx + nfw // 2},{32} V{y - 4}', (nfx + nfw // 2, y - 4))
    c.node(kx, y, kw, h, 'Kernel stage K', ['softirq on IRQ core', 'XDP, fill, TX, reap'], kind='focal')
    c.node(rxx, y, sw, h, 'RX thread', ['manager', 'busy-poll'])
    c.node(nfx, y, nfw, h, 'NF 1 … NF k', ['native or ONVM', 'busy-poll'])
    c.node(txx, y, sw, h, 'TX thread', ['manager', 'busy-poll'])
    c.node(kx, nic_y, kw, 48, 'NIC queue', ['DMA to UMEM frames'], kind='external')
    return c, 'Data flow'


DIAGRAMS = (architecture, ownership, pipeline)


def chrome():
    for candidate in (os.environ.get("CHROME_BIN"), "chromium", "chromium-browser", "google-chrome",
                      "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                      "/Applications/Chromium.app/Contents/MacOS/Chromium"):
        if candidate and (binary := shutil.which(candidate)):
            return binary
    sys.exit("Set CHROME_BIN to a Chromium or Chrome executable for PDF output.")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('out', type=Path)
    ap.add_argument('--pdf', action='store_true')
    args = ap.parse_args()
    (args.out / 'src').mkdir(parents=True, exist_ok=True)
    for make in DIAGRAMS:
        canvas, eyebrow = make()
        page = args.out / 'src' / f'{canvas.slug}.html'
        page.write_text(canvas.page(eyebrow))
        print('wrote', page)
        if args.pdf:
            with tempfile.TemporaryDirectory() as tmp:
                pp = Path(tmp) / 'print.html'
                pp.write_text(canvas.print_page())
                out = (args.out / f'{canvas.slug}.pdf').resolve()
                subprocess.run([chrome(), '--headless=new', '--disable-gpu', '--no-first-run',
                                f'--user-data-dir={tmp}/profile', '--no-pdf-header-footer',
                                '--virtual-time-budget=20000', '--run-all-compositor-stages-before-draw',
                                f'--print-to-pdf={out}', pp.as_uri()],
                               check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                print('wrote', out)


if __name__ == '__main__':
    main()
