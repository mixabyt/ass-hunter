"""Export the vector graphics of a SWF (shapes + sprite timelines) and its
sounds to a JSON file that the HTML5 client can draw on a <canvas>.

usage: python3 -I tools/swfassets.py game/asshunter.original.swf web/public/assets

Output:
  assets.json   { shapes: {id: {b:[x0,y0,x1,y1], l:[layer...]}},
                  sprites: {id: {f:[frame...], labels:{name:frameIndex}}},
                  sounds: {id: "snd_<id>.mp3"} }
  snd_<id>.mp3  event sounds (DefineSound, MP3 only)

A layer is {t:'f', s:style, d:svgPath} (fill) or {t:'l', w:width, c:color, d:svgPath}.
A style is {k:'s', c:'rgba(..)'} or {k:'lg'|'rg', m:[a,b,c,d,e,f], g:[[ratio,'rgba'],...]}.
A frame is a list of placements [charId, [a,b,c,d,e,f], alphaMul, clipDepth, depth, name, colorAdd?]
in depth order. All coordinates are pixels (twips / 20).
"""
import sys, os, json, struct
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import swfdis


class Bits:
    def __init__(self, b, off):
        self.b = b; self.pos = off * 8

    def u(self, n):
        v = 0
        for _ in range(n):
            byte = self.b[self.pos >> 3]
            v = (v << 1) | ((byte >> (7 - (self.pos & 7))) & 1)
            self.pos += 1
        return v

    def s(self, n):
        if n == 0:
            return 0
        v = self.u(n)
        if v & (1 << (n - 1)):
            v -= 1 << n
        return v

    def align(self):
        self.pos = (self.pos + 7) & ~7

    @property
    def byte(self):
        return self.pos >> 3


def read_rect(bb):
    n = bb.u(5)
    return [bb.s(n) / 20, bb.s(n) / 20, bb.s(n) / 20, bb.s(n) / 20]  # xmin xmax ymin ymax


def read_matrix(bb):
    a = d = 1.0; b_ = c = 0.0
    if bb.u(1):
        n = bb.u(5); a = bb.s(n) / 65536; d = bb.s(n) / 65536
    if bb.u(1):
        n = bb.u(5); b_ = bb.s(n) / 65536; c = bb.s(n) / 65536
    n = bb.u(5)
    tx = bb.s(n) / 20; ty = bb.s(n) / 20
    bb.align()
    return [round(a, 5), round(b_, 5), round(c, 5), round(d, 5), round(tx, 2), round(ty, 2)]


def read_cxform(bb, alpha):
    has_add = bb.u(1); has_mult = bb.u(1); n = bb.u(4)
    k = 4 if alpha else 3
    mult = [256] * 4; add = [0] * 4
    if has_mult:
        for i in range(k): mult[i] = bb.s(n)
    if has_add:
        for i in range(k): add[i] = bb.s(n)
    bb.align()
    return mult, add


def rgba(r, g, b, a=255):
    if a == 255:
        return '#%02x%02x%02x' % (r, g, b)
    return 'rgba(%d,%d,%d,%.3f)' % (r, g, b, a / 255)


def read_color(b, p, alpha):
    if alpha:
        return rgba(*b[p:p + 4]), p + 4
    return rgba(*b[p:p + 3]), p + 3


def read_fillstyles(b, p, shape_ver):
    alpha = shape_ver >= 3
    n = b[p]; p += 1
    if n == 0xFF and shape_ver >= 2:
        n = struct.unpack_from('<H', b, p)[0]; p += 2
    styles = []
    for _ in range(n):
        t = b[p]; p += 1
        if t == 0x00:
            c, p = read_color(b, p, alpha)
            styles.append({'k': 's', 'c': c})
        elif t in (0x10, 0x12, 0x13):
            bb = Bits(b, p); m = read_matrix(bb); p = bb.byte
            hdr = b[p]; p += 1
            cnt = hdr & 0x0F
            g = []
            for _ in range(cnt):
                ratio = b[p]; p += 1
                c, p = read_color(b, p, alpha)
                g.append([round(ratio / 255, 4), c])
            if t == 0x13:
                p += 2  # focal point (shape4 only)
            styles.append({'k': 'lg' if t == 0x10 else 'rg', 'm': m, 'g': g})
        elif 0x40 <= t <= 0x43:
            p += 2
            bb = Bits(b, p); read_matrix(bb); p = bb.byte
            styles.append({'k': 's', 'c': 'rgba(0,0,0,0)'})  # no bitmaps in this game
        else:
            raise ValueError('fill type %x' % t)
    return styles, p


def read_linestyles(b, p, shape_ver):
    alpha = shape_ver >= 3
    n = b[p]; p += 1
    if n == 0xFF:
        n = struct.unpack_from('<H', b, p)[0]; p += 2
    styles = []
    for _ in range(n):
        w = struct.unpack_from('<H', b, p)[0] / 20; p += 2
        c, p = read_color(b, p, alpha)
        styles.append({'w': max(w, 0.05), 'c': c})
    return styles, p


