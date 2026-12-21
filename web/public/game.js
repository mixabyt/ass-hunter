// Ass Hunter co-op. All game logic runs in the browser; the first player in a
// room ("host") simulates the level and the attackers, each player moves their
// own hunter. The server only relays messages (see ../server.js).
"use strict";
(function () {
  // ---------------------------------------------------------------- constants
  const VERSION = "1.13.0";          // bump on every deploy: shown in the lobby; players with different versions get warned
  const TICK = 1000 / 12;           // the original runs at 12 frames per second
  // single player: the original 640x430 map with 16x11 cells; two players: 1.5x bigger
  const SOLO = new URLSearchParams(location.search).has("solo");
  const PAIRS = new URLSearchParams(location.search).get("solo") === "new";   // "new mode", single player only
  const BD = SOLO ? 1 : 1.5;        // map and backdrop scale
  const W = 640 * BD, H = 430 * BD;
  const GX = SOLO ? 16 : 24, GY = SOLO ? 11 : 16;
  const UX = W / GX, UY = H / GY;
  const VW = 960, VH = 645, VS = W / VW;         // messages are laid out for 960x645 and scaled to the map
  const ROT_STEP = 15, MOVE = 10;   // hunter: degrees / pixels per tick
  const SIGHT = 200 * BD;           // attackers notice a hunter this close (original 200 px, scaled with the map)
  const GRACE_TICKS = 30;           // 2.5 s without damage after (re)spawn
  const INTER_TICKS = 30;           // level intro
  const SHOTS = 5, MAX_CARTS = 5;
  const START_LIVES = 3, MAX_LIVES = 6;
  const COLORS = ["#2f8cff", "#ff8a1f"];
  // skins: the host wears the original clothes, the guest's are recoloured (original colour -> new one)
  const SKINS = [null, {
    "#576529": "#d9540b", "#3e441c": "#8f3405", "#39401a": "#8f3405", "#41471d": "#8f3405",  // green -> orange
    "#ae9c66": "#3d4654", "#cabd99": "#5b6675", "#dbd1b9": "#7b8796",                        // khaki -> dark grey
  }];

  const S = { hunter: 141, nude: 101, tree1: 143, tree2: 145, rock: 81, plant: 83, ammo: 103, life: 154, title: 9,
              shell: 155, badge: 156, bracket: 148, cart: 102 };
  // backdrop quarter pieces: [both sides open, vertical open, horizontal open, closed]
  const PIECES_LEFT = [73, 77, 74, 76], PIECES_RIGHT = [70, 66, 72, 68];
  const PIECE_BL_OPEN1 = 75;

  // new mode, from level 2: every third attacker comes at the hunter's face and holds him,
  // the others try to come from behind. Being held is not deadly, but somebody else may arrive.
  const STRAIGHT = 0, BACK = 1, FRONT = 2;
  const PAIRS_FROM = 2, HOLD_TICKS = 36, HOLD_PAUSE = 48;    // held 3 s, then 4 s safe from holding
  const DUO_TICKS = 66;                                      // length of the big fight
  const FRONT_SKIN = { "#432007": "#ff7a1a", "#ffcc99": "#ffb3a0", "#dd9946": "#e0705a" };   // red hair, sunburn

  let lib, ctx, canvas;
  let net = null, role = null, me = 0, peerOn = false;
  const keys = new Set();
  let lastKey = null;
  const stick = { on: false, walk: false, a: 0 };   // touch joystick: direction in degrees

  // ---------------------------------------------------------------- sounds
  // Web Audio: all sounds decoded once; the context is unlocked by the first key press or
  // click (browsers keep audio muted until the user interacts with the page)
  const AC = window.AudioContext || window.webkitAudioContext;
  const actx = AC ? new AC() : null;
  const buffers = {};
  let fxBus = null, musicBus = null;
  // volumes 0..100, set in the lobby and remembered on this device
  const vol = { music: 100, fx: 100 };
  for (const k in vol) {
    try { const v = localStorage.getItem("vol." + k); if (v !== null && isFinite(v)) vol[k] = Math.max(0, Math.min(100, +v)); } catch (e) {}
  }
  if (actx) {
    const out = actx.createGain(); out.gain.value = 0.7; out.connect(actx.destination);
    fxBus = actx.createGain(); fxBus.connect(out);
    musicBus = actx.createGain(); musicBus.connect(out);
  }
  const loud = (v) => (v / 100) ** 2;       // the ear hears loudness roughly like this
  function applyVolume() {
    if (!actx) return;
    fxBus.gain.value = loud(vol.fx);
    musicBus.gain.value = document.hidden || G.paused ? 0 : loud(vol.music);
  }
  function loadSounds() {
    if (!actx) return;
    for (const [id, file] of Object.entries(lib.sounds || {}))
      fetch("assets/" + file).then((r) => r.arrayBuffer()).then((b) => actx.decodeAudioData(b))
        .then((buf) => { buffers[id] = buf; }).catch(() => {});
  }
  function unlockAudio() { if (actx && actx.state !== "running") actx.resume().catch(() => {}); }
  ["keydown", "pointerdown", "pointerup", "touchend", "click"].forEach((e) => window.addEventListener(e, unlockAudio, true));
  function sound(id) {
    const buf = buffers[id];
    if (!buf || !actx || actx.state !== "running") return;
    const src = actx.createBufferSource();
    src.buffer = buf; src.connect(fxBus); src.start();
  }

  // background music as in the original: one tune in the menu and after the game, another one
  // over and over during the game
  const TUNE_MENU = 10, TUNE_GAME = 162;
  let tune = null, tuneSrc = null;
  function music(t) {       // may be called on every tick
    if (!actx || (tune === t && tuneSrc) || !buffers[t]) return;
    if (tuneSrc) tuneSrc.stop();
    tuneSrc = actx.createBufferSource();
    tuneSrc.buffer = buffers[t]; tuneSrc.loop = true;
    tuneSrc.connect(musicBus);
    tuneSrc.start();    // stays silent until the first touch or key unlocks audio
    tune = t;
  }
  document.addEventListener("visibilitychange", () => applyVolume());

  // ---------------------------------------------------------------- sprite animation
  class Anim {
    constructor(sym, label) { this.sym = sym; this.f = 0; this.loops = 0; if (label) this.go(label); }
    go(label) {
      const f = lib.label(this.sym, label);
      if (f >= 0) this.enter(f);
      this.loops = 0;
    }
    enter(f) {
      this.f = f;
      const snd = lib.sprites[this.sym].snd[f];
      if (snd && this.audible) snd.forEach(sound);
    }
    is(label) {
      const sp = lib.sprites[this.sym], start = sp.labels[label];
      if (start === undefined) return false;
      let end = sp.f.length;
      for (const v of Object.values(sp.labels)) if (v > start && v < end) end = v;
      return this.f >= start && this.f < end;
    }
    // one timeline step; hooks may override the original's frame scripts
    // Like Flash, a frame's goto script runs as soon as the playhead reaches it, before that
    // frame is drawn: loop-end frames (often empty) are never shown, so nothing blinks.
    step(hook) {
      const sp = lib.sprites[this.sym];
      const act = sp.a[this.f];
      if (act && act[0] === "s") return;
      if (act && act[0] === "g") { if (!(hook && hook(this))) this.enter(act[1]); return; }
      if (this.f + 1 >= sp.f.length) return;
      this.enter(this.f + 1);
      const next = sp.a[this.f];
      if (next && next[0] === "g" && !(hook && hook(this))) this.enter(next[1]);
    }
  }

  // hunter's death animation: scuffle x5, then screw x10, then done
  function hunterHook(a) {
    if (a.f === 26) { // end of scuffle loop
      if (++a.loops < 5) a.enter(23); else { a.loops = 0; a.enter(27); }
      return true;
    }
    if (a.f === 32) {
      if (++a.loops < 10) a.enter(28); else { a.done = true; }
      return true;
    }
    return false;
  }

  // ---------------------------------------------------------------- level generation (host)
  function rnd() { return Math.random(); }

  function generateLevel(entry, level) {
    const midX = Math.floor((GX - 1) / 2), midY = Math.floor((GY - 1) / 2);
    const ex = { up: false, right: false, down: false, left: false };
    // same rules as the original createFramework(): at least one exit, never the entry side
    ex.up = entry !== "up" && rnd() < 0.5;
    ex.right = entry !== "right" && (!ex.up || rnd() < 0.5);
    ex.down = entry !== "down" && (!(ex.up || ex.right) || rnd() < 0.5);
    ex.left = entry !== "left" && (!(ex.up || ex.right || ex.down) || rnd() < 0.5);

    const cell = [];
    for (let y = 0; y < GY; y++) cell.push(new Array(GX).fill(""));
    const block = (cx, cy, v, w = 1) => {
      for (let x = cx - w; x <= cx + w; x++)
        for (let y = cy - w; y <= cy + w; y++)
          if (x >= 0 && y >= 0 && x < GX && y < GY && cell[y][x] === "") cell[y][x] = v;
    };
    const sidePos = { up: [midX, 0], right: [GX - 1, midY], down: [midX, GY - 1], left: [0, midY] };
    block(...sidePos[entry], "e");
    for (const s of ["up", "right", "down", "left"]) if (ex[s]) block(...sidePos[s], "x");
    for (let y = 0; y < GY; y++)
      for (let x = 0; x < GX; x++)
        if ((x === 0 || y === 0 || x === GX - 1 || y === GY - 1) && cell[y][x] === "") cell[y][x] = "w";
    if (!SOLO) block(...sidePos[entry], "p", 4);   // no trees (= no ambushes) right at the entry
    // clear paths through the middle to every open side
    const open = (s) => ex[s] || entry === s;
    for (let x = open("left") ? 0 : midX; x < (open("right") ? GX : midX + 1); x++) block(x, midY, "p");
    for (let y = open("up") ? 0 : midY; y < (open("down") ? GY : midY + 1); y++) block(midX, y, "p");

    // furniture, like positionFurniture(): probability spreads objects over the free cells
    let trees = SOLO ? Math.min(3 + level, 10) : Math.min(9 + 2 * (level - 1), 22);
    let small = SOLO ? Math.min(1 + level, 8) : Math.min(5 + 2 * (level - 1), 18);
    let ammo = level < 3 ? 0 : level < 5 ? 1 : level < 10 ? 2 : 1;   // original numbers
    if (!SOLO) ammo++;
    let blanks = 0;
    for (const row of cell) for (const c of row) if (c === "") blanks++;
    const objs = [], sites = [];
    let id = 0;
    for (let x = 0; x < GX; x++)
      for (let y = 0; y < GY; y++) {
        if (cell[y][x] !== "") continue;
        let k = "";
        if (trees > 0 && rnd() < trees / (blanks - (small + ammo))) {
          k = rnd() < 0.5 ? "t1" : "t2"; trees--; sites.push([x, y]);
        } else if (small > 0 && rnd() < small / (blanks - (trees + ammo))) {
          k = rnd() < 0.5 ? "rock" : "plant"; small--;
        } else if (ammo > 0 && rnd() < ammo / (blanks - (trees + small))) {
          k = "ammo"; ammo--;
        }
        blanks--;
        if (k) { cell[y][x] = k === "ammo" ? "a" : "o"; objs.push({ id: id++, k, x, y }); }
      }
    return { entry, ex, cell, objs, sites };
  }

  // ---------------------------------------------------------------- world helpers (both sides)
  let L = null;          // current level layout
  const taken = new Set();

  function cellAt(x, y) {
    const cx = Math.floor(x / UX), cy = Math.floor(y / UY);
    if (cx < 0 || cy < 0 || cx >= GX || cy >= GY) return null;
    return { cx, cy, v: L.cell[cy][cx] };
  }
  function cellCenter(cx, cy) { return [Math.round(cx * UX + UX / 2), Math.round(cy * UY + UY / 2)]; }

  // the original only tests the point against a small marker in the cell:
  // a circle for trees / rocks / plants, a square for the border wall
  function blocked(x, y) {
    const c = cellAt(x, y);
    if (!c) return false;
    const [mx, my] = cellCenter(c.cx, c.cy);
    if (c.v === "w") return Math.abs(x - mx) < 21 && Math.abs(y - my) < 21;
    if (c.v === "o") return Math.hypot(x - mx - 1.5, y - my - 1.5) < 12;
    return false;
  }

  function outsideSide(x, y) {
    if (x < 0) return "right";      // the original names the side you enter the next map from
    if (x >= W) return "left";
    if (y < 0) return "down";
    if (y >= H) return "up";
    return null;
  }

  function spawnPoints(entry) {
    const p = {
      left: [10, Math.floor(H / 2), 180, 0, 1], right: [W - 10, Math.floor(H / 2), 0, 0, 1],
      up: [Math.floor(W / 2), 10, 270, 1, 0], down: [Math.floor(W / 2), H - 10, 90, 1, 0],
    }[entry];
    const [x, y, r, ox, oy] = p;
    if (SOLO) return [[x, y, r], [x, y, r]];
    return [[x - ox * 24, y - oy * 24, r], [x + ox * 24, y + oy * 24, r]];
  }

  // ---------------------------------------------------------------- state
  const G = {
    level: 0, lives: START_LIVES, score: 0, killed: 0, total: 0,
    nudes: [], speed: 10, inter: 0, paused: false, over: false, tick: 0,
    hunters: [null, null],
  };

  function newHunter(i, x, y, r) {
    const a = new Anim(S.hunter, "stopped");
    a.audible = true;
    return {
      i, x, y, r, px: x, py: y, pr: r, dir: "stop", dead: false, firing: 0, grace: GRACE_TICKS,
      shots: G.hunters[i] ? G.hunters[i].shots : SHOTS, carts: G.hunters[i] ? G.hunters[i].carts : 0,
      anim: a, gone: false, present: true,
    };
  }

  // ---------------------------------------------------------------- host: level flow
  function hostStartGame() {
    G.level = 0; G.lives = START_LIVES; G.score = 0; G.speed = 10; G.over = false;
    G.hunters = [null, null];
    G.fresh = true;
    hostNextLevel("left", true);
  }

  function hostNextLevel(entry, fresh) {
    G.bonus = 0;
    if (!fresh) {
      if (G.killed === G.total && G.total > 0) {
        G.bonus = 100 * (G.level + 1);
        G.score += G.bonus;
        if (G.lives < MAX_LIVES && G.level < 15) { G.lives++; G.extraLife = true; } else G.extraLife = false;
      } else G.extraLife = false;
      if (G.speed + 1 < 20) G.speed++;
    } else G.extraLife = false;
    G.level++;
    L = generateLevel(entry, G.level);
    taken.clear();
    // the original has one attacker per level number, at most 9; for two players 1.5x that
    G.total = Math.min(Math.ceil(Math.min(G.level, 9) * (SOLO ? 1 : 1.5)), L.sites.length);
    G.killed = 0;
    G.nudes = [];
    const order = L.sites.slice().sort(() => rnd() - 0.5);
    for (let i = 0; i < G.total; i++) {
      const n = { lx: order[i][0], ly: order[i][1], state: "stop", rot: Math.PI, x: 0, y: 0, det: 0, dx: 0, dy: 0, stuck: 0, side: 1 };
      n.kind = !PAIRS || G.level < PAIRS_FROM ? STRAIGHT : i % 3 === 0 ? FRONT : BACK;
      placeNude(n);
      G.nudes.push(n);
    }
    G.inter = fresh ? 0 : INTER_TICKS;
    respawnTeam();
    sendLevel();
  }

  function placeNude(n) {
    // like nude_object.mPlace(): step out of the hiding tree towards the middle
    const [cx, cy] = cellCenter(n.lx, n.ly);
    n.x = cx + (n.lx > GX / 2 ? -1 : 1) * 14;
    n.y = cy + (n.ly > GY / 2 ? -1 : 1) * 14;
    n.px = n.x; n.py = n.y;
    n.state = "stop"; n.det = 0; n.stuck = 0; n.arc = 0; n.stun = 0; n.holds = null;
  }

  function respawnTeam() {
    G.epoch = (G.epoch || 0) + 1;
    const sp = spawnPoints(L.entry);
    for (let i = 0; i < 2; i++) {
      G.hunters[i] = newHunter(i, ...sp[i]);
      if (i === 1 && !peerOn) G.hunters[i].present = false;
    }
    for (const n of G.nudes) if (n.state !== "dead") placeNude(n);
  }

  function sendLevel() {
    send({ t: "level", L, level: G.level, inter: G.inter, extra: G.extraLife, bonus: G.bonus, total: G.total,
           sp: spawnPoints(L.entry), taken: [...taken], over: G.over, ep: G.epoch, fresh: G.fresh });
    G.fresh = false;
  }

  // ---------------------------------------------------------------- simulation step
  function stepHunterLocal(h) {
    h.px = h.x; h.py = h.y; h.pr = h.r;
    if (h.grace > 0) h.grace--;
    if (h.dead) {
      h.dt = (h.dt || 0) + 1;
      if (h.deathKind === "duo") { if (h.dt >= DUO_TICKS) h.anim.done = true; }
      else if (h.deathKind === "shot") { if (h.dt >= 30) h.anim.done = true; }
      else if (!h.anim.done) h.anim.step(hunterHook);
      return;
    }
    if (h.firing > 0) h.firing--;
    if (G.paused || noHost()) return;
    if (G.inter > 0 || G.over || G.exiting) { h.anim.step(); return; }

    if (h.held > 0) {        // somebody holds him: no walking, turning or shooting
      if (h.dir !== "stop") { h.dir = "stop"; h.anim.go("stopped"); }
      h.anim.step();
      return;
    }

    // direction from held keys; the key pressed last wins while it is held
    let d = "stop";
    const map = { KeyW: "forwards", KeyS: "backwards", KeyA: "rotate_left", KeyD: "rotate_right" };
    for (const k of ["KeyW", "KeyS", "KeyA", "KeyD"]) if (keys.has(k)) d = map[k];
    if (lastKey && keys.has(lastKey) && map[lastKey]) d = map[lastKey];
    // joystick: turn towards the pushed direction, then walk; a light push only turns (aiming)
    let turn = d === "rotate_right" ? ROT_STEP : -ROT_STEP, adjust = 0;
    if (d === "stop" && stick.on) {
      const diff = (((stick.a + 180 - h.r) % 360) + 540) % 360 - 180;
      if (Math.abs(diff) > ROT_STEP) { d = diff > 0 ? "rotate_right" : "rotate_left"; turn = Math.sign(diff) * ROT_STEP; }
      else if (stick.walk) { d = "forwards"; adjust = diff; }
      else if (Math.abs(diff) > 2) { d = diff > 0 ? "rotate_right" : "rotate_left"; turn = diff; }
    }
    const changed = d !== h.dir;
    h.dir = d;

    if (h.firing === 0) {
      if (d === "rotate_left" || d === "rotate_right") {
        h.r += turn;
        if (changed || !h.anim.is("turning")) h.anim.go("turning");
      } else if (d === "forwards" || d === "backwards") {
        const dm = d === "backwards" ? -MOVE : MOVE;
        h.r += adjust;
        const a = (h.r * Math.PI) / 180;
        const nx = h.x - dm * Math.cos(a), ny = h.y - dm * Math.sin(a);
        const side = outsideSide(nx, ny);
        if (side) {
          // only through an open side; the one the team came from is closed
          const out = { right: "left", left: "right", down: "up", up: "down" }[side];
          if (L.ex[out]) { exitLevel(side); return; }
        } else if (!blocked(nx, ny)) {
          h.x = nx; h.y = ny;
          pickAmmo(h);
        }
        if (changed || !h.anim.is("walking")) h.anim.go("walking");
      } else if (changed) h.anim.go("stopped");
    }
    h.anim.step();
  }

  function pickAmmo(h) {
    const c = cellAt(h.x, h.y);
    if (!c || c.v !== "a" || h.carts >= MAX_CARTS) return;
    const o = L.objs.find((o) => o.x === c.cx && o.y === c.cy);
    if (!o || taken.has(o.id)) return;
    taken.add(o.id);
    h.carts++;
    h.anim.go("reload");
    if (role === "guest") send({ t: "pick", id: o.id });
  }

  function exitLevel(side) {
    if (role === "host") hostNextLevel(side);
    else if (!G.exiting) { G.exiting = true; send({ t: "exit", side }); }
  }

  function fire(h) {
    if (h.dead || h.held > 0 || h.firing > 0 || G.inter > 0 || G.paused || G.over || noHost()) return;
    if (h.shots <= 0) { h.anim.go("empty_gun"); return; }
    h.shots--;
    h.firing = 7;
    h.anim.go("fire");
    const shot = { x: h.x, y: h.y, r: h.r, by: h.i };
    if (role === "host") resolveShot(shot); else send({ t: "fire", ...shot });
  }

  function reload(h) {
    if (h.dead || h.firing > 0 || h.carts <= 0 || h.shots >= SHOTS) return;
    h.carts--; h.shots = SHOTS;
    h.anim.go("reload");
  }

  // the shot is a cone like the original's bullet_cone: from the muzzle 76 px forward
  function shotCone(s) {
    const a = ((s.r - 180) * Math.PI) / 180;
    const fx = Math.cos(a), fy = Math.sin(a), px = -fy, py = fx;
    const mx = s.x + 40 * fx + 12 * px, my = s.y + 40 * fy + 12 * py;
    return [[mx, my], [mx + 76 * fx - 13 * px, my + 76 * fy - 13 * py], [mx + 76 * fx + 13 * px, my + 76 * fy + 13 * py]];
  }
  function distToTri(x, y, T) {
    const sign = (a, b, c) => (a[0] - c[0]) * (b[1] - c[1]) - (b[0] - c[0]) * (a[1] - c[1]);
    const p = [x, y];
    const d1 = sign(p, T[0], T[1]), d2 = sign(p, T[1], T[2]), d3 = sign(p, T[2], T[0]);
    if (!((d1 < 0 || d2 < 0 || d3 < 0) && (d1 > 0 || d2 > 0 || d3 > 0))) return 0;
    let best = Infinity;
    for (let i = 0; i < 3; i++) {
      const [ax, ay] = T[i], [bx, by] = T[(i + 1) % 3];
      const t = Math.max(0, Math.min(1, ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / ((bx - ax) ** 2 + (by - ay) ** 2)));
      best = Math.min(best, Math.hypot(x - ax - t * (bx - ax), y - ay - t * (by - ay)));
    }
    return best;
  }

  function resolveShot(s) {   // host
    const T = shotCone(s);
    for (const n of G.nudes) {
      if (n.state === "dead" || n.state === "away") continue;
      if (distToTri(n.x, n.y, T) < 20) {
        if (n.state === "hold" && n.holds) { n.holds.held = 0; n.holds.holdPause = HOLD_PAUSE; n.holds = null; }   // rescued
        n.state = "dead"; G.score += 10; G.killed++;
      }
    }
    // friendly fire
    for (const h of G.hunters) {
      if (!h || h.i === s.by || h.dead || !h.present) continue;
      if (distToTri(h.x, h.y, T) < 16) killHunter(h, "shot");
    }
  }

  function killHunter(h, kind) {   // host
    if (h.dead) return;
    h.dead = true; h.deathKind = kind; h.dt = 0; h.held = 0;
    if (G.lives > 0) G.lives--;
    send({ t: "die", i: h.i, ep: G.epoch, k: kind });
    if (h.i === me) dieLocal(h, kind);
  }
  // "nude": the original's scuffle (fight cloud + sounds), the hunter vanishes after it.
  // "shot": shot by the partner - falls over in a pool of blood, no fight sounds,
  //         the body stays until the team respawns.
  function dieLocal(h, kind) {
    h.dead = true; h.dir = "dead"; h.anim.done = false; h.deathKind = kind; h.dt = 0;
    h.held = 0;
    if (kind === "shot" || kind === "duo") h.anim.enter(lib.label(S.hunter, "stopped"));
    else h.anim.go("scuffle");
  }

  function stepNudes() {   // host
    const alive = G.hunters.filter((h) => h && h.present && !h.dead);
    for (const n of G.nudes) {
      n.px = n.x; n.py = n.y;
      if (n.state === "dead" || n.state === "away") continue;
      if (!alive.length) { n.state = "stop"; continue; }
      if (n.state === "hold") { holdStep(n); continue; }
      if (n.stun > 0) { n.stun--; continue; }
      let t = alive[0], best = Infinity;
      for (const h of alive) {
        // a held hunter attracts the others
        const d = Math.hypot(h.x - n.x, h.y - n.y) - (h.held > 0 && n.kind === BACK ? 150 : 0);
        if (d < best) { best = d; t = h; }
      }
      const td = Math.hypot(t.x - n.x, t.y - n.y);
      if (td < SIGHT || n.state === "go") {
        const [ax, ay] = aimPoint(n, t, td);
        n.rot = Math.atan2(ax - n.x, -(ay - n.y));
        n.state = "go";
      }
      if (n.state !== "go") continue;
      // the hunter is held already or has just got free: another front one waits near him
      if (n.kind === FRONT && (t.held > 0 || t.holdPause > 0) && td < 70) continue;
      moveNude(n, t);
      // touching a hunter kills him (unless he just spawned)
      for (const h of alive) {
        if (h.grace > 0 || h.dead) continue;
        const d = Math.hypot(h.x - n.x, h.y - n.y);
        if (n.kind === FRONT) {
          if (d < 24 && !(h.held > 0) && !(h.holdPause > 0)) {
            h.held = HOLD_TICKS; n.state = "hold"; n.holds = h;
            break;
          }
        } else if (d < (h.held > 0 ? 28 : 20)) {
          const holder = G.nudes.find((o) => o.state === "hold" && o.holds === h);
          killHunter(h, holder ? "duo" : "nude");
          n.state = "away";
          if (holder) holder.state = "away";
          break;
        }
      }
    }
    for (const h of alive) if (h.holdPause > 0) h.holdPause--;
  }

  // Where to run: back ones circle to the hunter's back, front ones to his face.
  function aimPoint(n, t, d) {
    if (n.kind === STRAIGHT || d < 45 || d > SIGHT || ++n.arc > 72) return [t.x, t.y];
    const want = (t.r * Math.PI) / 180 + (n.kind === FRONT ? Math.PI : 0);
    const cur = Math.atan2(n.y - t.y, n.x - t.x);
    const diff = Math.atan2(Math.sin(want - cur), Math.cos(want - cur));
    if (Math.abs(diff) < 0.6) return [t.x, t.y];
    const a = cur + Math.sign(diff) * 0.6, R = Math.max(70, d * 0.85);
    return [Math.max(20, Math.min(W - 20, t.x + R * Math.cos(a))), Math.max(20, Math.min(H - 20, t.y + R * Math.sin(a)))];
  }

  function holdStep(n) {
    const h = n.holds;
    if (!h || !G.hunters.includes(h) || !h.present || h.dead || !(h.held > 0)) { n.state = "go"; n.holds = null; return; }
    const a = (h.r * Math.PI) / 180, fx = -Math.cos(a), fy = -Math.sin(a);
    n.x += (h.x + fx * 36 - n.x) * 0.5; n.y += (h.y + fy * 36 - n.y) * 0.5;
    n.rot = Math.atan2(h.x - n.x, -(h.y - n.y));
    if (--h.held > 0) return;
    // the hunter breaks free and throws him off
    h.holdPause = HOLD_PAUSE; n.state = "stop"; n.holds = null; n.stun = 18; n.arc = 0;
    for (let k = 0; k < 6; k++) {
      const nx = n.x + fx * 10, ny = n.y + fy * 10;
      if (nx < 12 || ny < 12 || nx > W - 12 || ny > H - 12 || blocked(nx, ny)) break;
      n.x = nx; n.y = ny;
    }
  }

  // straight at the hunter like the original, but slide around obstacles
  // instead of running on the spot
  function moveNude(n, t) {
    // the original moves attackers only on every 3rd frame (redraw_me(true) once per 3 frames);
    // here they move a third of the step every tick: same speed, smoother motion
    const sp = G.speed / 3;
    const tryStep = (dx, dy) => {
      const nx = n.x + dx, ny = n.y + dy;
      if (blocked(nx, ny)) return false;
      // don't wander further out of the map
      if ((nx < 12 && dx < 0) || (nx > W - 12 && dx > 0) || (ny < 12 && dy < 0) || (ny > H - 12 && dy > 0)) return false;
      n.x = nx; n.y = ny; return true;
    };
    if (n.det > 0) {
      n.det--;
      if (tryStep(n.dx * sp, n.dy * sp)) { n.stuck = 0; return; }
      n.det = 0;
    }
    const fx = Math.sin(n.rot), fy = -Math.cos(n.rot);
    if (tryStep(fx * sp, fy * sp)) { n.stuck = 0; return; }
    const ax = Math.abs(fx) > Math.abs(fy);
    const cands = ax
      ? [[Math.sign(fx), 0], [0, Math.sign(fy) || 1]]
      : [[0, Math.sign(fy)], [Math.sign(fx) || 1, 0]];
    cands.push([-fy * n.side, fx * n.side], [fy * n.side, -fx * n.side]);
    for (const [cx, cy] of cands) {
      if ((cx || cy) && tryStep(cx * sp, cy * sp)) {
        n.det = 18; n.dx = cx; n.dy = cy; n.stuck = 0; return;
      }
    }
    n.side = -n.side;
    if (++n.stuck >= 18) { n.x += fx * sp; n.y += fy * sp; n.stuck = 0; }
  }

  function hostTick() {
    const all = G.hunters.filter((h) => h && h.present);
    if (G.inter > 0 && !G.paused) G.inter--;
    if (!G.paused && !G.over && G.inter === 0) stepNudes();
    // everybody down: respawn together (if a life is left) or game over
    if (!G.over && all.length && all.every((h) => h.dead && h.anim.done)) {
      if (G.lives > 0) {
        respawnTeam();
        send({ t: "respawn", sp: spawnPoints(L.entry), ep: G.epoch });
      } else {
        G.over = true;
        send({ t: "over" });
      }
    }
    send({
      t: "st",
      n: G.nudes.map((n) => [Math.round(n.x), Math.round(n.y), +n.rot.toFixed(3), n.state, n.kind]),
      held: G.hunters.map((h) => (h && h.held) || 0),
      h: hunterMsg(G.hunters[0]), lives: G.lives, score: G.score, killed: G.killed, total: G.total,
      taken: [...taken], paused: G.paused, inter: G.inter,
    });
  }

  function hunterMsg(h) {
    return h ? { x: h.x, y: h.y, r: h.r, f: h.anim.f, dead: h.dead, done: !!h.anim.done, k: h.deathKind, dt: h.dt, shots: h.shots, carts: h.carts, g: h.grace, ep: G.epoch } : null;
  }

  // ---------------------------------------------------------------- smoothing of remote objects
  // Remote players and (on the guest) attackers are drawn a little in the past, between two
  // states that have already arrived. Network jitter then no longer shows up as jerks.
  const INTERP_DELAY = 130;   // ms: about 1.5 game ticks
  function pushSnap(o, x, y, r, period) {
    const now = performance.now();
    const s = o.snaps || (o.snaps = []);
    const last = s[s.length - 1];
    // a jump (respawn, new level) is not animated
    if (last && Math.hypot(x - last.x, y - last.y) > 80) s.length = 0;
    s.push({ t: now, x, y, r });
    o.period = period;
    while (s.length > 2 && s[1].t < now - 1000) s.shift();
  }
  function sampleSnap(o) {
    const s = o.snaps;
    const T = performance.now() - INTERP_DELAY;
    if (s.length === 1 || T <= s[0].t) return s[0];
    for (let i = s.length - 1; i > 0; i--) {
      const a = s[i - 1], b = s[i];
      if (T >= a.t) {
        if (T >= b.t) return b;     // nothing newer yet: hold the last state
        const k = (T - a.t) / (b.t - a.t), P = o.period;
        const dr = ((((b.r - a.r) % P) + P * 1.5) % P) - P / 2;
        return { x: a.x + (b.x - a.x) * k, y: a.y + (b.y - a.y) * k, r: a.r + dr * k };
      }
    }
    return s[s.length - 1];
  }

  // ---------------------------------------------------------------- networking
  function send(o) { if (net && net.readyState === 1) net.send(JSON.stringify(o)); }

  function onMsg(m) {
    switch (m.t) {
      case "hello":
        retry = 0;
        if (role && m.role !== role) { location.reload(); return; } // the host left for good: start over
        role = m.role; me = role === "host" ? 0 : 1;
        if (role === "host" && !L) hostStartGame();
        ui.status();
        break;
      case "full": stopNet = "У цій грі вже двоє"; break;
      case "replaced": stopNet = "Гру відкрито в іншому вікні"; break;
      case "peer":
        peerOn = m.on;
        if (m.on) {
          send({ t: "ver", v: VERSION });
          G.verOk = false;   // a partner with an old build never answers
          setTimeout(() => { if (peerOn && !G.verOk) { G.verWarn = "У друга стара версія гри"; ui.status(); } }, 4000);
        }
        if (role === "host") {
          if (m.on) {
            const sp = spawnPoints(L.entry);
            const old = G.hunters[1];
            G.hunters[1] = newHunter(1, ...sp[1]);
            if (old) { G.hunters[1].shots = old.shots; G.hunters[1].carts = old.carts; }
            sendLevel();
          } else if (G.hunters[1]) G.hunters[1].present = false;
        }
        ui.status();
        break;
      case "ver":
        G.verOk = true; G.verWarn = null;
        if (m.v !== VERSION) {
          const newer = (a, b) => String(a).split(".").map(Number).reduce((r, x, i) => r || x - (String(b).split(".").map(Number)[i] || 0), 0) > 0;
          const old = typeof m.v === "number" || newer(VERSION, m.v) ? "У друга стара версія гри" : "У тебе стара версія гри";
          ui.status(old + ": закрийте вкладки й відкрийте посилання заново (Ctrl+F5)");
          G.verWarn = old;
        } else ui.status();
        break;
      case "level": // guest
        L = m.L; G.level = m.level; G.inter = m.inter; G.extraLife = m.extra; G.bonus = m.bonus; G.total = m.total; G.over = m.over;
        taken.clear(); m.taken.forEach((i) => taken.add(i));
        G.exiting = false; G.epoch = m.ep;
        if (m.fresh) G.hunters = [null, null];
        for (let i = 0; i < 2; i++) {
          const old = G.hunters[i];
          G.hunters[i] = newHunter(i, ...m.sp[i]);
          if (old) { G.hunters[i].shots = old.shots; G.hunters[i].carts = old.carts; }
        }
        G.nudes = [];
        nudeAnims.length = 0;
        break;
      case "respawn":
        G.epoch = m.ep;
        for (let i = 0; i < 2; i++) {
          const old = G.hunters[i];
          G.hunters[i] = newHunter(i, ...m.sp[i]);
          if (old) { G.hunters[i].shots = old.shots; G.hunters[i].carts = old.carts; }
        }
        break;
      case "st": { // guest: world from host
        G.lives = m.lives; G.score = m.score; G.killed = m.killed; G.total = m.total; G.paused = m.paused; G.inter = m.inter;
        m.taken.forEach((i) => taken.add(i));
        if (G.nudes.length !== m.n.length) G.nudes = [];
        G.nudes = m.n.map((a, i) => {
          const o = G.nudes[i] || {};
          o.px = o.x ?? a[0]; o.py = o.y ?? a[1];
          o.x = a[0]; o.y = a[1]; o.rot = a[2]; o.state = a[3]; o.kind = a[4];
          pushSnap(o, a[0], a[1], a[2], Math.PI * 2);
          return o;
        });
        remoteHunter(0, m.h);
        G.hunters.forEach((h, i) => { if (h) h.held = h.dead ? 0 : m.held[i]; });
        G.netTime = performance.now();
        break;
      }
      case "me": // host: guest's hunter
        remoteHunter(1, m.h);
        break;
      case "fire": if (role === "host") resolveShot(m); break;
      case "pick": taken.add(m.id); break;
      case "exit": if (role === "host" && !G.over) hostNextLevel(m.side); break;
      case "die": {
        const h = G.hunters[m.i];
        if (h && m.i === me && m.ep === G.epoch) dieLocal(h, m.k);
        break;
      }
      case "over": G.over = true; break;
      case "pause": if (role === "host") { G.paused = m.on; } break;
      case "restart": if (role === "host") doRestart(); break;
      case "again": if (role === "host") hostStartGame(); break;
    }
  }

  function remoteHunter(i, s) {
    if (!s) return;
    if (role === "host" && s.ep !== G.epoch) return;   // sent before the last (re)spawn
    let h = G.hunters[i];
    if (!h) h = G.hunters[i] = newHunter(i, s.x, s.y, s.r);
    h.px = h.x; h.py = h.y; h.pr = h.r;
    h.x = s.x; h.y = s.y; h.r = s.r; h.shots = s.shots; h.carts = s.carts; h.grace = s.g;
    if (role === "host") h.dead = h.dead || s.dead;   // the host decides who died
    else h.dead = s.dead;
    h.anim.done = s.done;
    if (s.dead) { h.deathKind = s.k || h.deathKind; h.dt = s.dt; }
    h.present = true;
    pushSnap(h, s.x, s.y, s.r, 360);
    if (h.anim.f !== s.f) h.anim.enter(s.f);
  }

  function doRestart() { // host: Q - everybody back to the entry, keep score/lives/ammo
    if (G.over) return;
    respawnTeam();
    send({ t: "respawn", sp: spawnPoints(L.entry), ep: G.epoch });
  }

  // The connection restores itself: the server keeps this player's place by its id, the game
  // state stays in the page. A phone in the background silently loses its socket, so the
  // connection is also checked with "hb" messages (the server echoes them).
  let roomCode = "", retry = 0, retryTimer = null, stopNet = "", lastMsg = 0, hbSent = 0;
  const online = () => !!net && net.readyState === 1;
  // guest without the host (one of the two connections is down): the world stands still
  const noHost = () => role === "guest" && (!online() || !peerOn);

  function playerId() {
    let id = null;
    try { id = sessionStorage.getItem("player"); } catch (e) {}
    if (!id) {
      id = Array.from(crypto.getRandomValues(new Uint8Array(12)), (b) => b.toString(16).padStart(2, "0")).join("");
      try { sessionStorage.setItem("player", id); } catch (e) {}
    }
    return id;
  }
  const PLAYER = playerId();

  function dropNet() {
    if (!net) return;
    net.onmessage = net.onclose = null;
    try { net.close(); } catch (e) {}
    net = null;
  }
  function openNet() {
    clearTimeout(retryTimer);
    dropNet();
    const proto = location.protocol === "https:" ? "wss" : "ws";
    net = new WebSocket(proto + "://" + location.host + "/ws?room=" + encodeURIComponent(roomCode) + "&id=" + PLAYER + (role ? "&role=" + role : ""));
    lastMsg = performance.now(); hbSent = 0;
    net.onmessage = (e) => {
      lastMsg = performance.now();
      const m = JSON.parse(e.data);
      if (m.t !== "hb") onMsg(m);
    };
    net.onclose = lostNet;
  }
  function lostNet() {
    dropNet();
    peerOn = false;
    if (role === "host" && G.hunters[1]) G.hunters[1].present = false;
    ui.status();
    if (!stopNet) retryTimer = setTimeout(openNet, Math.min(3000, 300 * 2 ** retry++));
  }
  function checkNet() {
    if (!net) return;
    const now = performance.now();
    if (net.readyState !== 1) { if (now - lastMsg > 8000) lostNet(); return; }
    if (hbSent > lastMsg) { if (now - hbSent > 5000) lostNet(); }
    else if (now - lastMsg > 3000) { hbSent = now; send({ t: "hb" }); }
  }
  function wakeNet() {   // back from the background / the network is back
    if (stopNet) return;
    retry = 0;
    if (!net) return openNet();
    if (!online()) return;
    const n = net, at = hbSent = performance.now();
    send({ t: "hb" });
    setTimeout(() => { if (net === n && lastMsg < at) lostNet(); }, 2000);
  }
  function connect(room) {
    roomCode = room;
    openNet();
    setInterval(checkNet, 1000);
    window.addEventListener("online", wakeNet);
    window.addEventListener("pageshow", (e) => { if (e.persisted) wakeNet(); });
    document.addEventListener("visibilitychange", () => { if (!document.hidden) wakeNet(); });
  }

  // a phone stops the page in the background: pause, so nobody dies meanwhile
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden || !isTouch() || !L || G.over || G.paused) return;
    if (role === "host") { G.paused = true; hostTick(); } else send({ t: "pause", on: true });
  });

  // ---------------------------------------------------------------- main loop
  const nudeAnims = [];
  let lastTick = performance.now();

  function tick() {
    G.tick++;
    if (L) music(G.over ? TUNE_MENU : TUNE_GAME);
    applyVolume();
    document.body.classList.toggle("halted", G.paused || G.over || noHost());
    const h = G.hunters[me];
    if (h && L) {
      stepHunterLocal(h);
      if (role === "guest") send({ t: "me", h: hunterMsg(h) });
    }
    // remote hunter animation sounds are driven by received frames
    if (role === "host") hostTick();
    for (const o of G.hunters) {     // the fight is heard by both players
      if (o && o.dead && o.deathKind === "duo" && !o.fightHeard) { o.fightHeard = true; sound(114); }
    }
    // nude animations (both sides, from state)
    G.nudes.forEach((n, i) => {
      let a = nudeAnims[i];
      if (!a) { a = nudeAnims[i] = new Anim(S.nude, n.state === "dead" ? "hit" : "waiting"); a.audible = true; a.st = n.state; if (n.state === "dead") a.enter(29); }
      if (a.st !== n.state) {
        if (n.state === "go") a.go("walking");
        else if (n.state === "stop" || n.state === "hold") a.go("waiting");
        else if (n.state === "dead") a.go("hit");
        a.st = n.state;
      }
      a.step();
    });
  }

  function runTicks() {
    const now = performance.now();
    let n = 0;
    while (now - lastTick >= TICK && n++ < 12) {
      lastTick += TICK;
      tick();
    }
    if (now - lastTick > 1000) lastTick = now;
  }
  function loop() {
    runTicks();
    draw((performance.now() - lastTick) / TICK);
    requestAnimationFrame(loop);
  }

  // ---------------------------------------------------------------- drawing
  function draw(alpha) {
    const cw = canvas.clientWidth, ch = canvas.clientHeight;
    const dpr = Math.min(window.devicePixelRatio || 1, isTouch() ? 2 : 4);   // phones: sharp enough, much faster
    if (canvas.width !== Math.round(cw * dpr) || canvas.height !== Math.round(ch * dpr)) {
      canvas.width = Math.round(cw * dpr); canvas.height = Math.round(ch * dpr);
    }
    const sc = Math.min(cw / W, ch / H) * dpr;
    const ox = (canvas.width - W * sc) / 2, oy = (canvas.height - H * sc) / 2;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.fillStyle = "#111";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.setTransform(sc, 0, 0, sc, ox, oy);
    if (!L) { if (noHost() || stopNet) drawOverlay(); return; }
    ctx.save();
    ctx.beginPath(); ctx.rect(0, 0, W, H); ctx.clip();
    ctx.drawImage(backdrop(sc), 0, 0, W, H);
    const at = (o, k) => o.snaps && o.snaps.length ? sampleSnap(o)[k]
      : o["p" + k] + (o[k] - o["p" + k]) * Math.min(1, alpha);
    const objs = L.objs;
    const put = (sym, x, y, rot, f, pal) => {
      ctx.save(); ctx.translate(x, y); if (rot) ctx.rotate(rot);
      lib.draw(ctx, sym, f || 0, G.tick, { pal }); ctx.restore();
    };
    for (const o of objs) if (o.k === "rock") put(S.rock, ...cellCenter(o.x, o.y));
    for (const o of objs) if (o.k === "plant") put(S.plant, ...cellCenter(o.x, o.y));
    const duo = [];
    G.nudes.forEach((n, i) => {
      if (n.state === "away") return;
      const a = nudeAnims[i];
      put(S.nude, at(n, "x"), at(n, "y"), n.snaps && n.snaps.length ? sampleSnap(n).r : n.rot, a ? a.f : 0, n.kind === FRONT ? FRONT_SKIN : null);
    });
    for (const o of objs) if (o.k === "ammo" && !taken.has(o.id)) put(S.ammo, ...cellCenter(o.x, o.y));
    for (const h of G.hunters) {
      if (!h || !h.present) continue;
      if (h.dead && h.anim.done && h.deathKind !== "shot") continue;
      const x = at(h, "x"), y = at(h, "y");
      if (h.dead && h.deathKind === "duo") { duo.push([h, x, y]); continue; }
      if (h.dead && h.deathKind === "shot") { drawShotDeath(h, x, y, put); continue; }
      if (!h.dead && !SOLO) {
        ctx.beginPath(); ctx.arc(x, y, 17, 0, Math.PI * 2);
        ctx.strokeStyle = COLORS[h.i]; ctx.lineWidth = 3; ctx.globalAlpha = 0.8; ctx.stroke(); ctx.globalAlpha = 1;
      }
      if (h.grace > 0 && !h.dead && Math.floor(G.tick / 2) % 2) ctx.globalAlpha = 0.45;
      let r = h.snaps && h.snaps.length ? sampleSnap(h).r : h.pr + (((h.r - h.pr + 540) % 360) - 180) * Math.min(1, alpha);
      put(S.hunter, x, y, (r * Math.PI) / 180, h.anim.f, SKINS[h.i]);
      ctx.globalAlpha = 1;
    }
    for (const o of objs) if (o.k === "t1" || o.k === "t2") put(o.k === "t1" ? S.tree1 : S.tree2, ...cellCenter(o.x, o.y));
    for (const [h, x, y] of duo) drawDuoDeath(h, x, y, put);
    // player labels above the canopy
    ctx.font = "bold 13px 'Comic Relief', 'Comic Sans MS', sans-serif";
    ctx.textAlign = "center";
    for (const h of G.hunters) {
      if (!h || !h.present || h.dead) continue;
      const x = at(h, "x"), y = at(h, "y");
      if (h.held > 0) {     // time left until he breaks free
        ctx.save(); ctx.lineWidth = 5; ctx.strokeStyle = "#ffcc00";
        ctx.beginPath(); ctx.arc(x, y, 36, -Math.PI / 2, -Math.PI / 2 + (Math.PI * 2 * h.held) / HOLD_TICKS); ctx.stroke();
        ctx.restore();
      }
      if (SOLO) continue;
      ctx.fillStyle = COLORS[h.i];
      ctx.strokeStyle = "#000"; ctx.lineWidth = 3;
      const label = h.i === me ? "ТИ" : "ДРУГ";
      const lx = Math.max(22, Math.min(W - 22, x)), ly = Math.max(14, y - 26);
      ctx.strokeText(label, lx, ly); ctx.fillText(label, lx, ly);
    }
    ctx.restore();
    if (G.over) drawGameOver();
    else if (G.inter > 0) drawLevelScreen();
    else drawHud();
    if (!G.over || noHost() || stopNet) drawOverlay();
  }

  // held from the front and caught from behind: a big cloud of fight, things fly out of it,
  // then the two walk away, one of them in the hunter's hat
  function drawDuoDeath(h, x, y, put) {
    const t = h.dt || 0, fight = 42, pal = SKINS[h.i] || {};
    const hat = () => {
      ctx.fillStyle = pal["#cabd99"] || "#cabd99"; ctx.strokeStyle = "#000"; ctx.lineWidth = 2;
      ctx.beginPath(); ctx.arc(0, 0, 11, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
      ctx.fillStyle = pal["#dbd1b9"] || "#dbd1b9"; ctx.beginPath(); ctx.arc(0, 0, 6, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
    };
    const things = [
      () => { ctx.fillStyle = "#663300"; ctx.strokeStyle = "#000"; ctx.lineWidth = 2; ctx.beginPath(); ctx.roundRect(-9, -5, 18, 10, 4); ctx.roundRect(-9, -5, 7, 17, 3); ctx.fill(); ctx.stroke(); },
      () => { ctx.fillStyle = "#cccccc"; ctx.strokeStyle = "#000"; ctx.lineWidth = 2; ctx.beginPath(); ctx.rect(-4, -3, 32, 5); ctx.fill(); ctx.stroke(); ctx.fillStyle = "#663300"; ctx.beginPath(); ctx.rect(-18, -4, 15, 8); ctx.fill(); ctx.stroke(); },
      () => { ctx.scale(0.6, 0.6); lib.draw(ctx, S.ammo); },
      () => { ctx.fillStyle = pal["#576529"] || "#576529"; ctx.strokeStyle = "#000"; ctx.lineWidth = 2; ctx.beginPath(); ctx.moveTo(-10, -8); ctx.lineTo(10, -8); ctx.lineTo(9, 10); ctx.lineTo(2, 10); ctx.lineTo(0, 0); ctx.lineTo(-2, 10); ctx.lineTo(-9, 10); ctx.closePath(); ctx.fill(); ctx.stroke(); },
    ];
    const inside = (v, max) => Math.max(18, Math.min(max - 18, v));
    ctx.save();
    if (t > DUO_TICKS - 8) ctx.globalAlpha = Math.max(0, (DUO_TICKS - t) / 8);
    things.forEach((draw, k) => {
      const k0 = 6 + k * 8, u = Math.min(1, (t - k0) / 9);
      if (u <= 0) return;
      const a = 0.7 + k * 1.75 + h.i, d = 85 * u, jump = Math.sin(u * Math.PI) * 30;
      ctx.save(); ctx.translate(inside(x + Math.cos(a) * d, W), inside(y + Math.sin(a) * d - jump, H)); ctx.rotate(u * 7 + k);
      draw(); ctx.restore();
    });
    if (t < fight) {
      const f = lib.label(S.hunter, "replay_scuffle"), grow = Math.min(1, 0.5 + t / 10);
      for (let k = 0; k < 3; k++) {
        const a = (k * Math.PI * 2) / 3 + Math.floor(t / 2) * 0.5, wob = 1 + 0.1 * Math.sin(t * 1.7 + k * 2);
        ctx.save(); ctx.translate(x + Math.cos(a) * 16, y + Math.sin(a) * 16); ctx.rotate(a * 0.6);
        ctx.scale(1.35 * grow * wob, 1.35 * grow * wob);
        lib.draw(ctx, S.hunter, f + ((t + k) % 3), 0, { pal: SKINS[h.i] }); ctx.restore();
      }
    } else {
      const d = (t - fight) * 4.5, side = x < W / 2 ? 1 : -1;
      [[side, -0.35, null], [side, 0.35, FRONT_SKIN]].forEach(([sx, sy, skin], k) => {
        const px = inside(x + sx * (14 + d), W), py = inside(y + sy * (50 + d), H), rot = Math.atan2(sx, -sy);
        put(S.nude, px, py, rot, t % 5, skin);
        if (k) { ctx.save(); ctx.translate(px, py); hat(); ctx.restore(); }
      });
    }
    ctx.restore();
  }

  // friendly fire: blood spreads, the hunter tips over onto his side and pales
  function drawShotDeath(h, x, y, put) {
    const t = Math.min(1, (h.dt || 0) / 10), fall = Math.min(1, (h.dt || 0) / 5);
    let seed = h.i * 97 + 13;
    const rnd2 = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
    ctx.save();
    ctx.translate(x, y);
    for (let k = 0; k < 9; k++) {
      const a = rnd2() * Math.PI * 2, d = rnd2() * 26 * t, r = (6 + rnd2() * 12) * t;
      ctx.fillStyle = k % 3 ? "rgba(170,0,0,.85)" : "rgba(120,0,0,.9)";
      ctx.beginPath(); ctx.ellipse(Math.cos(a) * d, Math.sin(a) * d, r, r * 0.7, a, 0, Math.PI * 2); ctx.fill();
    }
    ctx.restore();
    ctx.save();
    ctx.globalAlpha = 1 - 0.35 * t;
    ctx.translate(x + 6 * fall, y + 4 * fall);
    ctx.rotate(((h.r + 90 * fall) * Math.PI) / 180);
    ctx.scale(1, 1 - 0.3 * fall);
    ctx.filter = "grayscale(" + Math.round(60 * t) + "%)";
    lib.draw(ctx, S.hunter, lib.label(S.hunter, "stopped"), 0, { pal: SKINS[h.i] });
    ctx.restore();
    // a red cross over the body so both players see who is out
    if (t >= 1) {
      ctx.save(); ctx.translate(x, y - 30); ctx.strokeStyle = COLORS[h.i]; ctx.lineWidth = 4;
      ctx.beginPath(); ctx.moveTo(-7, -7); ctx.lineTo(7, 7); ctx.moveTo(7, -7); ctx.lineTo(-7, 7); ctx.stroke();
      ctx.restore();
    }
  }

  // the backdrop only changes with the level or the window size, so it is drawn once and reused
  const bg = { c: document.createElement("canvas"), L: null, sc: 0 };
  function backdrop(sc) {
    if (bg.L !== L || bg.sc !== sc) {
      bg.L = L; bg.sc = sc;
      bg.c.width = Math.ceil(W * sc); bg.c.height = Math.ceil(H * sc);
      const main = ctx;
      ctx = bg.c.getContext("2d");
      ctx.setTransform(bg.c.width / W, 0, 0, bg.c.height / H, 0, 0);
      drawBackdrop();
      ctx = main;
    }
    return bg.c;
  }

  function drawBackdrop() {
    const open = (s) => L.ex[s] || L.entry === s;
    const pick = (vert, horiz) => (vert && horiz ? 0 : vert ? 1 : horiz ? 2 : 3);
    const q = [
      [open("up"), open("left"), 0, 0, 1, 1, PIECES_LEFT],
      [open("up"), open("right"), W - 1, 0, -1, 1, PIECES_RIGHT],
      [open("down"), open("left"), 0, H, 1, -1, PIECES_LEFT],
      [open("down"), open("right"), W - 1, H, -1, -1, PIECES_RIGHT],
    ];
    q.forEach(([v, hz, x, y, sx, sy, set], i) => {
      let sym = set[pick(v, hz)];
      if (i === 2 && sym === 73) sym = PIECE_BL_OPEN1;
      ctx.save(); ctx.translate(x, y); ctx.scale(sx * (BD + 0.012), sy * (BD + 0.012));  // tiny overlap hides seams
      lib.draw(ctx, sym, 0, 0);
      ctx.restore();
    });
  }

  // the original's on-screen display, same places and sizes (its stage is 640x430)
  const FONT = "'Comic Relief', 'Comic Sans MS', sans-serif";
  function stageText(t, x, y, size, align, color) {   // y: top of the Flash text field
    ctx.font = size + "px " + FONT; ctx.textAlign = align; ctx.textBaseline = "alphabetic";
    ctx.fillStyle = color || "#fff"; ctx.fillText(t, x, y + size * 1.1);
  }
  function drawHud() {
    const put = (sym, x, y, k = 1, f = 0) => {
      ctx.save(); ctx.translate(x, y); ctx.scale(k, k); lib.draw(ctx, sym, f, 0); ctx.restore();
    };
    ctx.save(); ctx.scale(W / 640, H / 430);
    for (let i = 0; i < G.lives; i++) put(S.life, 21.85 + i * 41.3, 19.55);
    stageText(G.score, 637, 2.1, 28, "right");
    const h = G.hunters[me];
    put(S.bracket, 0, 0);
    put(S.shell, 515.35, 404.45);
    put(S.badge, 435.2, 401); put(S.cart, 435.1, 400.85, 0.661);
    put(S.badge, 590.65, 400.05); put(S.nude, 590.8, 405.9, 0.564, 32 + (G.tick % 10));
    stageText(h ? h.carts : 0, 460.7, 386, 28, "left");
    stageText(h ? h.shots : 0, 540.15, 386.1, 28, "left");
    const left = String(G.total - G.killed);
    stageText(left, left.length > 1 ? 609 : 613.95, 385.95, left.length > 1 ? 24 : 28, "left");
    stageText("Залишилось", 515.9, 357.1, 14, "center");
    ctx.restore();
  }

  // the original's screens between levels and after the game: text on black
  function drawLevelScreen() {
    const green = "#33cc00", n = L.objs.filter((o) => o.k === "ammo").length;
    ctx.save(); ctx.scale(W / 640, H / 430);
    ctx.fillStyle = "#000"; ctx.fillRect(0, 0, 640, 430);
    stageText("Вітаємо!!", 320, 73.25, 24, "center", green);
    stageText("Рівень " + G.level, 320, 171.15, 18, "center", green);
    stageText("Бонус " + (G.bonus || 0), 320, 208.9, 18, "center", green);
    if (PAIRS && G.level === PAIRS_FROM) stageText("Руді тримають спереду, решта заходить ззаду", 320, 245.05, 18, "center", green);
    if (G.extraLife) stageText("+1 життя", 320, 283.35, 18, "center", green);
    stageText("Патронташів на рівні: " + n, 320, 322.05, 18, "center", green);
    ctx.restore();
  }
  function drawGameOver() {
    ctx.save(); ctx.scale(W / 640, H / 430);
    ctx.fillStyle = "#000"; ctx.fillRect(0, 0, 640, 430);
    stageText("РАХУНОК: " + G.score, 320, 127, 28, "center");
    stageText(isTouch() ? "Торкнись екрана — нова гра" : "Натисни Enter — нова гра", 320, 241.8, 20, "center", "#ffcc00");
    ctx.restore();
  }

  function centerText(lines, y0) {
    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    lines.forEach(([t, size, color], i) => {
      ctx.font = "bold " + size + "px 'Comic Relief', 'Comic Sans MS', sans-serif";
      ctx.lineWidth = 5; ctx.strokeStyle = "#000"; ctx.strokeText(t, VW / 2, y0 + i * 44);
      ctx.fillStyle = color || "#fff"; ctx.fillText(t, VW / 2, y0 + i * 44);
    });
  }

  function drawOverlay() {
    ctx.save(); ctx.scale(VS, VS);
    drawMessages();
    ctx.restore();
  }
  function drawMessages() {
    const h = G.hunters[me];
    if (noHost() || stopNet) {
      ctx.fillStyle = "rgba(0,0,0,.55)"; ctx.fillRect(0, 0, VW, VH);
      centerText(stopNet ? [[stopNet, 40]] : online() ? [["Чекаємо друга", 44], ["Гра продовжиться, коли він повернеться", 22]]
        : [["Відновлюю зв'язок...", 44]], VH / 2 - 30);
    } else if (G.paused && !G.over) {
      ctx.fillStyle = "rgba(0,0,0,.55)"; ctx.fillRect(0, 0, VW, VH);
      centerText([["ПАУЗА", 52], [isTouch() ? "Торкнись екрана — продовжити" : "Esc — продовжити", 22]], VH / 2 - 30);
    } else if (h && h.held > 0) {
      centerText([["Тебе тримають!", 26, "#ffd24a"]], 60);
    } else if (h && h.dead) {
      const alive = G.hunters.some((o) => o && o.present && !o.dead);
      const who = h.deathKind === "shot" ? "Тебе підстрелив друг!" : h.deathKind === "duo" ? "Тебе оточили." : "Тебе вбили.";
      centerText([[SOLO || !G.hunters[1 - me] || !G.hunters[1 - me].present ? who : alive ? who + " Чекай, поки друг пройде рівень" : "Ви обидва загинули", 22, "#ffd24a"]], 60);
    }
  }

  // ---------------------------------------------------------------- input
  window.addEventListener("keydown", (e) => {
    if (!L) return;
    if (["KeyW", "KeyA", "KeyS", "KeyD", "Space", "KeyR", "KeyQ", "Escape", "Enter"].includes(e.code)) e.preventDefault();
    if (e.repeat) return;
    document.body.classList.remove("touch");
    keys.add(e.code);
    if (["KeyW", "KeyA", "KeyS", "KeyD"].includes(e.code)) lastKey = e.code;
    const h = G.hunters[me];
    if (e.code === "Space" && h) fire(h);
    if (e.code === "KeyR" && h) reload(h);
    if (e.code === "Escape") togglePause();
    if (e.code === "KeyQ") restartLevel();
    if (e.code === "Enter" && G.over) newGame();
  });
  window.addEventListener("keyup", (e) => keys.delete(e.code));
  window.addEventListener("blur", () => { keys.clear(); stick.on = false; });

  function togglePause() {
    if (role === "host") G.paused = !G.paused; else send({ t: "pause", on: !G.paused });
  }
  function restartLevel() { if (role === "host") doRestart(); else send({ t: "restart" }); }
  function newGame() { if (role === "host") hostStartGame(); else send({ t: "again" }); }

  // ---------------------------------------------------------------- touch controls
  function isTouch() { return document.body.classList.contains("touch"); }

  function setupTouch() {
    const el = (id) => document.getElementById(id);
    if (window.matchMedia("(pointer: coarse)").matches) document.body.classList.add("touch");
    window.addEventListener("touchstart", () => document.body.classList.add("touch"), { passive: true });

    // joystick: appears under the finger anywhere in the left zone
    const zone = el("zone"), base = el("stick"), knob = el("knob");
    let id = null, cx = 0, cy = 0;
    const R = 50;
    // a phone held upright shows the game turned by 90 degrees (see index.html)
    const point = (e) => matchMedia("(orientation: portrait)").matches ? [e.clientY, window.innerWidth - e.clientX] : [e.clientX, e.clientY];
    const move = (e) => {
      const [x, y] = point(e), dx = x - cx, dy = y - cy, d = Math.hypot(dx, dy), k = d > R ? R / d : 1;
      knob.style.transform = `translate(${dx * k}px, ${dy * k}px)`;
      stick.on = d > 12;
      stick.walk = d > 28;
      if (stick.on) stick.a = (Math.atan2(dy, dx) * 180) / Math.PI;
    };
    let armed = false;    // the finger went down while paused / after the game: a tap continues
    const end = (e) => {
      if (e.pointerId !== id) return;
      if (e.type === "pointerup" && armed && Math.hypot(point(e)[0] - cx, point(e)[1] - cy) < 15) resume();
      id = null; stick.on = false;
      knob.style.transform = ""; base.style.left = base.style.top = base.style.bottom = "";
    };
    zone.addEventListener("pointerdown", (e) => {
      if (id !== null) return;
      armed = G.over || G.paused;
      id = e.pointerId; [cx, cy] = point(e);
      try { zone.setPointerCapture(id); } catch (err) {}
      base.style.left = cx - base.offsetWidth / 2 + "px";
      base.style.top = cy - base.offsetHeight / 2 + "px";
      base.style.bottom = "auto";
      move(e);
    });
    zone.addEventListener("pointermove", (e) => { if (e.pointerId === id) move(e); });
    ["pointerup", "pointercancel", "lostpointercapture"].forEach((t) => zone.addEventListener(t, end));

    // buttons act on touch down, not on release
    const press = (name, fn) => el(name).addEventListener("pointerdown", (e) => { e.preventDefault(); if (L) fn(G.hunters[me]); });
    press("bFire", (h) => h && fire(h));
    press("bReload", (h) => h && reload(h));
    press("bPause", togglePause);
    press("bRestart", restartLevel);
    const root = document.documentElement;
    if (root.requestFullscreen) el("bFull").addEventListener("pointerup", () => {
      if (document.fullscreenElement) document.exitFullscreen();
      else root.requestFullscreen().then(() => screen.orientation.lock("landscape")).catch(() => {});
    });
    else el("bFull").style.display = "none";   // iPhone has no fullscreen for pages

    const resume = () => { if (!L) return; if (G.over) newGame(); else if (G.paused) togglePause(); };
    let canvasArmed = false;
    canvas.addEventListener("pointerdown", () => { canvasArmed = G.over || G.paused; });
    canvas.addEventListener("pointerup", () => { if (canvasArmed && isTouch()) resume(); canvasArmed = false; });
    // iOS ignores user-scalable=no: only cancelling the touch itself stops its double-tap zoom
    for (const node of [canvas, el("touch")])
      for (const t of ["touchstart", "touchend"])
        node.addEventListener(t, (e) => { if (e.cancelable) e.preventDefault(); }, { passive: false });
    document.addEventListener("contextmenu", (e) => { if (isTouch()) e.preventDefault(); });
  }

  // ---------------------------------------------------------------- lobby / start
  const ui = {
    status(text) {
      const el = document.getElementById("status");
      if (!el) return;
      el.style.color = G.verWarn ? "#ff6b5b" : "";
      if (G.verWarn && !text) text = G.verWarn + ": закрийте вкладки й відкрийте посилання заново (Ctrl+F5)";
      if (SOLO) return;
      if (stopNet) text = stopNet;
      else if (!online()) text = "Відновлюю зв'язок...";
      const waiting = !text && !G.verWarn && role === "host" && !peerOn;
      el.classList.toggle("invite", waiting);   // a button: tap copies the invitation link
      // an installed app has no address bar, so the host sees the room code here
      const app = matchMedia("(display-mode: standalone), (display-mode: fullscreen)").matches || navigator.standalone;
      const code = app ? " · код " + new URLSearchParams(location.search).get("room") : "";
      el.textContent = text || (role === "host" ? (peerOn ? "Друг у грі" : "Чекаємо друга" + code) : role === "guest" ? "Ти в грі друга" : "");
    },
  };

  // navigator.clipboard exists only over https, so there is the old way too
  async function copyText(t) {
    try { await navigator.clipboard.writeText(t); return true; } catch (e) {}
    const a = document.createElement("textarea");
    a.value = t; a.readOnly = true;
    a.style.cssText = "position:fixed;top:0;left:0;width:1px;height:1px;opacity:0;font-size:16px;-webkit-user-select:text;user-select:text";
    document.body.appendChild(a);
    a.focus({ preventScroll: true }); a.select(); a.setSelectionRange(0, t.length);
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (e) {}
    a.remove();
    return ok;
  }
  async function copyInvite() {
    const el = document.getElementById("status");
    if (!el.classList.contains("invite")) return;
    const ok = await copyText(location.href);
    if (!el.classList.contains("invite")) return;   // the friend has just joined
    el.textContent = ok ? "Посилання скопійовано" : "Не вдалося скопіювати";
    setTimeout(() => ui.status(), 2000);
  }

  // zoom by pinch or double tap is off everywhere, the lobby included
  let lastTap = 0;
  document.addEventListener("touchend", (e) => {
    const now = Date.now(), quick = now - lastTap < 350;
    lastTap = now;
    if (quick && e.cancelable && !e.target.closest("button, input")) e.preventDefault();
  }, { passive: false });
  ["gesturestart", "dblclick"].forEach((t) => document.addEventListener(t, (e) => {
    if (!e.target.closest || !e.target.closest("input")) e.preventDefault();
  }));

  async function start() {
    // offline copy + installable app; browsers allow it only over https (or on localhost)
    if ("serviceWorker" in navigator) navigator.serviceWorker.register("sw.js").catch(() => {});
    const vEl = document.getElementById("version");
    if (vEl) vEl.textContent = "Версія " + VERSION;
    // the canvas does not wait for web fonts by itself
    const fonts = Promise.all(["16px", "bold 16px"].map((f) => document.fonts.load(f + " 'Comic Relief'", "Aя0"))).catch(() => {});
    lib = await window.SwfLib.load("assets/assets.json");
    await Promise.race([fonts, new Promise((r) => setTimeout(r, 3000))]);
    loadSounds();
    canvas = document.getElementById("game");
    ctx = canvas.getContext("2d");
    window.__game = { G, get audio() { return { state: actx && actx.state, tune: tuneSrc && tune, music: musicBus && musicBus.gain.value, fx: fxBus && fxBus.gain.value }; }, get L() { return L; }, get role() { return role; } }; // for debugging
    const room = new URLSearchParams(location.search).get("room");
    if (SOLO || room) {
      document.getElementById("lobby").style.display = "none";
      document.body.classList.add("playing");
      setupTouch();
      document.getElementById("status").addEventListener("click", copyInvite);
      if (SOLO) { role = "host"; hostStartGame(); } else connect(room);
      lastTick = performance.now();
      setInterval(runTicks, TICK / 2);
      // browsers slow timers of hidden or covered windows down to 1 per second; a worker's
      // timer keeps running, so the host keeps simulating even when its window is behind others
      try {
        const wk = new Worker(URL.createObjectURL(new Blob(["setInterval(() => postMessage(0), 20)"], { type: "text/javascript" })));
        wk.onmessage = runTicks;
      } catch (e) {}
      requestAnimationFrame(loop);
    } else {
      drawTitle();
      applyVolume();
      const wait = setInterval(() => { music(TUNE_MENU); if (tuneSrc || !actx) clearInterval(wait); }, 100);
      for (const k in vol) {
        const el = document.getElementById("vol-" + k);
        el.value = vol[k];
        el.addEventListener("input", () => {
          vol[k] = +el.value; applyVolume();
          try { localStorage.setItem("vol." + k, vol[k]); } catch (e) {}
        });
        if (k === "fx") el.addEventListener("change", () => sound(133));   // a shot, to hear the level
      }
    }
  }

  function drawTitle() {
    const c = document.getElementById("title");
    const t = c.getContext("2d");
    const b = lib.bounds(S.title);
    const s = Math.min(720 / (b.x1 - b.x0), c.height / (b.y1 - b.y0));   // 720: the canvas itself is narrower and cuts off the empty strip on the right
    t.setTransform(s, 0, 0, s, -b.x0 * s, -b.y0 * s);
    lib.draw(t, S.title);
  }

  window.AssHunter = { start, solo() { location.search = "?solo=1"; }, pairs() { location.search = "?solo=new"; }, menu() {
    send({ t: "bye" }); stopNet = "Вихід...";     // frees the place at once
    setTimeout(() => { location.href = location.pathname; }, online() ? 100 : 0);
  }, newRoom() {
    const code = Math.random().toString(36).slice(2, 8).toUpperCase();
    location.search = "?room=" + code;
  }, join(code) {
    code = (code || "").trim().toUpperCase().replace(/[^A-Z0-9]/g, "");
    if (code) location.search = "?room=" + code;
  } };
})();
