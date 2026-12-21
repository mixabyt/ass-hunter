"""Patch Ass Hunter controls: WASD movement, R reload, Space fire,
and fix 'stuck after turning' bug by deriving direction from held keys
every frame instead of resetting to 'stop' on any key release.

usage: python3 -I patch_controls.py in.swf out.swf
"""
import sys, struct, zlib, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import swfdis

# ---------- tiny AS1/AS2 assembler ----------
class Asm:
    def __init__(self):
        self.items = []   # ('raw', bytes) | ('br', opcode, label) | ('label', name)
    def raw(self, b): self.items.append(('raw', b)); return self
    def op(self, code): return self.raw(bytes([code]))
    def push(self, *vals):
        d = b''
        for v in vals:
            if v is None:
                d += b'\x03'
            elif isinstance(v, bool):
                d += bytes([5, 1 if v else 0])
            elif isinstance(v, int):
                d += b'\x07' + struct.pack('<i', v)
            elif isinstance(v, float):
                hi_lo = struct.pack('<d', v)
                d += b'\x06' + hi_lo[4:] + hi_lo[:4]
            elif isinstance(v, str):
                d += b'\x00' + v.encode('latin1') + b'\x00'
            else:
                raise TypeError(v)
        return self.raw(b'\x96' + struct.pack('<H', len(d)) + d)
    def label(self, n): self.items.append(('label', n)); return self
    def jump(self, n): self.items.append(('br', 0x99, n)); return self
    def iff(self, n): self.items.append(('br', 0x9D, n)); return self
    # helpers
    def getvar(self, name): return self.push(name).op(0x1C)
    def setvar(self): return self.op(0x1D)
    def getmember(self): return self.op(0x4E)
    def callmethod(self): return self.op(0x52)
    def pop(self): return self.op(0x17)
    def eq(self): return self.op(0x49)
    def not_(self): return self.op(0x12)
    def deffunc(self, params, body):
        """push an anonymous AS1 function (DefineFunction) built from Asm body"""
        code = body.build(end=False)
        d = b'\x00' + struct.pack('<H', len(params))
        for prm in params: d += prm.encode('latin1') + b'\x00'
        d += struct.pack('<H', len(code))
        return self.raw(b'\x9b' + struct.pack('<H', len(d)) + d + code)
    def build(self, end=True):
        # pass 1: positions
        pos = 0; labels = {}
        for it in self.items:
            if it[0] == 'label': labels[it[1]] = pos
            elif it[0] == 'raw': pos += len(it[1])
            else: pos += 5
        out = b''; pos = 0
        for it in self.items:
            if it[0] == 'raw':
                out += it[1]; pos += len(it[1])
            elif it[0] == 'br':
                pos += 5
                off = labels[it[2]] - pos
                out += bytes([it[1]]) + struct.pack('<Hh', 2, off)
        return out + (b'\x00' if end else b'')

def hunter(a):
    """push _root.hunter"""
    return a.getvar('_root').push('hunter').getmember()

def key_isdown(a, code):
    """push Key.isDown(code)"""
    return a.push(code, 1).getvar('Key').push('isDown').callmethod()

def if_not_skip(a, lbl):
    """consume bool on stack; jump to lbl if false"""
    return a.not_().iff(lbl)

MOVE = [  # (keycode, direction); later entries win when several are held
    (68, 'rotate_right'),  # D
    (65, 'rotate_left'),   # A
    (83, 'backwards'),     # S
    (87, 'forwards'),      # W
]
KEY_FIRE = 32   # Space
KEY_RELOAD = 82 # R

