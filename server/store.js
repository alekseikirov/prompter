// Storage of sync spaces and scripts.
// Postgres when DATABASE_URL is set (Railway), otherwise in memory (local runs and tests).
//
// A space is a set of devices that share scripts. It has a secret key and a change counter (seq).
// Every saved change gets the next seq of its space, so a device asks "what changed after N".
// Conflicts: last write wins per script, by the device time `t` of the edit.
// Deleted scripts stay as tombstones (del = true), so a deletion reaches every device.

const MAX_TEXT = 1_000_000; // characters per script

function clean(c) {
  if (!c || typeof c.id !== 'string' || !/^[a-z0-9]{4,40}$/.test(c.id)) return null;
  const t = Number(c.t);
  if (!Number.isFinite(t) || t <= 0) return null;
  const del = !!c.del;
  const text = del ? '' : String(c.text == null ? '' : c.text).slice(0, MAX_TEXT);
  return { id: c.id, text, t: Math.round(t), del };
}

class MemoryStore {
  constructor() { this.spaces = new Map(); this.meta = new Map(); }
  async init() {}
  async getMeta(k) { return this.meta.has(k) ? this.meta.get(k) : null; }
  async setMeta(k, v) { this.meta.set(k, v); }
  async createSpace(key) { this.spaces.set(key, { seq: 0, scripts: new Map() }); }
  async hasSpace(key) { return this.spaces.has(key); }
  // returns null when the space does not exist
  async sync(key, changes, since) {
    const sp = this.spaces.get(key);
    if (!sp) return null;
    let changed = 0;
    for (const raw of changes) {
      const c = clean(raw); if (!c) continue;
      const old = sp.scripts.get(c.id);
      if (old && old.t >= c.t) continue;
      sp.seq++; changed++;
      sp.scripts.set(c.id, { ...c, seq: sp.seq });
    }
    const out = [...sp.scripts.values()].filter(s => s.seq > since).sort((a, b) => a.seq - b.seq);
    return { seq: sp.seq, changed, changes: out.map(({ id, text, t, del }) => del ? { id, t, del: 1 } : { id, text, t }) };
  }
}

class PgStore {
  constructor(url) {
    const { Pool } = require('pg');
    const local = /@(localhost|127\.0\.0\.1)[:/]/.test(url) || /\.railway\.internal[:/]/.test(url);
    this.pool = new Pool({ connectionString: url, max: 5, ssl: local ? false : { rejectUnauthorized: false } });
  }
  async init() {
    await this.pool.query(`
      create table if not exists spaces (
        key text primary key,
        seq bigint not null default 0,
        created timestamptz not null default now()
      );
      create table if not exists scripts (
        space text not null references spaces(key) on delete cascade,
        id text not null,
        text text not null default '',
        t bigint not null,
        del boolean not null default false,
        seq bigint not null,
        primary key (space, id)
      );
      create index if not exists scripts_space_seq on scripts (space, seq);
      create table if not exists meta (k text primary key, v text not null);
    `);
  }
  async getMeta(k) { const r = await this.pool.query('select v from meta where k=$1', [k]); return r.rowCount ? r.rows[0].v : null; }
  async setMeta(k, v) { await this.pool.query('insert into meta(k,v) values($1,$2) on conflict (k) do update set v=excluded.v', [k, v]); }
  async createSpace(key) { await this.pool.query('insert into spaces(key) values($1)', [key]); }
  async hasSpace(key) { return (await this.pool.query('select 1 from spaces where key=$1', [key])).rowCount > 0; }
  async sync(key, changes, since) {
    const db = await this.pool.connect();
    try {
      await db.query('begin');
      // the row lock serializes writers of one space, so seqs become visible in order
      const r = await db.query('select seq from spaces where key=$1 for update', [key]);
      if (!r.rowCount) { await db.query('rollback'); return null; }
      let seq = Number(r.rows[0].seq), changed = 0;
      for (const raw of changes) {
        const c = clean(raw); if (!c) continue;
        const u = await db.query(
          `insert into scripts(space,id,text,t,del,seq) values($1,$2,$3,$4,$5,$6)
           on conflict (space,id) do update set text=excluded.text, t=excluded.t, del=excluded.del, seq=excluded.seq
           where scripts.t < excluded.t`,
          [key, c.id, c.text, c.t, c.del, seq + 1]);
        if (u.rowCount) { seq++; changed++; }
      }
      if (changed) await db.query('update spaces set seq=$2 where key=$1', [key, seq]);
      await db.query('commit');
      const q = await this.pool.query('select id,text,t,del from scripts where space=$1 and seq>$2 order by seq', [key, since]);
      return {
        seq, changed,
        changes: q.rows.map(s => s.del ? { id: s.id, t: Number(s.t), del: 1 } : { id: s.id, text: s.text, t: Number(s.t) }),
      };
    } catch (e) {
      try { await db.query('rollback'); } catch (_) {}
      throw e;
    } finally { db.release(); }
  }
}

module.exports = (url) => url ? new PgStore(url) : new MemoryStore();
