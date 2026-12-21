"""Edit the game graphics in Inkscape (or any SVG editor) and put them back into the game.

  python3 -I tools/assetedit.py export          assets.json  ->  export/   (SVG files)
  python3 -I tools/assetedit.py import          export/      ->  assets.json   (only files you changed)

export/shapes/shape_<id>.svg     one drawing. Edit freely: draw, recolour, delete, add paths and gradients.
                                 Every sprite that uses the shape changes with it.
export/sprites/sprite_<id>.svg   animation as a film strip: one layer per frame, side by side.
                                 Move / rotate / scale / delete / duplicate (Ctrl+D) the parts of a frame.
                                 Duplicate a whole frame layer to add a frame; delete one to remove it.
                                 To change what a part looks like, edit its shape file.
export/sounds/snd_<id>.mp3       replace the file to replace the sound.
export/index.html                contact sheet with all ids (open it in a browser).

The first import saves the untouched graphics as export/.assets.original.json.
Do not run swfassets.py afterwards: it would overwrite the edited assets.json.
"""
import sys, os, re, json, math, shutil, hashlib, html
import xml.etree.ElementTree as ET
from xml.sax.saxutils import quoteattr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, 'web', 'public', 'assets')
EXPORT = os.path.join(ROOT, 'export')
SVGNS = 'http://www.w3.org/2000/svg'
XLINK = 'http://www.w3.org/1999/xlink'
PAD = 6


# ------------------------------------------------------------------ small helpers
def num(v, nd=3):
    s = ('%.' + str(nd) + 'f') % v
    s = s.rstrip('0').rstrip('.') if '.' in s else s
    return '0' if s in ('-0', '') else s


def mat_str(m):
    return 'matrix(%s)' % ' '.join(num(x, 6) for x in m)


def mul(p, q):
    """affine [a,b,c,d,e,f]: apply q first, then p"""
    return [p[0] * q[0] + p[2] * q[1], p[1] * q[0] + p[3] * q[1],
            p[0] * q[2] + p[2] * q[3], p[1] * q[2] + p[3] * q[3],
            p[0] * q[4] + p[2] * q[5] + p[4], p[1] * q[4] + p[3] * q[5] + p[5]]


def apply(m, x, y):
    return m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]


def sha(path):
    with open(path, 'rb') as f:
        return hashlib.sha1(f.read()).hexdigest()


def col_split(c):
    """'#rrggbb' | 'rgba(r,g,b,a)' -> ('#rrggbb', opacity)"""
    m = re.match(r'rgba\((\d+),(\d+),(\d+),([\d.]+)\)', c)
    if m:
        r, g, b = (int(m.group(i)) for i in (1, 2, 3))
        return '#%02x%02x%02x' % (r, g, b), float(m.group(4))
    return c, 1.0


NAMED = {'black': (0, 0, 0), 'white': (255, 255, 255), 'red': (255, 0, 0), 'green': (0, 128, 0), 'blue': (0, 0, 255),
         'yellow': (255, 255, 0), 'gray': (128, 128, 128), 'grey': (128, 128, 128), 'orange': (255, 165, 0),
         'brown': (165, 42, 42), 'purple': (128, 0, 128), 'pink': (255, 192, 203), 'cyan': (0, 255, 255),
         'magenta': (255, 0, 255), 'lime': (0, 255, 0), 'navy': (0, 0, 128), 'silver': (192, 192, 192),
         'maroon': (128, 0, 0), 'olive': (128, 128, 0), 'teal': (0, 128, 128)}


def parse_color(s):
    """-> (r, g, b, a) or None for none/transparent"""
    s = (s or '').strip().lower()
    if s in ('', 'none', 'transparent'):
        return None
    if s in NAMED:
        return NAMED[s] + (1.0,)
    m = re.match(r'#([0-9a-f]{3})$', s)
    if m:
        return tuple(int(ch * 2, 16) for ch in m.group(1)) + (1.0,)
    m = re.match(r'#([0-9a-f]{6})', s)
    if m:
        h = m.group(1)
        return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 1.0)
    m = re.match(r'rgba?\(([^)]*)\)', s)
    if m:
        p = [x.strip() for x in re.split(r'[,\s/]+', m.group(1).strip()) if x.strip()]
        v = [float(x[:-1]) * 2.55 if x.endswith('%') else float(x) for x in p[:3]]
        a = 1.0
        if len(p) > 3:
            a = float(p[3][:-1]) / 100 if p[3].endswith('%') else float(p[3])
        return (int(round(v[0])), int(round(v[1])), int(round(v[2])), a)
    return (0, 0, 0, 1.0)