def build_keydown():
    a = Asm()
    # k = Key.getCode()
    a.push('k', 0).getvar('Key').push('getCode').callmethod().setvar()
    # remember last pressed movement key (always, even while firing)
    for i, (code, d) in enumerate(MOVE):
        a.getvar('k').push(code).eq()
        if_not_skip(a, 'm%d' % i)
        a.push('kb_key', code).setvar()
        a.push('kb_dir', d).setvar()
        a.label('m%d' % i)
    if os.environ.get('DEBUG_TRACE'):
        for i, side in enumerate(['left', 'right', 'up', 'down']):
            a.getvar('k').push(49 + i).eq()
            if_not_skip(a, 'cheat%d' % i)
            a.getvar('_root').push('entry_point', side).op(0x4F)
            a.push('new_level', 1).getvar('_root').push('gotoAndPlay').callmethod().pop()
            a.label('cheat%d' % i)
    if os.environ.get('DEBUG_TRACE'):
        a.getvar('k').push(53).eq()
        if_not_skip(a, 'cheatlives')
        a.getvar('_root').push('num_lives', 3).op(0x4F)
        a.push(0).getvar('_root').push('displayLives').callmethod().pop()
        a.label('cheatlives')
        a.getvar('k').push(54).eq()
        if_not_skip(a, 'cheatover')
        a.getvar('_root').push('num_lives', 1).op(0x4F)
        a.push(100, 100, 2).getvar('_root').push('nextLife').callmethod().pop()
        a.label('cheatover')
    emit_restart_level(a)
    # if (_root.hunter.direction != 'dead' && !_root.firing) { fire / reload }
    hunter(a).push('direction').getmember().push('dead').eq()
    a.iff('end')
    a.getvar('_root').push('firing').getmember()
    a.iff('end')
    a.getvar('k').push(KEY_FIRE).eq()
    if_not_skip(a, 'nofire')
    a.push(0).getvar('_root').push('Trigger_Fire').callmethod().pop()
    a.label('nofire')
    a.getvar('k').push(KEY_RELOAD).eq()
    if_not_skip(a, 'end')
    a.push(0).getvar('_root').push('reload').callmethod().pop()
    a.label('end')
    return a.build()

GRACE_MS = 2500

def build_grace_hook(a):
    """Wrap nude_object.prototype.mHitTest: no kill during the grace window."""
    a.push('kbN').getvar('_root').push('nude_object').getmember().push('prototype').getmember().setvar()
    a.getvar('kbN').push('mHitTest').getmember().op(0x44).push('function').eq()
    if_not_skip(a, 'nograce')
    a.getvar('kbN').push('kb_origHit').getmember().op(0x44).push('undefined').eq()
    if_not_skip(a, 'nograce')
    a.getvar('kbN').push('kb_origHit').getvar('kbN').push('mHitTest').getmember().op(0x4F)
    f = Asm()
    f.op(0x34).getvar('_root').push('kb_grace').getmember().op(0x48)  # getTimer() < _root.kb_grace
    f.iff('hit')  # in grace -> skip the hit test
    f.push(0).getvar('this').push('kb_origHit').callmethod().pop()
    f.label('hit')
    a.getvar('kbN').push('mHitTest').deffunc([], f).op(0x4F)
    a.label('nograce')

