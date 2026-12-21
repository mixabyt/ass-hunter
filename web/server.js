// Ass Hunter co-op: static file server + WebSocket relay. No dependencies.
// The game logic runs in the players' browsers; this server only passes
// messages between the two players of a room.
//
//   node server.js            (PORT env var, default 8080; HOST env var, default all interfaces)
//
// Client protocol: connect to  ws(s)://host/ws?room=CODE
//   server -> client  {t:"hello", role:"host"|"guest"}   on connect
//   server -> client  {t:"peer", on:true|false}         partner joined / left
//   anything else a client sends is forwarded as-is to the other player.
"use strict";
const http = require("http");
const fs = require("fs");
const path = require("path");
const crypto = require("crypto");

const PORT = +process.env.PORT || 8080;
const HOST = process.env.HOST || undefined;
const MAX_MSG = 64 * 1024;     // a game message is well under 4 KB
const MAX_ROOMS = 500;
const ROOT = path.join(__dirname, "public");
const TYPES = {
  ".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
  ".json": "application/json", ".mp3": "audio/mpeg", ".css": "text/css", ".png": "image/png",
  ".ico": "image/x-icon",
};

const server = http.createServer((req, res) => {
  if (req.method !== "GET" && req.method !== "HEAD") { res.writeHead(405); return res.end(); }
  let p;
  try { p = decodeURIComponent(new URL(req.url, "http://x").pathname); }
  catch { res.writeHead(400); return res.end(); }
  if (p.endsWith("/")) p += "index.html";
  const file = path.join(ROOT, path.normalize(p).replace(/^(\.\.[/\\])+/, ""));
  if (!file.startsWith(ROOT + path.sep) || p.includes("\0")) { res.writeHead(403); return res.end(); }
  fs.stat(file, (err, st) => {
    if (err || !st.isFile()) { res.writeHead(404); return res.end("not found"); }
    res.writeHead(200, {
      "Content-Type": TYPES[path.extname(file)] || "application/octet-stream",
      "Content-Length": st.size,
      "Cache-Control": "no-cache",
      "X-Content-Type-Options": "nosniff",
      "Referrer-Policy": "no-referrer",
    });
    if (req.method === "HEAD") return res.end();
    fs.createReadStream(file).pipe(res);
  });
});

// ---------- minimal WebSocket (RFC 6455): text frames, ping/pong, close ----------
// A room has two places: 0 = host, 1 = guest. A place belongs to a player id and is kept for a
// while after the connection drops, so a phone that went to the background can come back.
const KEEP = +process.env.KEEP_MS || 10 * 60 * 1000;
const rooms = new Map(); // code -> { p: [{ id, sock }, { id, sock }], timer }

function send(sock, text) {
  if (!sock || sock.destroyed) return;
  const data = Buffer.from(text);
  let head;
  if (data.length < 126) head = Buffer.from([0x81, data.length]);
  else if (data.length < 65536) { head = Buffer.alloc(4); head[0] = 0x81; head[1] = 126; head.writeUInt16BE(data.length, 2); }
  else { head = Buffer.alloc(10); head[0] = 0x81; head[1] = 127; head.writeBigUInt64BE(BigInt(data.length), 2); }
  sock.write(Buffer.concat([head, data]));
}

// the host is gone for good: the guest becomes host (its page starts a new game)
function promote(room) {
  const [host, guest] = room.p;
  host.id = guest.id; host.sock = guest.sock;
  guest.id = guest.sock = null;
  const s = host.sock;
  host.sock = null;                                // the page reloads and connects again with its id
  send(s, '{"t":"hello","role":"host"}');
}

// somebody is away: wait KEEP ms, then free the place or the whole room
function watch(code, room) {
  const [host, guest] = room.p;
  clearTimeout(room.timer);
  if (rooms.get(code) !== room) return;
  if (!host.id && !guest.id) return rooms.delete(code);
  if (host.sock) return;
  room.timer = setTimeout(() => {
    if (guest.sock) { promote(room); watch(code, room); } else rooms.delete(code);
  }, KEEP);
  room.timer.unref();
}