def fmt(v):
    s = ('%.2f' % v).rstrip('0').rstrip('.')
    return s if s not in ('-0', '') else '0'


def build_paths(segs):
    """segs: list of (start(x,y), end(x,y), ctrl or None) in twips; chain into contours."""
    from collections import defaultdict
    by_start = defaultdict(list)
    for i, s in enumerate(segs):
        by_start[s[0]].append(i)
    used = [False] * len(segs)
    out = []
    for i in range(len(segs)):
        if used[i]:
            continue
        used[i] = True
        s = segs[i]
        start = s[0]
        parts = ['M%s %s' % (fmt(start[0] / 20), fmt(start[1] / 20))]
        cur = s
        while True:
            a, e, c = cur
            if c is None:
                parts.append('L%s %s' % (fmt(e[0] / 20), fmt(e[1] / 20)))
            else:
                parts.append('Q%s %s %s %s' % (fmt(c[0] / 20), fmt(c[1] / 20), fmt(e[0] / 20), fmt(e[1] / 20)))
            if e == start:
                parts.append('Z')
                break
            nxt = None
            for j in by_start.get(e, ()):
                if not used[j]:
                    nxt = j; break
            if nxt is None:
                break
            used[nxt] = True
            cur = segs[nxt]
        out.append(''.join(parts))
    return ''.join(out)


def parse_shape(b, body, ln, code):
    shape_ver = {2: 1, 22: 2, 32: 3, 83: 4}[code]
    sid = struct.unpack_from('<H', b, body)[0]
    bb = Bits(b, body + 2)
    r = read_rect(bb); bb.align()
    p = bb.byte
    if code == 83:
        bb = Bits(b, p); read_rect(bb); bb.align(); p = bb.byte + 1
    fills, p = read_fillstyles(b, p, shape_ver)
    lines, p = read_linestyles(b, p, shape_ver)
    bb = Bits(b, p)
    nfb = bb.u(4); nlb = bb.u(4)
    layers = []
    x = y = 0
    f0 = f1 = ln_ = 0
    fill_segs = {}; line_segs = {}

    def flush():
        for idx in sorted(fill_segs):
            if 0 < idx <= len(fills):
                layers.append({'t': 'f', 's': fills[idx - 1], 'd': build_paths(fill_segs[idx])})
        for idx in sorted(line_segs):
            if 0 < idx <= len(lines):
                d = []
                last = None
                for a, e, c in line_segs[idx]:
                    if a != last:
                        d.append('M%s %s' % (fmt(a[0] / 20), fmt(a[1] / 20)))
                    if c is None:
                        d.append('L%s %s' % (fmt(e[0] / 20), fmt(e[1] / 20)))
                    else:
                        d.append('Q%s %s %s %s' % (fmt(c[0] / 20), fmt(c[1] / 20), fmt(e[0] / 20), fmt(e[1] / 20)))
                    last = e
                layers.append({'t': 'l', 'w': lines[idx - 1]['w'], 'c': lines[idx - 1]['c'], 'd': ''.join(d)})
        fill_segs.clear(); line_segs.clear()

    def add(a, e, c):
        if f1:
            fill_segs.setdefault(f1, []).append((a, e, c))
        if f0:
            fill_segs.setdefault(f0, []).append((e, a, c))
        if ln_:
            line_segs.setdefault(ln_, []).append((a, e, c))

    while True:
        if bb.u(1) == 0:
            flags = bb.u(5)
            if flags == 0:
                break
            if flags & 1:
                n = bb.u(5); x = bb.s(n); y = bb.s(n)
            if flags & 2:
                f0 = bb.u(nfb)
            if flags & 4:
                f1 = bb.u(nfb)
            if flags & 8:
                ln_ = bb.u(nlb)
            if flags & 16:
                flush()
                bb.align()
                fills, q = read_fillstyles(b, bb.byte, shape_ver)
                lines, q = read_linestyles(b, q, shape_ver)
                bb = Bits(b, q)
                nfb = bb.u(4); nlb = bb.u(4)
        else:
            if bb.u(1):  # straight
                n = bb.u(4) + 2
                if bb.u(1):
                    dx = bb.s(n); dy = bb.s(n)
                elif bb.u(1):
                    dx = 0; dy = bb.s(n)
                else:
                    dx = bb.s(n); dy = 0
                a = (x, y); x += dx; y += dy
                add(a, (x, y), None)
            else:
                n = bb.u(4) + 2
                cx = x + bb.s(n); cy = y + bb.s(n)
                ex = cx + bb.s(n); ey = cy + bb.s(n)
                a = (x, y); x, y = ex, ey
                add(a, (x, y), (cx, cy))
    flush()
    return sid, {'b': [r[0], r[2], r[1], r[3]], 'l': layers}