def build_spawn_hook(a):
    """Once per hunter_object prototype: wrap mPlace so that after a (re)spawn
    on a map edge the hunter faces into the map instead of keeping the rotation
    from the previous level (which made him walk on the spot into the edge)."""
    # P = _root.hunter_object.prototype
    a.push('kbP').getvar('_root').push('hunter_object').getmember().push('prototype').getmember().setvar()
    # if (P.mPlace == undefined) skip   (not in game yet)
    a.getvar('kbP').push('mPlace').getmember().op(0x44).push('function').eq()  # typeof
    if_not_skip(a, 'nohook')
    # if (P.kb_origPlace != undefined) skip  (already hooked)
    a.getvar('kbP').push('kb_origPlace').getmember().op(0x44).push('undefined').eq()
    if_not_skip(a, 'nohook')
    # P.kb_origPlace = P.mPlace
    a.getvar('kbP').push('kb_origPlace').getvar('kbP').push('mPlace').getmember().op(0x4F)
    # P.mPlace = function(my_x, my_y) {...}
    f = Asm()
    # this.kb_origPlace(my_x, my_y)
    f.getvar('my_y').getvar('my_x').push(2).getvar('this').push('kb_origPlace').callmethod().pop()
    f.push('kb_r', -1).setvar()
    # left edge -> face right (180)
    f.getvar('my_x').push(11).op(0x48)               # my_x < 11
    if_not_skip(f, 'l1'); f.push('kb_r', 180).setvar(); f.label('l1')
    # right edge -> face left (0)
    f.getvar('my_x').getvar('_root').push('x_bound').getmember().push(11).op(0x0B).op(0x67)  # my_x > x_bound-11
    if_not_skip(f, 'l2'); f.push('kb_r', 0).setvar(); f.label('l2')
    # top edge -> face down (270)
    f.getvar('my_y').push(11).op(0x48)
    if_not_skip(f, 'l3'); f.push('kb_r', 270).setvar(); f.label('l3')
    # bottom edge -> face up (90)
    f.getvar('my_y').getvar('_root').push('y_bound').getmember().push(11).op(0x0B).op(0x67)
    if_not_skip(f, 'l4'); f.push('kb_r', 90).setvar(); f.label('l4')
    # if (kb_r != -1) { this.rotation = kb_r; _root.hunter_instance._rotation = kb_r; }
    f.getvar('kb_r').push(-1).eq()
    f.iff('fend')
    f.getvar('this').push('rotation').getvar('kb_r').op(0x4F)
    f.getvar('_root').push('hunter_instance').getmember().push('_rotation').getvar('kb_r').op(0x4F)
    f.label('fend')
    # attackers can't hurt the hunter for a moment after he (re)appears:
    # some maps hide an attacker right next to the entry point
    f.getvar('_root').push('kb_grace').op(0x34).push(GRACE_MS).op(0x47).op(0x4F)
    a.getvar('kbP').push('mPlace').deffunc(['my_x', 'my_y'], f).op(0x4F)
    a.label('nohook')

# ---------- nude (attacker) obstacle avoidance ----------
SETMEMBER, DEFLOCAL, RETURN, LESS, GREATER, MUL, ADD, SUB = 0x4F, 0x3C, 0x3E, 0x48, 0x67, 0x0C, 0x47, 0x0B
DETOUR_FRAMES = 6
EDGE_MARGIN = 12
STUCK_FRAMES = 6

def this_get(f, prop):
    return f.getvar('this').push(prop).getmember()

def math1(f, fn):
    """value on stack -> Math.fn(value)"""
    return f.push(1).getvar('Math').push(fn).callmethod()

def build_nude_try():
    """kb_try(dx, dy): one step of the original mDisplay towards a fake target
    in direction (dx,dy), reusing the game's own obstacle test. Returns true if moved."""
    f = Asm()
    f.push('ox'); this_get(f, 'origin_x'); f.op(DEFLOCAL)
    f.push('oy'); this_get(f, 'origin_y'); f.op(DEFLOCAL)
    f.push('h').getvar('_root').push('hunter').getmember().op(DEFLOCAL)
    f.push('hx').getvar('h').push('origin_x').getmember().op(DEFLOCAL)
    f.push('hy').getvar('h').push('origin_y').getmember().op(DEFLOCAL)
    f.getvar('h').push('origin_x').getvar('ox').getvar('dx').push(1000).op(MUL).op(ADD).push(0.5).op(ADD).op(SETMEMBER)
    f.getvar('h').push('origin_y').getvar('oy').getvar('dy').push(1000).op(MUL).op(ADD).push(0.5).op(ADD).op(SETMEMBER)
    f.push(0).getvar('this').push('kb_origDisplay').callmethod().pop()
    f.getvar('h').push('origin_x').getvar('hx').op(SETMEMBER)
    f.getvar('h').push('origin_y').getvar('hy').op(SETMEMBER)
    # unchanged position -> blocked
    this_get(f, 'origin_x'); f.getvar('ox').eq().not_().iff('moved')
    this_get(f, 'origin_y'); f.getvar('oy').eq().not_().iff('moved')
    f.push(False).op(RETURN)
    f.label('moved')
    # do not walk out of the map (moving back in from outside is fine)
    for i, (axis, o, lo) in enumerate([('origin_x', 'ox', True), ('origin_y', 'oy', True),
                                        ('origin_x', 'ox', False), ('origin_y', 'oy', False)]):
        bound = 'x_bound' if axis == 'origin_x' else 'y_bound'
        if lo:   # new < margin && new < old
            this_get(f, axis); f.push(EDGE_MARGIN).op(LESS).not_().iff('in%d' % i)
            this_get(f, axis); f.getvar(o).op(LESS).iff('out')
        else:    # new > bound-margin && new > old
            this_get(f, axis); f.getvar('_root').push(bound).getmember().push(EDGE_MARGIN).op(SUB).op(GREATER).not_().iff('in%d' % i)
            this_get(f, axis); f.getvar(o).op(GREATER).iff('out')
        f.label('in%d' % i)
    f.push(True).op(RETURN)
    f.label('out')
    f.getvar('this').push('origin_x').getvar('ox').op(SETMEMBER)
    f.getvar('this').push('origin_y').getvar('oy').op(SETMEMBER)
    # setProperty(instance, _x/_y) ; values pushed before switching target
    f.push('', 1).getvar('oy').push('', 0).getvar('ox')
    this_get(f, 'instance_name').op(0x20)          # SetTarget2
    f.op(0x23).op(0x23)                             # SetProperty x2
    f.raw(b'\x8b\x01\x00\x00')                      # SetTarget ''
    f.push(False).op(RETURN)
    return f

