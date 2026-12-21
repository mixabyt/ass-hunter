// Draws the vector graphics exported by tools/swfassets.py onto a canvas.
// Usage:
//   const lib = await SwfLib.load("assets/assets.json");
//   lib.draw(ctx, charId, frame, tick)   // ctx already transformed to where the symbol goes
(function () {
  class SwfLib {
    static async load(url) {
      const data = await (await fetch(url)).json();
      return new SwfLib(data);
    }

    constructor(data) {
      this.shapes = {};
      for (const [id, sh] of Object.entries(data.shapes)) {
        this.shapes[id] = {
          b: sh.b,
          l: sh.l.map((L) => ({ ...L, p: new Path2D(L.d) })),
        };
      }
      this.sprites = data.sprites;
      this.sounds = data.sounds;
    }

    frameCount(id) {
      const s = this.sprites[id];
      return s ? s.f.length : 1;
    }

    label(id, name) {
      const s = this.sprites[id];
      return s && name in s.labels ? s.labels[name] : -1;
    }

    // fill one shape style
    _fill(ctx, L, pal) {
      const s = L.s;
      if (s.k === "s") {
        ctx.fillStyle = (pal && pal[s.c]) || s.c;
        ctx.fill(L.p);
        return;
      }
      ctx.save();
      ctx.clip(L.p);
      const m = s.m;
      ctx.transform(m[0], m[1], m[2], m[3], m[4], m[5]);
      let g;
      if (s.k === "lg") g = ctx.createLinearGradient(-819.2, 0, 819.2, 0);
      else g = ctx.createRadialGradient(0, 0, 0, 0, 0, 819.2);
      for (const [r, c] of s.g) g.addColorStop(r, c);
      ctx.fillStyle = g;
      ctx.fillRect(-20000, -20000, 40000, 40000);
      ctx.restore();
    }

    drawShape(ctx, id, pal) {   // pal: optional {original colour: new colour}
      const sh = this.shapes[id];
      if (!sh) return;
      for (const L of sh.l) {
        if (L.t === "f") this._fill(ctx, L, pal);
        else {
          ctx.lineWidth = L.w;
          ctx.strokeStyle = L.c;
          ctx.lineCap = "round";
          ctx.lineJoin = "round";
          ctx.stroke(L.p);
        }
      }
    }

    // frameOf(childPlacement) lets the caller pick frames of nested sprites;
    // by default nested sprites loop with the global tick.
    draw(ctx, id, frame = 0, tick = 0, opts = {}) {
      if (this.shapes[id]) return this.drawShape(ctx, id, opts.pal);
      const sp = this.sprites[id];
      if (!sp || !sp.f.length) return;
      const list = sp.f[Math.max(0, Math.min(sp.f.length - 1, frame))];
      let clipUntil = -1;
      for (const pl of list) {
        const [cid, m, alpha, clipDepth, depth, name] = pl;
        if (clipUntil >= 0 && depth > clipUntil) {
          ctx.restore();
          clipUntil = -1;
        }
        if (opts.hide && name && opts.hide.includes(name)) continue;
        if (clipDepth) {
          ctx.save();
          const path = new Path2D();
          this._collect(path, cid, new DOMMatrix(m), tick);
          ctx.clip(path);
          clipUntil = clipDepth;
          continue;
        }
        ctx.save();
        ctx.transform(m[0], m[1], m[2], m[3], m[4], m[5]);
        if (alpha < 1) ctx.globalAlpha *= alpha;
        let f = 0;
        if (this.sprites[cid]) {
          const forced = opts.frames && name && opts.frames[name];
          f = forced !== undefined ? forced : tick % this.sprites[cid].f.length;
        }
        this.draw(ctx, cid, f, tick, opts);
        ctx.restore();
      }
      if (clipUntil >= 0) ctx.restore();
    }

    _collect(path, id, mat, tick) {
      if (this.shapes[id]) {
        for (const L of this.shapes[id].l) if (L.t === "f") path.addPath(L.p, mat);
        return;
      }
      const sp = this.sprites[id];
      if (!sp || !sp.f.length) return;
      for (const pl of sp.f[tick % sp.f.length]) {
        const m = pl[1];
        this._collect(path, pl[0], mat.multiply(new DOMMatrix(m)), tick);
      }
    }

    // bounding box (pixels) of a symbol at a frame, in its own coordinates
    bounds(id, frame = 0) {
      if (this.shapes[id]) {
        const b = this.shapes[id].b;
        return { x0: b[0], y0: b[1], x1: b[2], y1: b[3] };
      }
      const sp = this.sprites[id];
      const r = { x0: Infinity, y0: Infinity, x1: -Infinity, y1: -Infinity };
      if (!sp || !sp.f.length) return r;
      for (const [cid, m] of sp.f[Math.min(frame, sp.f.length - 1)]) {
        const c = this.bounds(cid, 0);
        if (!isFinite(c.x0)) continue;
        for (const [x, y] of [[c.x0, c.y0], [c.x1, c.y0], [c.x0, c.y1], [c.x1, c.y1]]) {
          const X = m[0] * x + m[2] * y + m[4];
          const Y = m[1] * x + m[3] * y + m[5];
          r.x0 = Math.min(r.x0, X); r.x1 = Math.max(r.x1, X);
          r.y0 = Math.min(r.y0, Y); r.y1 = Math.max(r.y1, Y);
        }
      }
      return r;
    }
  }
  window.SwfLib = SwfLib;
})();
