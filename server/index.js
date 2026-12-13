// Prompter server: the owner's scripts, synced between devices, and the phone remote over WebSocket.
// One owner. Devices log in once with OWNER_PASSWORD and get the key of the owner's space;
// the key is then the only credential (kept in the device's localStorage).
//
// HTTP (JSON, CORS open: access is by password / secret key, not by origin)
//   GET  /                          health check
//   POST /api/login {password, key} -> {key}     key: this device's current space, adopted as the owner's on first login
//   POST /api/sync  {key, since, changes, dev}   -> {seq, changes}
//
// WebSocket /ws, JSON messages
//   -> {t:'join', room:'sfl-…', role:'prompter'|'remote'}
//   -> {t:'cmd', c}                   remote -> prompters of the room; answer {t:'ack', c, n}
//   -> {t:'status', d}                prompter -> remotes of the room (last one is kept for new remotes)
//   -> {t:'watch', key, dev, name}    a prompter of the space: gets {t:'changed'} after other devices sync,
//                                     and is listed to remotes under `name`
//   -> {t:'list', key}                a remote: gets {t:'list', items:[{room, name, dev}]} now and on every change
//   -> {t:'ping'}                     answer {t:'pong'}
//   <- {t:'peers', prompters, remotes}  to everyone in the room on every change

const http = require('http');
const crypto = require('crypto');
const { WebSocketServer } = require('ws');
const makeStore = require('./store');

const PORT = Number(process.env.PORT) || 8080;
const PASSWORD = process.env.OWNER_PASSWORD || '';
const store = makeStore(process.env.DATABASE_URL || '');

const KEY_RE = /^[A-Za-z0-9_-]{22,64}$/;
const ROOM_RE = /^sfl-[a-z0-9]{8,64}$/;
const CMDS = new Set(['toggle', 'play', 'pause', 'faster', 'slower', 'bigger', 'smaller', 'back', 'fwd', 'top', 'status']);

/* ---------- small helpers ---------- */
const newKey = () => crypto.randomBytes(18).toString('base64url'); // 24 chars, 144 bits
const ipOf = req => String(req.headers['x-forwarded-for'] || req.socket.remoteAddress || '').split(',')[0].trim();
const sha = s => crypto.createHash('sha256').update(String(s)).digest();
const samePassword = s => PASSWORD !== '' && crypto.timingSafeEqual(sha(s), sha(PASSWORD));

// fixed-window counters: name -> ip -> {n, until}
const hits = new Map();
function count(name, ip, windowMs) {
  const k = name + ' ' + ip, now = Date.now();
  let h = hits.get(k);
  if (!h || h.until < now) { h = { n: 0, until: now + windowMs }; hits.set(k, h); }
  return h;
}
const limited = (name, ip, max, windowMs) => ++count(name, ip, windowMs).n > max;
setInterval(() => { const now = Date.now(); for (const [k, h] of hits) if (h.until < now) hits.delete(k); }, 60_000).unref();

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
async function ownerKey(deviceKey) {
  let key = await store.getMeta('owner');
  if (key) return key;
  // first login: the space this device already syncs with becomes the owner's, so nothing is lost
  if (KEY_RE.test(deviceKey || '') && await store.hasSpace(deviceKey)) key = deviceKey;
  else { key = newKey(); await store.createSpace(key); }
  await store.setMeta('owner', key);
  return key;
}