def try_cand(f, tag, cx, cy, side_after=None):
    """cx/cy: callables pushing the candidate components"""
    f.push('c1'); cx(); f.op(DEFLOCAL)
    f.push('c2'); cy(); f.op(DEFLOCAL)
    f.getvar('c2').getvar('c1').push(2).getvar('this').push('kb_try').callmethod()
    f.not_().iff('fail_' + tag)
    f.getvar('this').push('kb_dx').getvar('c1').op(SETMEMBER)
    f.getvar('this').push('kb_dy').getvar('c2').op(SETMEMBER)
    f.getvar('this').push('kb_detour', DETOUR_FRAMES).op(SETMEMBER)
    f.getvar('this').push('kb_stuck', 0).op(SETMEMBER)
    if side_after is not None:
        f.getvar('this').push('kb_side'); side_after(); f.op(SETMEMBER)
    f.push(None).op(RETURN)
    f.label('fail_' + tag)

def build_nude_display():
    f = Asm()
    # continue an ongoing detour
    this_get(f, 'state'); f.push('go').eq().not_().iff('normal')
    this_get(f, 'kb_detour'); f.push(0).op(GREATER).not_().iff('normal')
    f.getvar('this').push('kb_detour'); this_get(f, 'kb_detour'); f.push(1).op(SUB).op(SETMEMBER)
    this_get(f, 'kb_dy'); this_get(f, 'kb_dx'); f.push(2).getvar('this').push('kb_try').callmethod()
    f.not_().iff('detourfail')
    f.push(None).op(RETURN)
    f.label('detourfail')
    f.getvar('this').push('kb_detour', 0).op(SETMEMBER)
    f.label('normal')
    # original behaviour
    f.push('ox'); this_get(f, 'origin_x'); f.op(DEFLOCAL)
    f.push('oy'); this_get(f, 'origin_y'); f.op(DEFLOCAL)
    f.push(0).getvar('this').push('kb_origDisplay').callmethod().pop()
    this_get(f, 'state'); f.push('go').eq().iff('chk')
    f.push(None).op(RETURN)
    f.label('chk')
    this_get(f, 'origin_x'); f.getvar('ox').eq().not_().iff('ret')
    this_get(f, 'origin_y'); f.getvar('oy').eq().not_().iff('ret')
    # blocked: unit vector of the wanted direction
    f.push('dx'); this_get(f, 'rotation'); math1(f, 'sin'); f.op(DEFLOCAL)
    f.push('dy', 0); this_get(f, 'rotation'); math1(f, 'cos'); f.op(SUB).op(DEFLOCAL)
    f.push('sx', 1).op(DEFLOCAL)
    f.getvar('dx').push(0).op(LESS).not_().iff('sxok'); f.push('sx', -1).setvar(); f.label('sxok')
    f.push('sy', 1).op(DEFLOCAL)
    f.getvar('dy').push(0).op(LESS).not_().iff('syok'); f.push('sy', -1).setvar(); f.label('syok')
    f.push('side', 1).op(DEFLOCAL)
    this_get(f, 'kb_side'); f.push(-1).eq().not_().iff('sideok'); f.push('side', -1).setvar(); f.label('sideok')
    X = (lambda: f.getvar('sx'), lambda: f.push(0))
    Y = (lambda: f.push(0), lambda: f.getvar('sy'))
    # larger component first
    f.getvar('dx'); math1(f, 'abs'); f.getvar('dy'); math1(f, 'abs'); f.op(LESS).iff('yfirst')
    try_cand(f, 'x1', *X); try_cand(f, 'y1', *Y); f.jump('perp')
    f.label('yfirst')
    try_cand(f, 'y2', *Y); try_cand(f, 'x2', *X)
    f.label('perp')
    # sideways (perpendicular), preferred side first
    try_cand(f, 'p1', lambda: f.push(0).getvar('dy').op(SUB).getvar('side').op(MUL),
             lambda: f.getvar('dx').getvar('side').op(MUL), lambda: f.getvar('side'))
    try_cand(f, 'p2', lambda: f.getvar('dy').getvar('side').op(MUL),
             lambda: f.push(0).getvar('dx').op(SUB).getvar('side').op(MUL),
             lambda: f.push(0).getvar('side').op(SUB))
    # boxed in on all sides (e.g. spawned inside foliage): after a few frames
    # walk straight through the obstacle towards the hunter
    f.getvar('this').push('kb_stuck'); this_get(f, 'kb_stuck'); f.op(0x4A).push(1).op(ADD).op(SETMEMBER)
    this_get(f, 'kb_stuck'); f.push(STUCK_FRAMES).op(LESS).iff('ret0')
    f.push('sp').getvar('_root').push('nude_speed').getmember().op(DEFLOCAL)
    f.getvar('this').push('origin_x'); this_get(f, 'origin_x'); f.getvar('dx').getvar('sp').op(MUL).op(ADD).op(SETMEMBER)
    f.getvar('this').push('origin_y'); this_get(f, 'origin_y'); f.getvar('dy').getvar('sp').op(MUL).op(ADD).op(SETMEMBER)
    f.push('', 1); this_get(f, 'origin_y'); f.push('', 0); this_get(f, 'origin_x')
    this_get(f, 'instance_name').op(0x20)
    f.op(0x23).op(0x23)
    f.raw(b'\x8b\x01\x00\x00')
    f.push(0).getvar('this').push('mHitTest').callmethod().pop()
    f.label('ret0')
    f.push(None).op(RETURN)
    f.label('ret')
    f.getvar('this').push('kb_stuck', 0).op(SETMEMBER)
    f.push(None).op(RETURN)
    return f