def color_out(rgb, a):
    a = max(0.0, min(1.0, a))
    if a >= 0.9995:
        return '#%02x%02x%02x' % rgb
    return 'rgba(%d,%d,%d,%.3f)' % (rgb + (a,))


# ------------------------------------------------------------------ writing SVG
class Doc:
    def __init__(self, data):
        self.shapes = data['shapes']
        self.sprites = data['sprites']
        self.defs = []
        self.n = 0
        self.syms = {}

    def uid(self, p):
        self.n += 1
        return '%s%d' % (p, self.n)

    def paint(self, s, attr):
        """fill / stroke attributes for a colour or gradient style"""
        if s['k'] == 's':
            h, o = col_split(s['c'])
            return '%s="%s"%s' % (attr, h, ' %s-opacity="%s"' % (attr, num(o)) if o < 1 else '')
        gid = self.uid('g')
        m = ' '.join(num(x, 6) for x in s['m'])
        stops = ''
        for r, c in s['g']:
            h, o = col_split(c)
            stops += '<stop offset="%s" stop-color="%s"%s/>' % (num(r, 4), h, ' stop-opacity="%s"' % num(o) if o < 1 else '')
        t = 'gradientUnits="userSpaceOnUse" gradientTransform="matrix(%s)"' % m
        if s['k'] == 'lg':
            self.defs.append('<linearGradient id="%s" x1="-819.2" y1="0" x2="819.2" y2="0" %s>%s</linearGradient>' % (gid, t, stops))
        else:
            self.defs.append('<radialGradient id="%s" cx="0" cy="0" r="819.2" %s>%s</radialGradient>' % (gid, t, stops))
        return 'fill="url(#%s)"' % gid

    def shape(self, sid):
        out = []
        for L in self.shapes[str(sid)]['l']:
            if L['t'] == 'f':
                out.append('<path %s d="%s"/>' % (self.paint(L['s'], 'fill'), L['d']))
            else:
                h, o = col_split(L['c'])
                out.append('<path fill="none" stroke="%s"%s stroke-width="%s" stroke-linecap="round" stroke-linejoin="round" d="%s"/>'
                           % (h, ' stroke-opacity="%s"' % num(o) if o < 1 else '', num(L['w']), L['d']))
        return ''.join(out)

    def clip_path(self, cid, m):
        parts = []

        def walk(c, mat, depth=0):
            if str(c) in self.shapes:
                for L in self.shapes[str(c)]['l']:
                    if L['t'] == 'f':
                        parts.append('<path transform="%s" d="%s"/>' % (mat_str(mat), L['d']))
            elif str(c) in self.sprites and self.sprites[str(c)]['f'] and depth < 12:
                for pl in self.sprites[str(c)]['f'][0]:
                    walk(pl[0], mul(mat, pl[1]), depth + 1)
        walk(cid, m)
        i = self.uid('c')
        self.defs.append('<clipPath id="%s">%s</clipPath>' % (i, ''.join(parts)))
        return i

    def symbol(self, cid, frame=0, depth=0):
        """picture of a shape or one frame of a sprite (children drawn at their first frame)"""
        if str(cid) in self.shapes:
            return self.shape(cid)
        sp = self.sprites.get(str(cid))
        if not sp or not sp['f'] or depth > 12:
            return ''
        frame = max(0, min(len(sp['f']) - 1, frame))
        out = []
        close = 0
        clip_until = -1
        for pl in sp['f'][frame]:
            c, m, alpha, clipdepth, d = pl[0], pl[1], pl[2], pl[3], pl[4]
            if clip_until >= 0 and d > clip_until:
                out.append('</g>' * close); close = 0; clip_until = -1
            if clipdepth:
                out.append('<g clip-path="url(#%s)">' % self.clip_path(c, m))
                close += 1; clip_until = clipdepth
                continue
            inner = self.symbol(c, 0, depth + 1)
            if inner:
                a = ' opacity="%s"' % num(alpha, 4) if alpha < 1 else ''
                out.append('<g transform="%s"%s>%s</g>' % (mat_str(m), a, inner))
        out.append('</g>' * close)
        return ''.join(out)

    def sym_def(self, cid):
        """<g id="sym_N"> in the defs, once per symbol"""
        if cid not in self.syms:
            self.syms[cid] = '<g id="sym_%d">%s</g>' % (cid, self.symbol(cid, 0))
        return 'sym_%d' % cid


