// Prompter server: sync of scripts between devices + phone remote over WebSocket.
//
// HTTP (JSON, CORS open: access is by secret key, not by origin)
//   GET  /                    health check
//   POST /api/space           -> {key}               new sync space
//   POST /api/pair  {key}     -> {code, exp}         6-digit code for another device, 10 min
//   GET  /api/pair/:code      -> {key}               join by code
//   POST /api/sync  {key, since, changes, dev} -> {seq, changes}
//
// WebSocket /ws, JSON messages
//   -> {t:'join', room:'sfl-…', role:'prompter'|'remote'}
//   -> {t:'cmd', c}            remote -> prompters of the room; answer {t:'ack', c, n}
//   -> {t:'status', d}         prompter -> remotes of the room (last one is kept for new remotes)
//   -> {t:'watch', key, dev}   get {t:'changed'} when another device of the space has synced
//   -> {t:'ping'}              answer {t:'pong'}
//   <- {t:'peers', prompters, remotes}  to everyone in the room on every change

const http = require('http');
const crypto = require('crypto');
const { WebSocketServer } = require('ws');
const makeStore = require('./store');

const PORT = Number(process.env.PORT) || 8080;
const store = makeStore(process.env.DATABASE_URL || '');

const KEY_RE = /^[A-Za-z0-9_-]{22,64}$/;
const ROOM_RE = /^sfl-[a-z0-9]{8,64}$/;
const CMDS = new Set(['toggle', 'play', 'pause', 'faster', 'slower', 'bigger', 'smaller', 'back', 'fwd', 'top', 'status']);
const PAIR_TTL = 10 * 60 * 1000;

/* ---------- small helpers ---------- */
const newKey = () => crypto.randomBytes(18).toString('base64url'); // 24 chars, 144 bits
const ipOf = req => String(req.headers['x-forwarded-for'] || req.socket.remoteAddress || '').split(',')[0].trim();

// fixed-window rate limit: name -> ip -> {n, until}
const hits = new Map();
function limited(name, ip, max, windowMs) {
  const k = name + ' ' + ip, now = Date.now();
  let h = hits.get(k);
  if (!h || h.until < now) { h = { n: 0, until: now + windowMs }; hits.set(k, h); }
  return ++h.n > max;
}

const pairs = new Map(); // code -> {key, exp}
setInterval(() => {
  const now = Date.now();
  for (const [c, p] of pairs) if (p.exp < now) pairs.delete(c);
  for (const [k, h] of hits) if (h.until < now) hits.delete(k);
}, 60_000).unref();

function send(res, code, obj) {
  res.writeHead(code, {
    'Content-Type': 'application/json; charset=utf-8',
    'Access-Control-Allow-Origin': '*',
    'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
    'Access-Control-Allow-Headers': 'Content-Type',
    'Access-Control-Max-Age': '86400',
    'Cache-Control': 'no-store',
  });
  res.end(JSON.stringify(obj));
}

function body(req, max = 8 * 1024 * 1024) {
  return new Promise((ok, fail) => {
    let size = 0; const parts = [];
    req.on('data', d => { size += d.length; if (size > max) { fail(Object.assign(new Error('too big'), { code: 413 })); req.destroy(); } else parts.push(d); });
    req.on('end', () => { try { ok(parts.length ? JSON.parse(Buffer.concat(parts).toString('utf8')) : {}); } catch (e) { fail(Object.assign(e, { code: 400 })); } });
    req.on('error', fail);
  });
}

/* ---------- HTTP API ---------- */
async function api(req, res) {
  const url = new URL(req.url, 'http://x');
  const p = url.pathname, ip = ipOf(req);
  if (req.method === 'OPTIONS') return send(res, 204, {});
  if (req.method === 'GET' && (p === '/' || p === '/health')) return send(res, 200, { ok: true, name: 'prompter-server', store: process.env.DATABASE_URL ? 'postgres' : 'memory' });

  if (req.method === 'POST' && p === '/api/space') {
    if (limited('space', ip, 30, 3600_000)) return send(res, 429, { error: 'rate' });
    const key = newKey();
    await store.createSpace(key);
    return send(res, 200, { key });
  }

  if (req.method === 'POST' && p === '/api/pair') {
    if (limited('pairnew', ip, 60, 3600_000)) return send(res, 429, { error: 'rate' });
    const { key } = await body(req, 4096);
    if (!KEY_RE.test(key || '') || !(await store.hasSpace(key))) return send(res, 404, { error: 'space' });
    for (const [c, v] of pairs) if (v.key === key) pairs.delete(c); // one live code per space
    let code;
    do { code = String(crypto.randomInt(0, 1_000_000)).padStart(6, '0'); } while (pairs.has(code));
    const exp = Date.now() + PAIR_TTL;
    pairs.set(code, { key, exp });
    return send(res, 200, { code, exp });
  }

  const m = p.match(/^\/api\/pair\/(\d{6})$/);
  if (req.method === 'GET' && m) {
    // 10^6 codes, 20 tries a minute per address: guessing is hopeless within 10 minutes
    if (limited('pairget', ip, 20, 60_000)) return send(res, 429, { error: 'rate' });
    const v = pairs.get(m[1]);
    if (!v || v.exp < Date.now()) return send(res, 404, { error: 'code' });
    return send(res, 200, { key: v.key });
  }

  if (req.method === 'POST' && p === '/api/sync') {
    if (limited('sync', ip, 600, 60_000)) return send(res, 429, { error: 'rate' });
    const b = await body(req);
    if (!KEY_RE.test(b.key || '')) return send(res, 404, { error: 'space' });
    const changes = Array.isArray(b.changes) ? b.changes.slice(0, 1000) : [];
    const since = Math.max(0, Number(b.since) || 0);
    const r = await store.sync(b.key, changes, since);
    if (!r) return send(res, 404, { error: 'space' });
    if (r.changed) notify(b.key, String(b.dev || ''));
    return send(res, 200, { seq: r.seq, changes: r.changes });
  }

  send(res, 404, { error: 'not found' });
}