def build_nude_hook(a):
    a.push('kbN').getvar('_root').push('nude_object').getmember().push('prototype').getmember().setvar()
    a.getvar('kbN').push('mDisplay').getmember().op(0x44).push('function').eq()
    if_not_skip(a, 'nonude')
    a.getvar('kbN').push('kb_origDisplay').getmember().op(0x44).push('undefined').eq()
    if_not_skip(a, 'nonude')
    a.getvar('kbN').push('kb_origDisplay').getvar('kbN').push('mDisplay').getmember().op(SETMEMBER)
    a.getvar('kbN').push('kb_try').deffunc(['dx', 'dy'], build_nude_try()).op(SETMEMBER)
    a.getvar('kbN').push('mDisplay').deffunc([], build_nude_display()).op(SETMEMBER)
    a.label('nonude')

def emit_entry_point(f, tag=''):
    """sets ex, ey = spawn point of the current level's entry side"""
    R = lambda: f.getvar('_root')
    half = lambda name: R().push(name).getmember().push(2).op(0x0D).push(1).getvar('Math').push('floor').callmethod()
    f.push('ex', 10).op(DEFLOCAL); f.push('ey'); half('y_bound'); f.op(DEFLOCAL)
    R().push('entry_point').getmember().push('right').eq().not_().iff(tag + 'e1')
    f.push('ex'); R().push('x_bound').getmember().push(10).op(SUB); f.setvar(); f.label(tag + 'e1')
    R().push('entry_point').getmember().push('up').eq().not_().iff(tag + 'e2')
    f.push('ex'); half('x_bound'); f.setvar(); f.push('ey', 10).setvar(); f.label(tag + 'e2')
    R().push('entry_point').getmember().push('down').eq().not_().iff(tag + 'e3')
    f.push('ex'); half('x_bound'); f.setvar()
    f.push('ey'); R().push('y_bound').getmember().push(10).op(SUB); f.setvar(); f.label(tag + 'e3')