def bounds(data, cid, frame=0, depth=0):
    if str(cid) in data['shapes']:
        return list(data['shapes'][str(cid)]['b'])
    sp = data['sprites'].get(str(cid))
    r = [1e9, 1e9, -1e9, -1e9]
    if not sp or not sp['f'] or depth > 12:
        return r
    for pl in sp['f'][min(frame, len(sp['f']) - 1)]:
        if pl[3]:
            continue
        c = bounds(data, pl[0], 0, depth + 1)
        if c[0] > c[2]:
            continue
        m = pl[1]
        for x, y in ((c[0], c[1]), (c[2], c[1]), (c[0], c[3]), (c[2], c[3])):
            X, Y = apply(m, x, y)
            r = [min(r[0], X), min(r[1], Y), max(r[2], X), max(r[3], Y)]
    return r


HEAD = ('<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
        'xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" viewBox="%s %s %s %s" width="%s" height="%s">')
ORIGIN = '<circle id="origin" cx="0" cy="0" r="0.01" fill="none" stroke="none"/>'


def shape_svg(data, sid):
    d = Doc(data)
    body = d.shape(sid)
    b = data['shapes'][str(sid)]['b']
    x, y = b[0] - PAD, b[1] - PAD
    w, h = max(1, b[2] - b[0] + 2 * PAD), max(1, b[3] - b[1] + 2 * PAD)
    return (HEAD % (num(x), num(y), num(w), num(h), num(w), num(h))
            + '<defs>%s</defs>%s%s</svg>' % (''.join(d.defs), ORIGIN, body))


