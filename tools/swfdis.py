"""Minimal SWF (AS1/AS2) parser + action disassembler."""
import sys, zlib, struct

def load(path):
    d = open(path, 'rb').read()
    sig = d[:3]
    ver = d[3]
    if sig == b'CWS':
        body = zlib.decompress(d[8:])
    elif sig == b'FWS':
        body = d[8:]
    else:
        raise ValueError(sig)
    return ver, body

def rect_len(b, off):
    nbits = b[off] >> 3
    total = 5 + nbits * 4
    return (total + 7) // 8

def iter_tags(b, off, end):
    while off < end:
        hdr = struct.unpack_from('<H', b, off)
        code = hdr[0] >> 6
        ln = hdr[0] & 0x3f
        hlen = 2
        if ln == 0x3f:
            ln = struct.unpack_from('<I', b, off + 2)[0]
            hlen = 6
        yield code, off, hlen, ln
        off += hlen + ln
        if code == 0:
            break

ACTION_NAMES = {
 0x04:'NextFrame',0x05:'PrevFrame',0x06:'Play',0x07:'Stop',0x08:'ToggleQuality',0x09:'StopSounds',
 0x0A:'Add',0x0B:'Subtract',0x0C:'Multiply',0x0D:'Divide',0x0E:'Equals',0x0F:'Less',0x10:'And',0x11:'Or',0x12:'Not',
 0x13:'StringEquals',0x14:'StringLength',0x15:'StringExtract',0x17:'Pop',0x18:'ToInteger',0x1C:'GetVariable',0x1D:'SetVariable',
 0x20:'SetTarget2',0x21:'StringAdd',0x22:'GetProperty',0x23:'SetProperty',0x24:'CloneSprite',0x25:'RemoveSprite',0x26:'Trace',
 0x27:'StartDrag',0x28:'EndDrag',0x29:'StringLess',0x2A:'Throw',0x2B:'CastOp',0x2C:'ImplementsOp',0x30:'RandomNumber',
 0x31:'MBStringLength',0x32:'CharToAscii',0x33:'AsciiToChar',0x34:'GetTime',0x35:'MBStringExtract',0x36:'MBCharToAscii',0x37:'MBAsciiToChar',
 0x3A:'Delete',0x3B:'Delete2',0x3C:'DefineLocal',0x3D:'CallFunction',0x3E:'Return',0x3F:'Modulo',0x40:'NewObject',0x41:'DefineLocal2',
 0x42:'InitArray',0x43:'InitObject',0x44:'TypeOf',0x45:'TargetPath',0x46:'Enumerate',0x47:'Add2',0x48:'Less2',0x49:'Equals2',
 0x4A:'ToNumber',0x4B:'ToString',0x4C:'PushDuplicate',0x4D:'StackSwap',0x4E:'GetMember',0x4F:'SetMember',0x50:'Increment',0x51:'Decrement',
 0x52:'CallMethod',0x53:'NewMethod',0x54:'InstanceOf',0x55:'Enumerate2',0x60:'BitAnd',0x61:'BitOr',0x62:'BitXor',0x63:'BitLShift',
 0x64:'BitRShift',0x65:'BitURShift',0x66:'StrictEquals',0x67:'Greater',0x68:'StringGreater',0x69:'Extends',
 0x81:'GotoFrame',0x83:'GetURL',0x87:'StoreRegister',0x88:'ConstantPool',0x8A:'WaitForFrame',0x8B:'SetTarget',0x8C:'GoToLabel',
 0x8D:'WaitForFrame2',0x8E:'DefineFunction2',0x8F:'Try',0x94:'With',0x96:'Push',0x99:'Jump',0x9A:'GetURL2',0x9B:'DefineFunction',
 0x9D:'If',0x9E:'Call',0x9F:'GotoFrame2',
}

def cstr(b, o):
    e = b.index(0, o)
    return b[o:e].decode('latin1'), e + 1