def parse_timeline(b, start, end, ver):
    """returns (frames, labels): each frame = list of placements in depth order"""
    disp = {}
    frames = []; labels = {}; acts = {}; snds = {}
    for code, off, hl, ln in swfdis.iter_tags(b, start, end):
        body = off + hl
        if code == 12:  # DoAction: keep simple timeline control (first goto / stop)
            o = []
            swfdis.disasm(b, body, body + ln, o)
            for line in o:
                op = line.split(': ', 1)[-1].strip()
                if op.startswith('GotoFrame '):
                    acts[len(frames)] = ['g', int(op.split()[1])]; break
                if op == 'Stop':
                    acts[len(frames)] = ['s']; break
        elif code == 15:  # StartSound
            snds.setdefault(len(frames), []).append(struct.unpack_from('<H', b, body)[0])
        if code == 1:
            frames.append([disp[d] for d in sorted(disp)])
        elif code == 43:
            labels[swfdis.cstr(b, body)[0]] = len(frames)
        elif code == 28:  # RemoveObject2
            disp.pop(struct.unpack_from('<H', b, body)[0], None)
        elif code == 5:  # RemoveObject
            disp.pop(struct.unpack_from('<H', b, body + 2)[0], None)
        elif code == 4:  # PlaceObject
            cid, depth = struct.unpack_from('<HH', b, body)
            bb = Bits(b, body + 4); m = read_matrix(bb)
            disp[depth] = [cid, m, 1, 0, depth, '', None]
        elif code == 26:  # PlaceObject2
            flags = b[body]; depth = struct.unpack_from('<H', b, body + 1)[0]
            p = body + 3
            old = disp.get(depth)
            ent = list(old) if (old and flags & 1) else [0, [1, 0, 0, 1, 0, 0], 1, 0, depth, '', None]
            if flags & 2:
                cid = struct.unpack_from('<H', b, p)[0]; p += 2
                if not (flags & 1) or not old or old[0] != cid:
                    ent = [cid, [1, 0, 0, 1, 0, 0], 1, 0, depth, '', None]
                    if old and flags & 1:
                        ent[1] = old[1]; ent[2] = old[2]
            if flags & 4:
                bb = Bits(b, p); ent[1] = read_matrix(bb); p = bb.byte
            if flags & 8:
                bb = Bits(b, p); mult, add = read_cxform(bb, True); p = bb.byte
                ent[2] = round(max(0, min(1, mult[3] / 256 + add[3] / 255)), 3)
                if any(add[:3]) or any(m != 256 for m in mult[:3]):
                    ent[6] = [mult[:3], add[:3]]
                else:
                    ent[6] = None
            if flags & 16:
                p += 2
            if flags & 32:
                ent[5], p = swfdis.cstr(b, p)
            if flags & 64:
                ent[3] = struct.unpack_from('<H', b, p)[0]; p += 2
            if ent[0]:
                disp[depth] = ent
    return frames, labels, acts, snds


def main():
    src, outdir = sys.argv[1], sys.argv[2]
    os.makedirs(outdir, exist_ok=True)
    ver, b = swfdis.load(src)
    r = swfdis.rect_len(b, 0)
    start = r + 4
    shapes = {}; sprites = {}; sounds = {}
    for code, off, hl, ln in swfdis.iter_tags(b, start, len(b)):
        body = off + hl
        if code in (2, 22, 32, 83):
            sid, sh = parse_shape(b, body, ln, code)
            shapes[sid] = sh
        elif code == 39:
            sid, fc = struct.unpack_from('<HH', b, body)
            frames, labels, acts, snds = parse_timeline(b, body + 4, body + ln, ver)
            sprites[sid] = {'f': frames, 'labels': labels, 'a': acts, 'snd': snds}
        elif code == 14:  # DefineSound
            sid = struct.unpack_from('<H', b, body)[0]
            fmt_ = b[body + 2] >> 4
            if fmt_ == 2:  # MP3: SoundSampleCount(4) + SeekSamples(2)
                data = b[body + 2 + 1 + 4 + 2: body + ln]
                name = 'snd_%d.mp3' % sid
                open(os.path.join(outdir, name), 'wb').write(data)
                sounds[sid] = name
    frames, labels, acts, snds = parse_timeline(b, start, len(b), ver)
    sprites[0] = {'f': frames, 'labels': labels, 'a': acts, 'snd': snds}
    json.dump({'shapes': shapes, 'sprites': sprites, 'sounds': sounds},
              open(os.path.join(outdir, 'assets.json'), 'w'), separators=(',', ':'))
    print('shapes', len(shapes), 'sprites', len(sprites), 'sounds', len(sounds))


if __name__ == '__main__':
    main()