server.on("upgrade", (req, sock) => {
  const url = new URL(req.url, "http://x");
  const key = req.headers["sec-websocket-key"];
  if (url.pathname !== "/ws" || !key) return sock.destroy();
  const code = (url.searchParams.get("room") || "").toUpperCase().replace(/[^A-Z0-9]/g, "").slice(0, 12);
  if (!code) return sock.destroy();
  if (!rooms.has(code) && rooms.size >= MAX_ROOMS) {
    // full: give up the oldest room that nobody is connected to
    const idle = [...rooms].find(([, r]) => !r.p[0].sock && !r.p[1].sock);
    if (!idle) return sock.destroy();
    clearTimeout(idle[1].timer); rooms.delete(idle[0]);
  }
  const accept = crypto.createHash("sha1").update(key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest("base64");
  sock.write("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n" +
             "Sec-WebSocket-Accept: " + accept + "\r\n\r\n");
  sock.setNoDelay(true);
  sock.setTimeout(60000, () => sock.destroy());   // the game sends ~12 messages a second

  const id = (url.searchParams.get("id") || crypto.randomUUID()).slice(0, 40);
  const want = url.searchParams.get("role");       // the role a returning player had
  const room = rooms.get(code) || { p: [{ id: null, sock: null }, { id: null, sock: null }], timer: null };
  rooms.set(code, room);
  const [host, guest] = room.p;
  const place = host.id === id ? host : guest.id === id ? guest
    : !host.id && want !== "guest" ? host
    : !guest.sock ? guest : null;                  // a new friend may take a disconnected guest's place
  if (!place) { send(sock, '{"t":"full"}'); return sock.end(); }
  const old = place.sock;
  place.id = id; place.sock = sock;
  if (old) { send(old, '{"t":"replaced"}'); old.end(); }
  const other = () => (place.sock === sock ? (place === host ? guest : host).sock : null);
  send(sock, JSON.stringify({ t: "hello", role: place === host ? "host" : "guest" }));
  if (other()) { send(sock, '{"t":"peer","on":true}'); send(other(), '{"t":"peer","on":true}'); }
  watch(code, room);

  let buf = Buffer.alloc(0);
  let frag = [];
  sock.on("data", (chunk) => {
    buf = Buffer.concat([buf, chunk]);
    while (buf.length >= 2) {
      const op = buf[0] & 0x0f, fin = buf[0] & 0x80, masked = buf[1] & 0x80;
      let len = buf[1] & 0x7f, o = 2;
      if (len === 126) { if (buf.length < 4) return; len = buf.readUInt16BE(2); o = 4; }
      else if (len === 127) { if (buf.length < 10) return; len = Number(buf.readBigUInt64BE(2)); o = 10; }
      if (len > MAX_MSG || !masked) return sock.destroy();
      const mo = o; if (masked) o += 4;
      if (buf.length < o + len) return;
      let payload = buf.subarray(o, o + len);
      if (masked) { const m = buf.subarray(mo, mo + 4); payload = Buffer.from(payload.map((v, i) => v ^ m[i & 3])); }
      buf = buf.subarray(o + len);
      if (op === 8) { sock.end(Buffer.from([0x88, 0])); return; }
      if (op === 9) { sock.write(Buffer.concat([Buffer.from([0x8a, payload.length]), payload])); continue; }
      if (op === 1 || op === 0) {
        frag.push(payload);
        if (frag.length > 16) return sock.destroy();
        if (fin) { const text = Buffer.concat(frag).toString(); frag = []; onText(text); }
      }
    }
  });
  function onText(text) {
    if (text === '{"t":"hb"}') return send(sock, text);        // is the connection alive?
    if (text === '{"t":"bye"}') { if (place.sock === sock) place.id = null; return bye(); }   // left for good
    send(other(), text);
  }
  function bye() {
    if (place.sock !== sock) return;               // already replaced by a newer connection
    const o = other();
    place.sock = null;
    if (o) send(o, '{"t":"peer","on":false}');
    if (!host.id && guest.sock) promote(room);
    watch(code, room);
  }
  sock.on("close", bye);
  sock.on("error", bye);
});

server.on("clientError", (err, sock) => sock.destroy());
server.headersTimeout = 15000;
server.requestTimeout = 30000;
server.listen(PORT, HOST, () => console.log("Ass Hunter co-op on http://localhost:" + PORT));