def parse_push(data, pool):
    vals = []
    o = 0
    while o < len(data):
        t = data[o]; o += 1
        if t == 0:
            s, o = cstr(data, o); vals.append(repr(s))
        elif t == 1:
            vals.append(str(struct.unpack_from('<f', data, o)[0])); o += 4
        elif t == 2: vals.append('null')
        elif t == 3: vals.append('undefined')
        elif t == 4: vals.append('r%d' % data[o]); o += 1
        elif t == 5: vals.append('true' if data[o] else 'false'); o += 1
        elif t == 6:
            hi, lo = struct.unpack_from('<II', data, o); o += 8
            vals.append(repr(struct.unpack('<d', struct.pack('<II', lo, hi))[0]))
        elif t == 7: vals.append('int:%d' % struct.unpack_from('<i', data, o)[0]); o += 4
        elif t == 8:
            i = data[o]; o += 1; vals.append('c%d:%r' % (i, pool[i] if i < len(pool) else '?'))
        elif t == 9:
            i = struct.unpack_from('<H', data, o)[0]; o += 2; vals.append('c%d:%r' % (i, pool[i] if i < len(pool) else '?'))
        else:
            vals.append('?type%d' % t); break
    return vals

def disasm(b, start, end, out, indent='', pool=None):
    """Disassemble actions in b[start:end]. Returns pool."""
    if pool is None: pool = []
    o = start
    while o < end:
        code = b[o]
        if code == 0:
            out.append('%s%06x: End' % (indent, o)); o += 1
            break
        ln = 0; data = b''
        if code >= 0x80:
            ln = struct.unpack_from('<H', b, o + 1)[0]
            data = b[o + 3:o + 3 + ln]
            nxt = o + 3 + ln
        else:
            nxt = o + 1
        name = ACTION_NAMES.get(code, 'op%02x' % code)
        arg = ''
        if code == 0x88:
            n = struct.unpack_from('<H', data, 0)[0]; p = 2; pool = []
            for _ in range(n):
                s, p = cstr(data, p); pool.append(s)
            arg = ' [%d entries]' % n
        elif code == 0x96:
            arg = ' ' + ', '.join(parse_push(data, pool))
        elif code in (0x99, 0x9D):
            off = struct.unpack_from('<h', data, 0)[0]
            arg = ' %+d -> %06x' % (off, nxt + off)
        elif code == 0x87:
            arg = ' r%d' % data[0]
        elif code == 0x8C:
            arg = ' ' + cstr(data, 0)[0]
        elif code == 0x81:
            arg = ' %d' % struct.unpack_from('<H', data, 0)[0]
        elif code == 0x83:
            a, p = cstr(data, 0); t, p = cstr(data, p); arg = ' %r %r' % (a, t)
        elif code == 0x9B:
            fn, p = cstr(data, 0)
            np_ = struct.unpack_from('<H', data, p)[0]; p += 2
            params = []
            for _ in range(np_):
                s, p = cstr(data, p); params.append(s)
            csize = struct.unpack_from('<H', data, p)[0]
            arg = ' %s(%s) size=%d' % (fn, ','.join(params), csize)
        elif code == 0x8E:
            fn, p = cstr(data, 0)
            np_ = struct.unpack_from('<H', data, p)[0]; p += 2
            regc = data[p]; p += 1; p += 2
            params = []
            for _ in range(np_):
                r = data[p]; p += 1; s, p = cstr(data, p); params.append('r%d=%s' % (r, s))
            csize = struct.unpack_from('<H', data, p)[0]
            arg = ' %s(%s) regs=%d size=%d' % (fn, ','.join(params), regc, csize)
        elif code == 0x94:
            arg = ' size=%d' % struct.unpack_from('<H', data, 0)[0]
        out.append('%s%06x: %s%s' % (indent, o, name, arg))
        o = nxt
    return pool

CLIP_EVENTS = None