const server = http.createServer((req, res) => {
  api(req, res).catch(e => {
    if (!e.code || typeof e.code !== 'number') console.error(e);
    if (!res.headersSent) send(res, typeof e.code === 'number' ? e.code : 500, { error: 'server' });
  });
});

/* ---------- WebSocket: remote rooms and sync notifications ---------- */
const rooms = new Map();    // room -> {prompters:Set, remotes:Set, last:string|null}
const watchers = new Map(); // key -> Set(ws)

function room(name) {
  let r = rooms.get(name);
  if (!r) { r = { prompters: new Set(), remotes: new Set(), last: null }; rooms.set(name, r); }
  return r;
}
const out = (ws, obj) => { if (ws.readyState === 1) ws.send(typeof obj === 'string' ? obj : JSON.stringify(obj)); };

function peers(name) {
  const r = rooms.get(name); if (!r) return;
  const msg = JSON.stringify({ t: 'peers', prompters: r.prompters.size, remotes: r.remotes.size });
  for (const ws of [...r.prompters, ...r.remotes]) out(ws, msg);
}

function leave(ws) {
  if (ws.room) {
    const r = rooms.get(ws.room);
    if (r) {
      r.prompters.delete(ws); r.remotes.delete(ws);
      peers(ws.room);
      // keep the last status for a while so a remote opened later still sees it
      if (!r.prompters.size && !r.remotes.size) {
        const name = ws.room;
        setTimeout(() => { const q = rooms.get(name); if (q && !q.prompters.size && !q.remotes.size) rooms.delete(name); }, 10 * 60_000).unref();
      }
    }
    ws.room = null;
  }
  if (ws.key) { const s = watchers.get(ws.key); if (s) { s.delete(ws); if (!s.size) watchers.delete(ws.key); } ws.key = null; }
}

function notify(key, dev) {
  const s = watchers.get(key); if (!s) return;
  for (const ws of s) if (ws.dev !== dev) out(ws, { t: 'changed' });
}

const wss = new WebSocketServer({ noServer: true, maxPayload: 16 * 1024 });
server.on('upgrade', (req, sock, head) => {
  if (new URL(req.url, 'http://x').pathname !== '/ws') { sock.destroy(); return; }
  wss.handleUpgrade(req, sock, head, ws => wss.emit('connection', ws, req));
});

wss.on('connection', ws => {
  ws.alive = true;
  ws.on('pong', () => { ws.alive = true; });
  ws.on('message', raw => {
    ws.alive = true;
    let m; try { m = JSON.parse(raw); } catch (_) { return; }
    if (!m || typeof m !== 'object') return;
    switch (m.t) {
      case 'ping': out(ws, { t: 'pong' }); break;
      case 'join': {
        if (!ROOM_RE.test(m.room || '') || (m.role !== 'prompter' && m.role !== 'remote')) return;
        const key = ws.key, dev = ws.dev;
        leave(ws);
        if (key) { ws.key = key; ws.dev = dev; if (!watchers.has(key)) watchers.set(key, new Set()); watchers.get(key).add(ws); }
        ws.room = m.room; ws.role = m.role;
        const r = room(m.room);
        (m.role === 'prompter' ? r.prompters : r.remotes).add(ws);
        peers(m.room);
        if (m.role === 'remote' && r.last) out(ws, r.last);
        break;
      }
      case 'cmd': {
        if (ws.role !== 'remote' || !CMDS.has(m.c)) return;
        const r = rooms.get(ws.room); const n = r ? r.prompters.size : 0;
        if (r) for (const p of r.prompters) out(p, { t: 'cmd', c: m.c });
        out(ws, { t: 'ack', c: m.c, n });
        break;
      }
      case 'status': {
        if (ws.role !== 'prompter' || !m.d || typeof m.d !== 'object') return;
        const r = rooms.get(ws.room); if (!r) return;
        r.last = JSON.stringify({ t: 'status', d: m.d });
        for (const q of r.remotes) out(q, r.last);
        break;
      }
      case 'watch': {
        if (ws.key) { const s = watchers.get(ws.key); if (s) s.delete(ws); }
        if (!KEY_RE.test(m.key || '')) { ws.key = null; return; }
        ws.key = m.key; ws.dev = String(m.dev || '');
        if (!watchers.has(m.key)) watchers.set(m.key, new Set());
        watchers.get(m.key).add(ws);
        break;
      }
    }
  });
  ws.on('close', () => leave(ws));
  ws.on('error', () => {});
});

// drop connections that stopped answering (phone locked, network gone)
setInterval(() => {
  for (const ws of wss.clients) {
    if (!ws.alive) { ws.terminate(); continue; }
    ws.alive = false;
    try { ws.ping(); } catch (_) {}
  }
}, 30_000).unref();

store.init().then(() => {
  server.listen(PORT, () => console.log(`prompter-server on :${PORT} (${process.env.DATABASE_URL ? 'postgres' : 'memory'})`));
}).catch(e => { console.error('db init failed', e); process.exit(1); });