KEY_RESTART = 81  # Q

def emit_restart_level(a):
    """Q: restart the current level keeping score, lives and ammo -- the
    hunter goes back to the entry point, attackers back to their hiding
    places, any stuck firing/death state is cleared."""
    R = lambda: a.getvar('_root')
    a.getvar('k').push(KEY_RESTART).eq()
    if_not_skip(a, 'norestart')
    # only while a level is on screen (root frames 21..78 = game loop)
    R().push('_currentframe').getmember().push(21).op(LESS).iff('norestart')
    R().push('_currentframe').getmember().push(78).op(GREATER).iff('norestart')
    a.push(0); R().push('removeNudes').callmethod().pop()
    emit_entry_point(a, 'rs')
    a.getvar('ey').getvar('ex').push(2); R().push('hunter').getmember().push('mPlace').callmethod().pop()
    a.push(0); R().push('rePlaceNudes').callmethod().pop()
    R().push('firing', False).op(SETMEMBER)
    R().push('trigger_lock', False).op(SETMEMBER)
    a.push(0); R().push('play').callmethod().pop()
    a.label('norestart')

def build_gameover_hook(a):
    """Wraps _root.nextLife (called when the death animation ends).
    1) The arcade build of the game ends by navigating to the site's
    'index.php?act=Arcade&do=newscore' page. Locally that page does not exist
    (Ruffle blocks it), so the game froze in the death animation. Restore the
    game's own Game Over screen (final score + restart button) instead."""
    a.getvar('_root').push('nextLife').getmember().op(0x44).push('function').eq()
    if_not_skip(a, 'nogo')
    # marker lives on the function object: "play again" re-runs the frame that
    # defines nextLife, replacing our wrapper with a fresh original
    a.getvar('_root').push('nextLife').getmember().push('kb_hooked').getmember().op(0x44).push('undefined').eq()
    if_not_skip(a, 'nogo')
    a.getvar('_root').push('kb_origNextLife').getvar('_root').push('nextLife').getmember().op(SETMEMBER)
    f = Asm()
    # if (1 < _root.num_lives) -> original (lose a life, respawn)
    f.push(1).getvar('_root').push('num_lives').getmember().op(LESS).not_().iff('over')
    # respawn at the level's entry point instead of the death spot: the
    # attacker is put back into its hiding place right next to the death spot
    # and would kill the hunter again on the very next frame (endless death loop)
    emit_entry_point(f)
    f.getvar('ey').getvar('ex').push(2).getvar('_root').push('kb_origNextLife').callmethod().pop()
    f.push(None).op(RETURN)
    f.label('over')
    f.push(0).getvar('_root').push('stopNudes').callmethod().pop()
    # StartApp does not reset these, so after "play again" the starting life
    # (granted when nudes_killed == nudes_this_level) was not given
    f.getvar('_root').push('nudes_killed', 0).op(SETMEMBER)
    f.getvar('_root').push('nudes_this_level', 0).op(SETMEMBER)
    f.push('game_over_').getvar('_root').push('lang').getmember().op(ADD)
    f.push(1).getvar('_root').push('gotoAndStop').callmethod().pop()
    f.push(None).op(RETURN)
    a.getvar('_root').push('nextLife').deffunc(['my_x', 'my_y'], f).op(SETMEMBER)
    a.getvar('_root').push('nextLife').getmember().push('kb_hooked', True).op(SETMEMBER)
    a.label('nogo')