def handle_place_actions(b, off, ln, ver, out):
    # PlaceObject2 with clip actions
    p = off
    flags = b[p]; p += 1
    depth = struct.unpack_from('<H', b, p)[0]; p += 2
    if not (flags & 0x80):
        return
    if flags & 0x02: p += 2  # char id
    if flags & 0x04:  # matrix
        bp = p * 8
        def rb(n):
            nonlocal bp
            v = 0
            for _ in range(n):
                v = (v << 1) | ((b[bp >> 3] >> (7 - (bp & 7))) & 1); bp += 1
            return v
        if rb(1): n = rb(5); rb(n); rb(n)
        if rb(1): n = rb(5); rb(n); rb(n)
        n = rb(5); rb(n); rb(n)
        p = (bp + 7) // 8
    if flags & 0x08:  # cxform with alpha
        bp = p * 8
        def rb2(n):
            nonlocal bp
            v = 0
            for _ in range(n):
                v = (v << 1) | ((b[bp >> 3] >> (7 - (bp & 7))) & 1); bp += 1
            return v
        ha = rb2(1); hm = rb2(1); n = rb2(4)
        if hm: [rb2(n) for _ in range(4)]
        if ha: [rb2(n) for _ in range(4)]
        p = (bp + 7) // 8
    if flags & 0x10: p += 2
    name = None
    if flags & 0x20: name, p = cstr(b, p)
    if flags & 0x40: p += 2
    out.append('  PlaceObject2 depth=%d name=%s' % (depth, name))
    p += 2  # reserved
    p += 4 if ver >= 6 else 2  # all event flags
    while True:
        if ver >= 6:
            ev = struct.unpack_from('<I', b, p)[0]; p += 4
        else:
            ev = struct.unpack_from('<H', b, p)[0]; p += 2
        if ev == 0: break
        sz = struct.unpack_from('<I', b, p)[0]; p += 4
        keycode = None
        if ev & 0x00020000:  # ClipEventKeyPress (bit in 32-bit layout)
            keycode = b[p]; p += 1; sz -= 1
        out.append('   onClipEvent flags=%08x key=%s actions@%06x len=%d' % (ev, keycode, p, sz))
        disasm(b, p, p + sz, out, indent='     ')
        p += sz

def walk(b, start, end, ver, out, ctx='root'):
    for code, off, hlen, ln in iter_tags(b, start, end):
        body = off + hlen
        if code == 12:  # DoAction
            out.append('[%s] DoAction @%06x len=%d' % (ctx, body, ln))
            disasm(b, body, body + ln, out, indent='  ')
        elif code == 59:  # DoInitAction
            sid = struct.unpack_from('<H', b, body)[0]
            out.append('[%s] DoInitAction sprite=%d @%06x' % (ctx, sid, body))
            disasm(b, body + 2, body + ln, out, indent='  ')
        elif code == 26:
            o2 = []
            handle_place_actions(b, body, ln, ver, o2)
            if o2:
                out.append('[%s] PlaceObject2 @%06x' % (ctx, body))
                out.extend(o2)
        elif code == 39:  # DefineSprite
            sid = struct.unpack_from('<H', b, body)[0]
            walk(b, body + 4, body + ln, ver, out, ctx='sprite%d' % sid)
        elif code == 1:
            pass
        elif code == 43:
            out.append('[%s] FrameLabel %s' % (ctx, cstr(b, body)[0]))
        elif code == 34 or code == 7:  # DefineButton2 / DefineButton
            sid = struct.unpack_from('<H', b, body)[0]
            if code == 34:
                aoff = struct.unpack_from('<H', b, body + 3)[0]
                if aoff:
                    p = body + 3 + aoff
                    while True:
                        clen, cond = struct.unpack_from('<HH', b, p)
                        out.append('[button%d] cond=%04x keycode=%d @%06x' % (sid, cond, cond >> 9, p + 4))
                        e = p + clen if clen else body + ln
                        disasm(b, p + 4, e, out, indent='  ')
                        if not clen: break
                        p += clen

def main():
    ver, b = load(sys.argv[1])
    # header: rect + frame rate (2) + frame count (2)
    r = rect_len(b, 0)
    start = r + 4
    out = ['SWF version %d, body %d bytes' % (ver, len(b))]
    walk(b, start, len(b), ver, out)
    print('\n'.join(out))

if __name__ == '__main__':
    main()