def sprite_svg(data, sid):
    sp = data['sprites'][str(sid)]
    frames = sp['f']
    if not frames:
        return None
    b = [1e9, 1e9, -1e9, -1e9]
    for i in range(len(frames)):
        c = bounds(data, sid, i)
        if c[0] <= c[2]:
            b = [min(b[0], c[0]), min(b[1], c[1]), max(b[2], c[2]), max(b[3], c[3])]
    if b[0] > b[2]:
        return None
    cw, ch = b[2] - b[0] + 2 * PAD, b[3] - b[1] + 2 * PAD
    cols = min(len(frames), max(1, int(1600 // cw)), 8)
    rows = (len(frames) + cols - 1) // cols
    gap = 12
    d = Doc(data)
    layers = []
    guides = []
    for i, fr in enumerate(frames):
        ox = (i % cols) * (cw + gap) + PAD - b[0]
        oy = (i // cols) * (ch + gap) + PAD - b[1]
        guides.append('<rect x="%s" y="%s" width="%s" height="%s" fill="none" stroke="#888" stroke-dasharray="4 3"/>'
                      '<text x="%s" y="%s" font-size="9" fill="#555">%d</text>'
                      % (num(ox + b[0] - PAD), num(oy + b[1] - PAD), num(cw), num(ch), num(ox + b[0] - PAD + 2), num(oy + b[1] - PAD + 9), i))
        out = []
        close = 0
        clip_until = -1
        for pl in fr:
            c, m, alpha, clipdepth, dep = pl[0], pl[1], pl[2], pl[3], pl[4]
            if clip_until >= 0 and dep > clip_until:
                out.append('</g>' * close); close = 0; clip_until = -1
            raw = quoteattr(json.dumps(pl, separators=(',', ':')))
            if clipdepth:
                out.append('<g data-raw=%s clip-path="url(#%s)">' % (raw, d.clip_path(c, m)))
                close += 1; clip_until = clipdepth
                continue
            sym = d.sym_def(c)
            a = ' opacity="%s"' % num(alpha, 4) if alpha < 1 else ''
            out.append('<use data-raw=%s xlink:href="#%s" transform="%s"%s/>' % (raw, sym, mat_str(m), a))
        out.append('</g>' * close)
        layers.append('<g data-frame="%d" inkscape:groupmode="layer" inkscape:label="frame %d" transform="translate(%s,%s)">%s</g>'
                      % (i, i, num(ox), num(oy), ''.join(out)))
    W, H = cols * (cw + gap), rows * (ch + gap)
    return (HEAD % (0, 0, num(W), num(H), num(W), num(H))
            + '<defs>%s%s</defs>' % (''.join(d.defs), ''.join(d.syms.values()))
            + '<g id="guides" inkscape:groupmode="layer" inkscape:label="frame guides (ignored)">%s</g>' % ''.join(guides)
            + ''.join(layers) + '</svg>')


def cmd_export(force):
    src = os.path.join(ASSETS, 'assets.json')
    if os.path.isdir(os.path.join(EXPORT, 'shapes')) and not force:
        sys.exit('export/ already exists: your edits would be lost. Run "import" first, or use "export --force".')
    data = json.load(open(src))
    for sub in ('shapes', 'sprites', 'sounds'):
        os.makedirs(os.path.join(EXPORT, sub), exist_ok=True)
    manifest = {}
    rows = []
    for sid in sorted(data['shapes'], key=int):
        p = 'shapes/shape_%s.svg' % sid
        open(os.path.join(EXPORT, p), 'w').write(shape_svg(data, sid))
        rows.append(('shape %s' % sid, p))
    for sid in sorted(data['sprites'], key=int):
        s = sprite_svg(data, sid)
        if s is None:
            continue
        p = 'sprites/sprite_%s.svg' % sid
        open(os.path.join(EXPORT, p), 'w').write(s)
        sp = data['sprites'][sid]
        lbl = ', '.join('%s=%d' % kv for kv in sp['labels'].items())
        rows.append(('sprite %s: %d frame(s)%s' % (sid, len(sp['f']), '; labels ' + lbl if lbl else ''), p))
    for name in data['sounds'].values():
        shutil.copy(os.path.join(ASSETS, name), os.path.join(EXPORT, 'sounds', name))
    for p, _ in [(r[1], 0) for r in rows] + [('sounds/' + n, 0) for n in data['sounds'].values()]:
        manifest[p] = sha(os.path.join(EXPORT, p))
    json.dump(manifest, open(os.path.join(EXPORT, '.manifest.json'), 'w'))
    with open(os.path.join(EXPORT, 'index.html'), 'w') as f:
        f.write('<meta charset="utf-8"><title>Ass Hunter assets</title>'
                '<style>body{background:#8a8;font:13px sans-serif}div{display:inline-block;margin:6px;padding:6px;'
                'background:#fff;vertical-align:top;text-align:center}img{max-width:260px;max-height:200px}</style>')
        for t, p in rows:
            f.write('<div><img src="%s"><br>%s<br><small>%s</small></div>' % (p, html.escape(t), p))
    print('exported %d shapes, %d sprites, %d sounds to %s' % (len(data['shapes']), len(rows) - len(data['shapes']), len(data['sounds']), EXPORT))


# ------------------------------------------------------------------ reading SVG
NUMRE = re.compile(r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?')


def arc_to_cubics(x1, y1, rx, ry, phi, fa, fs, x2, y2):
    if rx == 0 or ry == 0 or (x1 == x2 and y1 == y2):
        return [('L', (x2, y2))]
    rx, ry = abs(rx), abs(ry)
    phi = math.radians(phi)
    cp, sp = math.cos(phi), math.sin(phi)
    dx, dy = (x1 - x2) / 2, (y1 - y2) / 2
    x1p, y1p = cp * dx + sp * dy, -sp * dx + cp * dy
    lam = x1p ** 2 / rx ** 2 + y1p ** 2 / ry ** 2
    if lam > 1:
        s = math.sqrt(lam); rx *= s; ry *= s
    den = rx ** 2 * y1p ** 2 + ry ** 2 * x1p ** 2
    co = math.sqrt(max(0.0, (rx ** 2 * ry ** 2 - den) / den)) if den else 0
    if fa == fs:
        co = -co
    cxp, cyp = co * rx * y1p / ry, -co * ry * x1p / rx
    cx = cp * cxp - sp * cyp + (x1 + x2) / 2
    cy = sp * cxp + cp * cyp + (y1 + y2) / 2
    th1 = math.atan2((y1p - cyp) / ry, (x1p - cxp) / rx)
    th2 = math.atan2((-y1p - cyp) / ry, (-x1p - cxp) / rx)
    dth = th2 - th1
    if not fs and dth > 0:
        dth -= 2 * math.pi
    if fs and dth < 0:
        dth += 2 * math.pi
    n = max(1, int(math.ceil(abs(dth) / (math.pi / 2) - 1e-9)))
    delta = dth / n
    t = 4 / 3 * math.tan(delta / 4)

    def pt(u, v):
        return cx + rx * cp * u - ry * sp * v, cy + rx * sp * u + ry * cp * v
    out = []
    for k in range(n):
        a1 = th1 + k * delta; a2 = a1 + delta
        c1 = pt(math.cos(a1) - t * math.sin(a1), math.sin(a1) + t * math.cos(a1))
        c2 = pt(math.cos(a2) + t * math.sin(a2), math.sin(a2) - t * math.cos(a2))
        e = pt(math.cos(a2), math.sin(a2)) if k < n - 1 else (x2, y2)
        out.append(('C', c1 + c2 + e))
    return out


def parse_path(d):
    """SVG path data -> absolute segments [('M',(x,y)), ('L',..), ('Q',(x1,y1,x,y)), ('C',(6 numbers)), ('Z',())]"""
    i, n = 0, len(d)
    out = []
    cx = cy = sx = sy = 0.0
    cmd = None
    lastc = None
    prev = ''

    def skip():
        nonlocal i
        while i < n and d[i] in ' \t\r\n,':
            i += 1

    def number():
        nonlocal i
        skip()
        m = NUMRE.match(d, i)
        if not m:
            raise ValueError('bad path data near %r' % d[i:i + 20])
        i = m.end()
        return float(m.group())

    def flag():
        nonlocal i
        skip()
        ch = d[i]; i += 1
        return int(ch)

    while True:
        skip()
        if i >= n:
            break
        if d[i].isalpha():
            cmd = d[i]; i += 1
        elif cmd is None:
            raise ValueError('path must start with a command')
        elif cmd in 'Mm':
            cmd = 'L' if cmd == 'M' else 'l'
        rel = cmd.islower()
        C = cmd.upper()
        ox, oy = (cx, cy) if rel else (0.0, 0.0)
        if C == 'Z':
            out.append(('Z', ())); cx, cy = sx, sy; prev = 'Z'
            continue
        if C == 'M':
            cx, cy = number() + ox, number() + oy; sx, sy = cx, cy
            out.append(('M', (cx, cy)))
        elif C == 'L':
            cx, cy = number() + ox, number() + oy
            out.append(('L', (cx, cy)))
        elif C == 'H':
            cx = number() + ox
            out.append(('L', (cx, cy)))
        elif C == 'V':
            cy = number() + oy
            out.append(('L', (cx, cy)))
        elif C == 'C':
            v = (number() + ox, number() + oy, number() + ox, number() + oy, number() + ox, number() + oy)
            out.append(('C', v)); lastc = (v[2], v[3]); cx, cy = v[4], v[5]
        elif C == 'S':
            x1, y1 = (2 * cx - lastc[0], 2 * cy - lastc[1]) if prev in 'CS' else (cx, cy)
            v = (x1, y1, number() + ox, number() + oy, number() + ox, number() + oy)
            out.append(('C', v)); lastc = (v[2], v[3]); cx, cy = v[4], v[5]
        elif C == 'Q':
            v = (number() + ox, number() + oy, number() + ox, number() + oy)
            out.append(('Q', v)); lastc = (v[0], v[1]); cx, cy = v[2], v[3]
        elif C == 'T':
            x1, y1 = (2 * cx - lastc[0], 2 * cy - lastc[1]) if prev in 'QT' else (cx, cy)
            v = (x1, y1, number() + ox, number() + oy)
            out.append(('Q', v)); lastc = (x1, y1); cx, cy = v[2], v[3]
        elif C == 'A':
            rx, ry, rot = number(), number(), number()
            fa, fs = flag(), flag()
            x, y = number() + ox, number() + oy
            out.extend(arc_to_cubics(cx, cy, rx, ry, rot, fa, fs, x, y)); cx, cy = x, y
        else:
            raise ValueError('unknown path command %r' % cmd)
        prev = C
    return out


def path_points(segs):
    pts = []
    for c, v in segs:
        pts.extend((v[k], v[k + 1]) for k in range(0, len(v), 2))
    return pts


def segs_to_d(segs, m):
    parts = []
    for c, v in segs:
        co = []
        for k in range(0, len(v), 2):
            x, y = apply(m, v[k], v[k + 1])
            co.append('%s %s' % (num(x, 2), num(y, 2)))
        parts.append(c + ' '.join(co))
    return ''.join(parts)


def parse_transform(s):
    m = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
    for name, args in re.findall(r'(\w+)\s*\(([^)]*)\)', s or ''):
        a = [float(x) for x in NUMRE.findall(args)]
        if name == 'matrix' and len(a) == 6:
            t = a
        elif name == 'translate':
            t = [1, 0, 0, 1, a[0], a[1] if len(a) > 1 else 0]
        elif name == 'scale':
            t = [a[0], 0, 0, a[1] if len(a) > 1 else a[0], 0, 0]
        elif name == 'rotate':
            r = math.radians(a[0]); c, s_ = math.cos(r), math.sin(r)
            t = [c, s_, -s_, c, 0, 0]
            if len(a) == 3:
                t = mul(mul([1, 0, 0, 1, a[1], a[2]], t), [1, 0, 0, 1, -a[1], -a[2]])
        elif name == 'skewX':
            t = [1, 0, math.tan(math.radians(a[0])), 1, 0, 0]
        elif name == 'skewY':
            t = [1, math.tan(math.radians(a[0])), 0, 1, 0, 0]
        else:
            continue
        m = mul(m, t)
    return m


def local(tag):
    return tag.rsplit('}', 1)[-1]


def href(el):
    return el.get('{%s}href' % XLINK) or el.get('href')


def element_path(el):
    """path data of a basic shape element (None if it is not one)"""
    t = local(el.tag)
    f = lambda k, dflt=0.0: float(NUMRE.match(el.get(k, str(dflt))).group()) if NUMRE.match(el.get(k, str(dflt))) else dflt
    if t == 'path':
        return el.get('d', '')
    if t == 'rect':
        x, y, w, h = f('x'), f('y'), f('width'), f('height')
        rx, ry = f('rx', -1), f('ry', -1)
        if rx < 0 and ry >= 0: rx = ry
        if ry < 0 and rx >= 0: ry = rx
        rx, ry = max(0, min(rx, w / 2)), max(0, min(ry, h / 2))
        if rx == 0:
            return 'M%s %sH%sV%sH%sZ' % (x, y, x + w, y + h, x)
        return ('M%s %sH%sA%s %s 0 0 1 %s %sV%sA%s %s 0 0 1 %s %sH%sA%s %s 0 0 1 %s %sV%sA%s %s 0 0 1 %s %sZ'
                % (x + rx, y, x + w - rx, rx, ry, x + w, y + ry, y + h - ry, rx, ry, x + w - rx, y + h, x + rx,
                   rx, ry, x, y + h - ry, y + ry, rx, ry, x + rx, y))
    if t in ('circle', 'ellipse'):
        cx, cy = f('cx'), f('cy')
        rx = ry = f('r') if t == 'circle' else 0
        if t == 'ellipse':
            rx, ry = f('rx'), f('ry')
        return 'M%s %sA%s %s 0 1 0 %s %sA%s %s 0 1 0 %s %sZ' % (cx - rx, cy, rx, ry, cx + rx, cy, rx, ry, cx - rx, cy)
    if t == 'line':
        return 'M%s %sL%s %s' % (f('x1'), f('y1'), f('x2'), f('y2'))
    if t in ('polygon', 'polyline'):
        v = NUMRE.findall(el.get('points', ''))
        pts = ['%s %s' % (v[k], v[k + 1]) for k in range(0, len(v) - 1, 2)]
        return ('M' + 'L'.join(pts) + ('Z' if t == 'polygon' else '')) if pts else ''
    return None


INHERIT = ('fill', 'stroke', 'stroke-width', 'fill-opacity', 'stroke-opacity')
SKIP = {'defs', 'metadata', 'namedview', 'title', 'desc', 'clipPath', 'mask', 'linearGradient', 'radialGradient',
        'style', 'filter', 'pattern', 'marker', 'symbol', 'text', 'image'}


def style_of(el, parent):
    st = dict(parent)
    for k in INHERIT:
        if el.get(k) is not None:
            st[k] = el.get(k).strip()
    over = {}
    for decl in (el.get('style') or '').split(';'):
        if ':' in decl:
            k, v = decl.split(':', 1)
            over[k.strip()] = v.strip()
    for k in INHERIT:
        if k in over:
            st[k] = over[k]
    op = over.get('opacity', el.get('opacity'))
    hidden = over.get('display', el.get('display')) == 'none'
    try:
        op = float(op[:-1]) / 100 if op and op.endswith('%') else float(op) if op is not None else 1.0
    except ValueError:
        op = 1.0
    return st, max(0.0, min(1.0, op)), hidden


class Reader:
    def __init__(self, root):
        self.root = root
        self.ids = {e.get('id'): e for e in root.iter() if e.get('id')}
        self.warn = []

    # ---- gradients
    def _chain(self, g):
        seen = []
        while g is not None and g not in seen:
            seen.append(g)
            h = href(g)
            g = self.ids.get(h[1:]) if h and h.startswith('#') else None
        return seen

    def gradient(self, gid, M, bbox, mult):
        g = self.ids.get(gid)
        if g is None or local(g.tag) not in ('linearGradient', 'radialGradient'):
            return None
        chain = self._chain(g)

        def attr(k, dflt=None):
            for e in chain:
                if e.get(k) is not None:
                    return e.get(k)
            return dflt
        stops = []
        for e in chain:
            stops = [s for s in e if local(s.tag) == 'stop']
            if stops:
                break
        if not stops:
            return None
        gs = []
        last = 0.0
        for s in stops:
            over = {}
            for decl in (s.get('style') or '').split(';'):
                if ':' in decl:
                    k, v = decl.split(':', 1); over[k.strip()] = v.strip()
            c = parse_color(over.get('stop-color', s.get('stop-color', '#000')))
            so = over.get('stop-opacity', s.get('stop-opacity', '1'))
            off = s.get('offset', '0')
            off = float(off[:-1]) / 100 if off.endswith('%') else float(off)
            last = max(last, min(1.0, off))
            c = c or (0, 0, 0, 0.0)
            gs.append([round(last, 4), color_out(c[:3], c[3] * float(so) * mult)])
        def val(k, d):
            v = attr(k, d)
            return float(v[:-1]) / 100 if v.endswith('%') else float(v)
        radial = local(g.tag) == 'radialGradient'
        gt = parse_transform(attr('gradientTransform'))
        if attr('gradientUnits', 'objectBoundingBox') == 'objectBoundingBox':
            bw, bh = bbox[2] - bbox[0], bbox[3] - bbox[1]
            gt = mul([bw, 0, 0, bh, bbox[0], bbox[1]], gt)
        if radial:
            r = val('r', '0.5') if attr('gradientUnits', 'objectBoundingBox') == 'objectBoundingBox' else val('r', '0.5')
            tl = [r / 819.2, 0, 0, r / 819.2, val('cx', '0.5'), val('cy', '0.5')]
        else:
            x1, y1, x2, y2 = val('x1', '0'), val('y1', '0'), val('x2', '1'), val('y2', '0')
            vx, vy = (x2 - x1) / 2, (y2 - y1) / 2
            tl = [vx / 819.2, vy / 819.2, -vy / 819.2, vx / 819.2, (x1 + x2) / 2, (y1 + y2) / 2]
        return {'k': 'rg' if radial else 'lg', 'm': [round(x, 6) for x in mul(M, mul(gt, tl))], 'g': gs}

    # ---- walking
    def walk(self, el, M, st, mult, fn, depth=0):
        """calls fn(el, M, style, opacity multiplier) for every drawable element below el"""
        if depth > 30:
            return
        t = local(el.tag)
        if t in SKIP:
            return
        st2, op, hidden = style_of(el, st)
        if hidden:
            return
        M2 = mul(M, parse_transform(el.get('transform')))
        if t in ('g', 'svg', 'a'):
            for ch in el:
                self.walk(ch, M2, st2, mult * op, fn, depth + 1)
        elif t == 'use':
            h = href(el)
            tgt = self.ids.get(h[1:]) if h and h.startswith('#') else None
            if tgt is not None:
                M3 = mul(M2, [1, 0, 0, 1, float(el.get('x', 0)), float(el.get('y', 0))])
                self.walk(tgt, M3, st2, mult * op, fn, depth + 1)
        else:
            fn(el, M2, st2, mult * op)

    def shape_layers(self, root):
        layers = []
        pts_all = []
        origin = [0.0, 0.0]
        for e in root.iter():
            if e.get('id') == 'origin':
                found = []
                self.walk_to(root, e, [1, 0, 0, 1, 0, 0], found)
                if found:
                    origin = list(apply(found[0], float(e.get('cx', 0)), float(e.get('cy', 0))))
        shift = [1, 0, 0, 1, -origin[0], -origin[1]]

        def fn(el, M, st, mult):
            if el.get('id') == 'origin':
                return
            d = element_path(el)
            if not d:
                return
            try:
                segs = parse_path(d)
            except ValueError as ex:
                self.warn.append('skipped a path: %s' % ex)
                return
            if not segs:
                return
            pts = path_points(segs)
            bbox = [min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)]
            MM = mul(shift, M)
            dd = segs_to_d(segs, MM)
            for x, y in pts:
                pts_all.append(apply(MM, x, y))
            fill = st.get('fill', 'black')
            if fill.startswith('url('):
                mm = re.match(r'url\(\s*[\'"]?#([^\'")\s]+)', fill)
                g = self.gradient(mm.group(1), MM, bbox, float(st.get('fill-opacity', 1)) * mult) if mm else None
                if g:
                    layers.append({'t': 'f', 's': g, 'd': dd})
            else:
                c = parse_color(fill)
                if c:
                    a = c[3] * float(st.get('fill-opacity', 1)) * mult
                    layers.append({'t': 'f', 's': {'k': 's', 'c': color_out(c[:3], a)}, 'd': dd})
            c = parse_color(st.get('stroke', 'none'))
            if c:
                w = float(NUMRE.match(st.get('stroke-width', '1')).group())
                scale = math.sqrt(abs(MM[0] * MM[3] - MM[1] * MM[2]))
                if w > 0:
                    half = w * scale / 2
                    for x, y in pts:
                        X, Y = apply(MM, x, y)
                        pts_all.extend(((X - half, Y - half), (X + half, Y + half)))
                    a = c[3] * float(st.get('stroke-opacity', 1)) * mult
                    layers.append({'t': 'l', 'w': round(w * scale, 3), 'c': color_out(c[:3], a), 'd': dd})
        self.walk(root, [1, 0, 0, 1, 0, 0], {}, 1.0, fn)
        if pts_all:
            b = [min(p[0] for p in pts_all), min(p[1] for p in pts_all), max(p[0] for p in pts_all), max(p[1] for p in pts_all)]
        else:
            b = [0.0, 0.0, 0.0, 0.0]
        return layers, [round(x, 2) for x in b]

    def walk_to(self, node, target, M, found, st=None):
        """accumulated matrix of the parents of target (document-space position of an element)"""
        for ch in node:
            M2 = mul(M, parse_transform(ch.get('transform')))
            if ch is target:
                found.append(M2)
                return True
            if self.walk_to(ch, target, M2, found):
                return True
        return False

    def sprite_frames(self, root, old_frames):
        frames = []
        for fg in root.iter():
            if fg.get('data-frame') is None:
                continue
            fr = []
            self.collect(fg, [1, 0, 0, 1, 0, 0], 1.0, fr, first=True)
            frames.append(fr)
        return frames

    def collect(self, node, M, mult, out, first=False, depth=0):
        for ch in node:
            t = local(ch.tag)
            if t in SKIP or depth > 30:
                continue
            _, op, hidden = style_of(ch, {})
            if hidden:
                continue
            M2 = mul(M, parse_transform(ch.get('transform')))
            raw = ch.get('data-raw')
            if t == 'use':
                M2 = mul(M2, [1, 0, 0, 1, float(ch.get('x', 0)), float(ch.get('y', 0))])
            if raw:
                pl = json.loads(raw)
                if not pl[3]:           # a normal placement: take its new position and opacity
                    pl[1] = [round(x, 6) for x in M2]
                    pl[2] = 1 if mult * op > 0.9999 else round(mult * op, 4)
                out.append(pl)
            if t in ('g', 'a'):
                self.collect(ch, M2, mult * op, out, depth=depth + 1)
            elif t != 'use':
                self.warn.append('a loose <%s> in a sprite frame was ignored (edit shapes in the shapes/ folder)' % t)


def load_svg(path):
    return ET.parse(path).getroot()


def cmd_import(everything):
    if not os.path.isdir(EXPORT):
        sys.exit('no export/ folder: run "export" first')
    man_path = os.path.join(EXPORT, '.manifest.json')
    manifest = json.load(open(man_path)) if os.path.exists(man_path) else {}
    src = os.path.join(ASSETS, 'assets.json')
    data = json.load(open(src))
    backup = os.path.join(EXPORT, '.assets.original.json')
    changed = []
    warns = []
    for sid in sorted(data['shapes'], key=int):
        p = 'shapes/shape_%s.svg' % sid
        fp = os.path.join(EXPORT, p)
        if not os.path.exists(fp) or (not everything and sha(fp) == manifest.get(p)):
            continue
        r = Reader(load_svg(fp))
        layers, b = r.shape_layers(r.root)
        data['shapes'][sid] = {'b': b, 'l': layers}
        changed.append(p); warns += ['%s: %s' % (p, w) for w in r.warn]
    for sid in sorted(data['sprites'], key=int):
        p = 'sprites/sprite_%s.svg' % sid
        fp = os.path.join(EXPORT, p)
        if not os.path.exists(fp) or (not everything and sha(fp) == manifest.get(p)):
            continue
        r = Reader(load_svg(fp))
        frames = r.sprite_frames(r.root, data['sprites'][sid]['f'])
        if not frames:
            warns.append('%s: no frame layers found, left as it was' % p)
            continue
        if len(frames) != len(data['sprites'][sid]['f']):
            warns.append('%s: now has %d frames (was %d); frame labels and sounds still point to the old frame numbers'
                         % (p, len(frames), len(data['sprites'][sid]['f'])))
        data['sprites'][sid]['f'] = frames
        changed.append(p); warns += ['%s: %s' % (p, w) for w in sorted(set(r.warn))]
    for name in data['sounds'].values():
        p = 'sounds/' + name
        fp = os.path.join(EXPORT, p)
        if os.path.exists(fp) and (everything or sha(fp) != manifest.get(p)):
            shutil.copy(fp, os.path.join(ASSETS, name))
            changed.append(p)
    if not changed:
        print('nothing changed')
        return
    if not os.path.exists(backup):
        shutil.copy(src, backup)
    with open(src, 'w') as f:
        json.dump(data, f, separators=(',', ':'))
    for p in changed:
        manifest[p] = sha(os.path.join(EXPORT, p))
    json.dump(manifest, open(man_path, 'w'))
    for p in changed:
        print('imported', p)
    for w in warns:
        print('warning:', w)
    print('done: reload the game page (Ctrl+F5)')


def main():
    a = sys.argv[1:]
    if a[:1] == ['export']:
        cmd_export('--force' in a)
    elif a[:1] == ['import']:
        cmd_import('--all' in a)
    else:
        print(__doc__)


main()