def build_enterframe():
    a = Asm()
    build_gameover_hook(a)
    build_spawn_hook(a)
    build_grace_hook(a)
    if not os.environ.get('NO_NUDEFIX'):
        build_nude_hook(a)
    if os.environ.get('DEBUG_TRACE'):
        if os.environ.get('DEBUG_GOD'):
          a.getvar('_root').push('hunter').getmember().push('mDie').deffunc([], Asm()).op(0x4F)
        # trace nudes 0..3: state, position, detour
        a.push('NUDES')
        for i in range(4):
            nd = lambda: a.getvar('_root').push('nudes').getmember().push(i).getmember()
            a.push(' | %d:' % i).op(0x47); nd().push('state').getmember().op(0x47)
            a.push(' ').op(0x47); nd().push('origin_x').getmember().push(1).getvar('Math').push('round').callmethod().op(0x47)
            a.push(',').op(0x47); nd().push('origin_y').getmember().push(1).getvar('Math').push('round').callmethod().op(0x47)
            a.push(' d=').op(0x47); nd().push('kb_detour').getmember().op(0x47)
        a.op(0x26)
    # if (_root.hunter.direction == 'dead') return
    hunter(a).push('direction').getmember().push('dead').eq()
    a.iff('end')
    # d = 'stop'; for each held key in priority order: d = dir
    a.push('d', 'stop').setvar()
    for i, (code, d) in enumerate(MOVE):
        key_isdown(a, code)
        if_not_skip(a, 'h%d' % i)
        a.push('d', d).setvar()
        a.label('h%d' % i)
    # last pressed key wins while it's still held
    a.getvar('kb_key').op(0x4A)  # ToNumber (undefined -> NaN -> isDown false)
    a.push(1).getvar('Key').push('isDown').callmethod()
    # stack: isDown(kb_key) -- careful: args order is (arg, nargs, obj, name)
    if_not_skip(a, 'nolast')
    a.push('d').getvar('kb_dir').setvar()
    a.label('nolast')
    # if (d != _root.hunter.direction) _root.hunter.mSetDirection(d)
    a.getvar('d')
    hunter(a).push('direction').getmember()
    a.eq()
    a.iff('end')
    a.getvar('d').push(1)
    hunter(a).push('mSetDirection').callmethod().pop()
    a.label('end')
    if os.environ.get('DEBUG_TRACE'):
        a.items.pop()  # rebuild end label after trace
        a.label('end')
        h = lambda: hunter(a)
        a.push('kbs')
        a.push('HUNTER dir=')
        h().push('direction').getmember().op(0x47)
        a.push(' x=').op(0x47); h().push('origin_x').getmember().op(0x47)
        a.push(' y=').op(0x47); h().push('origin_y').getmember().op(0x47)
        a.push(' rot=').op(0x47); h().push('rotation').getmember().op(0x47)
        a.push(' firing=').op(0x47); a.getvar('_root').push('firing').getmember().op(0x47)
        a.push(' lock=').op(0x47); a.getvar('_root').push('trigger_lock').getmember().op(0x47)
        a.push(' shots=').op(0x47); a.getvar('_root').push('shots').getmember().op(0x47)
        a.push(' entry=').op(0x47); a.getvar('_root').push('entry_point').getmember().op(0x47)
        a.push(' lvl=').op(0x47); a.getvar('_root').push('level').getmember().op(0x47)
        a.push(' anim=').op(0x47); a.getvar('_root').push('hunter_instance').getmember().push('_currentframe').getmember().op(0x47)
        a.push(' rf=').op(0x47); a.getvar('_root').push('_currentframe').getmember().op(0x47)
        a.push(' lives=').op(0x47); a.getvar('_root').push('num_lives').getmember().op(0x47)
        a.push(' loop=').op(0x47); a.getvar('_root').push('hunter_instance').getmember().push('loop').getmember().op(0x47)
        a.push(' st0=').op(0x47); a.getvar('_root').push('nudes').getmember().push(0).getmember().push('state').getmember().op(0x47)
        a.setvar()
        a.getvar('kbs').op(0x26)
        # also show it on screen (console capture is unreliable in the test browser)
        a.getvar('_root').push('kbdbgtf').getmember().op(0x44).push('undefined').eq()
        if_not_skip(a, 'hastf')
        a.push(44, 640, 0, 0, 99999, 'kbdbgtf', 6).getvar('_root').push('createTextField').callmethod().pop()
        a.getvar('_root').push('kbdbgtf').getmember().push('wordWrap', True).op(SETMEMBER)
        a.getvar('_root').push('kbdbgtf').getmember().push('background', True).op(SETMEMBER)
        a.label('hastf')
        a.getvar('_root').push('kbdbgtf').getmember().push('text').getvar('kbs').op(SETMEMBER)
    return a.build()