async function api(req, res) {
  const url = new URL(req.url, 'http://x');
  const p = url.pathname, ip = ipOf(req);
  if (req.method === 'OPTIONS') return send(res, 204, {});
  if (req.method === 'GET' && (p === '/' || p === '/health')) {
    return send(res, 200, { ok: true, name: 'prompter-server', store: process.env.DATABASE_URL ? 'postgres' : 'memory', password: !!PASSWORD });
  }

  if (req.method === 'POST' && p === '/api/login') {
    if (!PASSWORD) return send(res, 503, { error: 'nopassword' });
    const fails = count('loginfail', ip, 15 * 60_000);
    if (fails.n >= 10) return send(res, 429, { error: 'rate' }); // 10 wrong tries per 15 min per address
    const b = await body(req, 4096);
    if (!samePassword(b.password || '')) { fails.n++; return send(res, 401, { error: 'password' }); }
    return send(res, 200, { key: await ownerKey(b.key) });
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

/* ---------- WebSocket: remote rooms, sync notifications, list of prompters ---------- */
const rooms = new Map();    // room -> {prompters:Set, remotes:Set, last:string|null}
const watchers = new Map(); // space key -> Set(ws)  prompters of the space
const pickers = new Map();  // space key -> Set(ws)  remotes looking at the list

const out = (ws, obj) => { if (ws.readyState === 1) ws.send(typeof obj === 'string' ? obj : JSON.stringify(obj)); };
const add = (map, k, ws) => { if (!map.has(k)) map.set(k, new Set()); map.get(k).add(ws); };
const del = (map, k, ws) => { const s = map.get(k); if (s) { s.delete(ws); if (!s.size) map.delete(k); } };

function room(name) {
  let r = rooms.get(name);
  if (!r) { r = { prompters: new Set(), remotes: new Set(), last: null }; rooms.set(name, r); }
  return r;
}

function peers(name) {
  const r = rooms.get(name); if (!r) return;
  const msg = JSON.stringify({ t: 'peers', prompters: r.prompters.size, remotes: r.remotes.size });
  for (const ws of [...r.prompters, ...r.remotes]) out(ws, msg);
}

function items(key) {
  const seen = new Set(), list = [];
  for (const ws of watchers.get(key) || []) {
    if (ws.role !== 'prompter' || !ws.room || seen.has(ws.room)) continue;
    seen.add(ws.room);
    list.push({ room: ws.room, name: ws.name || 'Prompter', dev: ws.dev || '' });
  }
  return list.sort((a, b) => a.name.localeCompare(b.name, 'ru'));
}
function listTo(key, only) {
  if (!key) return;
  const msg = JSON.stringify({ t: 'list', items: items(key) });
  for (const ws of only ? [only] : pickers.get(key) || []) out(ws, msg);
}

function leaveRoom(ws) {
  if (!ws.room) return;
  const name = ws.room, r = rooms.get(name);
  ws.room = null;
  if (!r) return;
  r.prompters.delete(ws); r.remotes.delete(ws);
  peers(name);
  // keep the last status for a while so a remote opened later still sees it
  if (!r.prompters.size && !r.remotes.size) {
    setTimeout(() => { const q = rooms.get(name); if (q && !q.prompters.size && !q.remotes.size) rooms.delete(name); }, 10 * 60_000).unref();
  }
}

function notify(key, dev) {
  for (const ws of watchers.get(key) || []) if (ws.dev !== dev) out(ws, { t: 'changed' });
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
        leaveRoom(ws);
        ws.room = m.room; ws.role = m.role;
        const r = room(m.room);
        (m.role === 'prompter' ? r.prompters : r.remotes).add(ws);
        peers(m.room);
        if (m.role === 'remote' && r.last) out(ws, r.last);
        listTo(ws.key);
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
        const old = ws.key;
        if (old) del(watchers, old, ws);
        ws.key = KEY_RE.test(m.key || '') ? m.key : null;
        ws.dev = String(m.dev || '').slice(0, 40);
        ws.name = String(m.name || '').trim().slice(0, 40);
        if (ws.key) add(watchers, ws.key, ws);
        if (old && old !== ws.key) listTo(old);
        listTo(ws.key);
        break;
      }
      case 'list': {
        if (ws.pick) del(pickers, ws.pick, ws);
        ws.pick = KEY_RE.test(m.key || '') ? m.key : null;
        if (ws.pick) { add(pickers, ws.pick, ws); listTo(ws.pick, ws); }
        break;
      }
    }
  });
  ws.on('close', () => {
    leaveRoom(ws);
    if (ws.key) { del(watchers, ws.key, ws); listTo(ws.key); }
    if (ws.pick) del(pickers, ws.pick, ws);
  });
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
  server.listen(PORT, () => console.log(`prompter-server on :${PORT} (${process.env.DATABASE_URL ? 'postgres' : 'memory'}, password ${PASSWORD ? 'set' : 'NOT set'})`));
}).catch(e => { console.error('db init failed', e); process.exit(1); });