def build_keyup():
    return b'\x00'

def find_place_tag(b, ver, name):
    r = swfdis.rect_len(b, 0)
    for code, off, hlen, ln in swfdis.iter_tags(b, r + 4, len(b)):
        if code == 26:
            o = []
            swfdis.handle_place_actions(b, off + hlen, ln, ver, o)
            if o and ('name=%s' % name) in o[0]:
                return off, hlen, ln
    raise SystemExit('tag not found')

def clip_actions_offset(b, body, ver):
    """offset of the ClipActions record (reserved UI16) inside PlaceObject2"""
    # reuse the parser logic: run it, but we need the offset. Re-implement minimal.
    p = body
    flags = b[p]; p += 3
    if flags & 0x02: p += 2
    bitpos = [0]
    def bits(start):
        bitpos[0] = start * 8
    def rb(n):
        v = 0
        for _ in range(n):
            bp = bitpos[0]
            v = (v << 1) | ((b[bp >> 3] >> (7 - (bp & 7))) & 1); bitpos[0] += 1
        return v
    if flags & 0x04:
        bits(p)
        if rb(1): n = rb(5); rb(n); rb(n)
        if rb(1): n = rb(5); rb(n); rb(n)
        n = rb(5); rb(n); rb(n)
        p = (bitpos[0] + 7) // 8
    if flags & 0x08:
        bits(p)
        ha = rb(1); hm = rb(1); n = rb(4)
        if hm: [rb(n) for _ in range(4)]
        if ha: [rb(n) for _ in range(4)]
        p = (bitpos[0] + 7) // 8
    if flags & 0x10: p += 2
    if flags & 0x20: p = b.index(0, p) + 1
    if flags & 0x40: p += 2
    return p

def main():
    src, dst = sys.argv[1], sys.argv[2]
    ver, b = swfdis.load(src)
    assert ver >= 6
    off, hlen, ln = find_place_tag(b, ver, 'keydown_handler')
    body = off + hlen
    ca = clip_actions_offset(b, body, ver)
    prefix = b[body:ca]
    EV_ENTERFRAME, EV_KEYDOWN = 0x02, 0x40
    records = [(EV_KEYDOWN, build_keydown()), (EV_ENTERFRAME, build_enterframe())]
    allflags = 0
    for f, _ in records: allflags |= f
    clip = struct.pack('<HI', 0, allflags)
    for f, acts in records:
        clip += struct.pack('<II', f, len(acts)) + acts
    clip += struct.pack('<I', 0)
    newbody = prefix + clip
    newtag = struct.pack('<HI', (26 << 6) | 0x3f, len(newbody)) + newbody
    nb = b[:off] + newtag + b[body + ln:]
    total = 8 + len(nb)
    out = b'CWS' + bytes([ver]) + struct.pack('<I', total) + zlib.compress(nb, 9)
    open(dst, 'wb').write(out)
    print('patched: tag %d -> %d bytes, file %d bytes' % (ln, len(newbody), len(out)))

if __name__ == '__main__':
    main()
