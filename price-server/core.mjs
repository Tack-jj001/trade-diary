/* Price receiver: asks Webull Thailand for prices with the owner's API key and hands the app prices only.
   - The Webull key can place orders, so it stays on the server. Nothing here sends it on, writes it to a log or puts it in an answer.
   - The five upstream calls in UP are the only ones that exist. No order or account call is in this code, and no request can name a path.
   - Every route but /health needs the owner's passcode. Without it nothing is answered, so the prices never sit open on the web.
   Runs the same in Node and in a Cloudflare Worker: only fetch and crypto.subtle are used, no packages. */
export const HOST = 'api.webull.co.th';
export const UP = Object.freeze({
  config: Object.freeze(['GET', '/openapi/config']),
  create: Object.freeze(['POST', '/auth/tokens/create']),
  check: Object.freeze(['POST', '/auth/tokens/check']),
  quote: Object.freeze(['GET', '/market-data/stocks/snapshots/list']),
  bars: Object.freeze(['POST', '/market-data/stocks/bars/list']),
});
export const APP = 'https://tack-jj001.github.io';
export const MIN_PASS = 20;/* the length of a password an iPhone makes by itself */

const enc = new TextEncoder();
const hex = b => [...new Uint8Array(b)].map(x => x.toString(16).padStart(2, '0')).join('');
const b64 = b => btoa(String.fromCharCode(...new Uint8Array(b)));
const sha = s => crypto.subtle.digest('SHA-256', enc.encode(s));
/* everything but letters, digits and - . _ ~ becomes %XX, as the official SDK does */
const pct = s => encodeURIComponent(s).replace(/[!'()*]/g, c => '%' + c.charCodeAt(0).toString(16).toUpperCase());

/* The signature as in Webull's own Python SDK 3.1.4 (webull/core/auth/composer/default_signature_composer.py) */
export async function sign({ path, query = {}, body = null, key, secret, ts, nonce, host = HOST }) {
  const h = { 'x-app-key': key, 'x-timestamp': ts, 'x-signature-version': '1.0', 'x-signature-algorithm': 'HMAC-SHA256', 'x-signature-nonce': nonce };
  const p = { ...h, host };
  for (const [k, v] of Object.entries(query)) p[k] = p[k] === undefined ? String(v) : p[k] + '&' + v;
  let s = path + '&' + Object.keys(p).sort().map(k => k + '=' + p[k]).join('&');
  if (body !== null) s += '&' + hex(await sha(body)).toUpperCase();
  const k = await crypto.subtle.importKey('raw', enc.encode(secret + '&'), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  h['x-signature'] = b64(await crypto.subtle.sign('HMAC', k, enc.encode(pct(s))));
  return h;
}

/* an error the app is told about by its short name, and nothing more */
class Stop extends Error { constructor(code, status = 502) { super(code); this.code = code; this.status = status; } }
const CODE = { pass: 401, link: 409, nosym: 404, busy: 429, setup: 503, noright: 403, up: 502 };
const stop = c => new Stop(c, CODE[c]);

const num = x => { const n = typeof x === 'number' ? x : typeof x === 'string' && x.trim() ? Number(x) : NaN; return Number.isFinite(n) ? n : null; };
const pos = x => { const n = num(x); return n !== null && n > 0 ? n : null; };
/* a moment in ms, from ms, seconds or an ISO text such as 2021-12-28T09:00:09.945+0000 */
export function when(x) {
  const n = num(x); if (n !== null) return n > 1e12 ? n : n > 1e9 ? n * 1000 : null;
  const t = Date.parse(String(x ?? '').replace(/([+-]\d\d)(\d\d)$/, '$1:$2')); return Number.isFinite(t) ? t : null;
}
const nyf = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit' });
const nyDay = ms => nyf.format(new Date(ms));

/* one Webull snapshot row to the app's quote. The newest trade wins, inside or outside regular hours */
export function toQuote(r, sym) {
  const p = pos(r.price), t = when(r.last_trade_time), xp = pos(r.extend_hour_last_price), xt = when(r.extend_hour_last_trade_time);
  const ext = xp !== null && xt !== null && (p === null || t === null || xt > t);
  if (!ext && (p === null || t === null)) return null;
  /* before the open, the last regular price is the close to compare with. After the close it is still the day before's */
  const pc = ext && p !== null && t !== null && nyDay(xt) > nyDay(t) ? p : pos(r.pre_close), q = ext ? xp : p;
  const ch = pc === null ? null : +(q - pc).toFixed(6);
  return { s: sym, p: q, t: ext ? xt : t, ses: ext ? 'ext' : 'reg', pc, ch, cp: pc === null ? null : +(ch / pc * 100).toFixed(4),
    o: pos(r.open), h: pos(r.high), l: pos(r.low), c: p, v: (num(r.volume) || 0) + (num(r.extend_hour_volume) || 0), rt: t };
}
/* Webull's candles to [ms, open, high, low, close, volume], oldest first; a row that makes no sense is left out */
export function toBars(rows) {
  const m = new Map();
  for (const r of Array.isArray(rows) ? rows : []) {
    const t = when(r?.time), o = pos(r?.open), h = pos(r?.high), l = pos(r?.low), c = pos(r?.close);
    if (t === null || o === null || h === null || l === null || c === null || h < l) continue;
    m.set(t, [t, o, h, l, c, Math.max(0, num(r.volume) || 0)]);
  }
  return [...m.values()].sort((a, b) => a[0] - b[0]);
}

/* cfg: {key, secret, pass, origin}. store: {get, set} for the login token. log gets fixed words and numbers only */
export function createApp({ cfg, store, fetch: ask = (...a) => fetch(...a), now = Date.now, log = () => {} }) {
  const origin = cfg.origin || APP, ready = !!(cfg.key && cfg.secret), passOk = typeof cfg.pass === 'string' && cfg.pass.length >= MIN_PASS;
  let tok, cfgAt = -Infinity, need = true, chkAt = -Infinity, linkAt = -Infinity, sent = [];
  const cache = new Map(), run = new Map(), cat = new Map(), bad = new Map();

  async function up(name, { query, body, token } = {}) {
    if (!Object.hasOwn(UP, name)) throw stop('up');
    if (!ready) throw stop('setup');
    /* Webull allows 300 calls in 60 seconds; this stops well short of it */
    const n = now(); sent = sent.filter(t => n - t < 60000); if (sent.length >= 200) throw stop('busy'); sent.push(n);
    const [method, path] = UP[name], text = body ? JSON.stringify(body) : null;
    const head = await sign({ path, query, body: text, key: cfg.key, secret: cfg.secret, ts: new Date(n).toISOString().slice(0, 19) + 'Z', nonce: crypto.randomUUID() });
    head['x-version'] = 'v3'; head.accept = 'application/json'; if (token) head['x-access-token'] = token; if (text) head['content-type'] = 'application/json';
    const url = new URL('https://' + HOST + path); for (const [k, v] of Object.entries(query || {})) url.searchParams.set(k, v);
    let r; try { r = await ask(url.href.replace(/\+/g, '%20'), { method, headers: head, body: text ?? undefined, redirect: 'manual', signal: AbortSignal.timeout(6000) }); }
    catch { log('webull unreachable ' + name); throw stop('up'); }
    if (r.status !== 200) { log('webull ' + name + ' ' + r.status); const e = stop(r.status === 401 ? 'link' : r.status === 403 ? 'noright' : r.status === 429 ? 'busy' : r.status >= 400 && r.status < 500 ? 'nosym' : 'up'); e.http = r.status; throw e; }
    try { return await r.json(); } catch { log('webull ' + name + ' not json'); throw stop('up'); }
  }

  /* ---- the login token: made by /v1/link, allowed by the owner inside the Webull app, then kept in the store ---- */
  const load = async () => { if (tok === undefined) { const t = await store.get(); tok = t && typeof t.token === 'string' && t.token ? { token: t.token, status: String(t.status) } : null; } return tok; };
  const keep = async j => { if (!j || typeof j.token !== 'string' || !j.token) throw stop('up'); tok = { token: j.token, status: String(j.status) }; await store.set(tok); return tok; };
  const auth = async e => { throw ['nosym', 'link'].includes(e.code) ? stop('setup') : e; };/* a refusal while linking is about the key, not a stock */
  async function wants() {/* Webull can switch the token check off for an account */
    if (now() - cfgAt < 36e5) return need;
    const j = await up('config').catch(auth); need = j?.token_check_enabled !== false; cfgAt = now(); return need;
  }
  async function check() {/* at most one look every 3 seconds */
    const t = await load(); if (!t || t.status === 'NORMAL') return t; if (run.has('check')) return run.get('check'); if (now() - chkAt < 3000) return t;
    chkAt = now(); const p = up('check', { body: { token: t.token } }).catch(auth).then(j => keep({ token: j?.token || t.token, status: j?.status })).finally(() => run.delete('check')); run.set('check', p); return p;
  }
  async function token() {
    if (!await wants()) return null;
    let t = await load(); if (!t) throw stop('link');
    if (t.status === 'PENDING') t = await check();
    if (t.status !== 'NORMAL') throw stop('link'); return t.token;
  }
  const state = async () => { if (!ready) return 'setup'; if (!await wants()) return 'ready'; const t = await check(); return !t ? 'none' : t.status === 'NORMAL' ? 'ready' : t.status === 'PENDING' ? 'pending' : 'expired'; };
  async function link() {
    if (!ready) throw stop('setup'); if (!await wants()) return 'ready';
    const t = await check(); if (t?.status === 'NORMAL') return 'ready';
    if (now() - linkAt < 60000) { if (t?.status === 'PENDING') return 'pending'; throw stop('busy'); }
    linkAt = now(); const n = await keep(await up('create', { body: {} }).catch(auth)); return n.status === 'NORMAL' ? 'ready' : 'pending';
  }
  /* a price call. When Webull says the token no longer holds, that is remembered, so the app is told to link again */
  async function data(name, o) {
    const t = await token();
    try { return await up(name, { ...o, token: t }); }
    catch (e) { if (e.http === 401) { if (!t) throw stop('setup'); await keep({ token: t, status: 'INVALID' }); throw stop('link'); } throw e; }
  }
  /* stocks and ETFs are asked for in different groups; the right one is remembered */
  async function byCat(sym, f) {
    const known = cat.get(sym);
    for (const c of known ? [known] : ['US_STOCK', 'US_ETF']) {
      let r = null; try { r = await f(c); } catch (e) { if (e.code !== 'nosym') throw e; }
      if (r) { if (cat.size > 500) cat.clear(); cat.set(sym, c); return r; }
    }
    throw stop('nosym');
  }
  const quote = sym => byCat(sym, async c => {
    const j = await data('quote', { query: { symbols: sym, category: c, extend_hour_required: 'true' } }), r = (Array.isArray(j) ? j : []).find(x => x?.symbol === sym); return r ? toQuote(r, sym) : null; });
  const bars = (sym, tf) => byCat(sym, async c => {
    const j = await data('bars', { body: { symbols: [sym], category: c, timespan: 'M' + tf, count: 1000, trading_sessions: 'PRE,RTH,ATH' } });
    const b = toBars((Array.isArray(j?.result) ? j.result : []).find(x => x?.symbol === sym)?.result); return b.length ? { b } : null; });
  /* the same question again within ms gets the same answer, and two at once make one call */
  async function hold(k, ms, f) {
    const c = cache.get(k); if (c && now() - c.t < ms) return c.v; if (run.has(k)) return run.get(k);
    const p = f().then(v => { if (cache.size > 200) cache.clear(); cache.set(k, { t: now(), v }); return v; }).finally(() => run.delete(k)); run.set(k, p); return p;
  }

  /* ---- the door ---- */
  const same = async (a, b) => { const [x, y] = (await Promise.all([sha(a), sha(b)])).map(z => new Uint8Array(z)); let d = 0; for (let i = 0; i < 32; i++) d |= x[i] ^ y[i]; return d === 0; };
  async function door(req, ip) {
    const n = now(), f = (bad.get(ip) || []).filter(t => n - t < 6e5); if (f.length >= 10) throw stop('busy');
    const m = /^Bearer ([\x21-\x7e]{1,200})$/.exec(req.headers.get('authorization') || '');
    if (m && await same(m[1], cfg.pass)) { bad.delete(ip); return; }
    if (bad.size > 5000) bad.clear(); bad.set(ip, [...f, n]); log('wrong passcode'); throw stop('pass');
  }
  const SYM = /^[A-Z][A-Z0-9]{0,5}([.-][A-Z]{1,2})?$/;
  async function route(req, url, ip) {
    if (!passOk) throw stop('setup');/* no passcode, or one too short to be safe: nothing is served */
    await door(req, ip);
    const at = req.method + ' ' + url.pathname;
    if (at === 'GET /v1/status') return { webull: await state() };
    if (at === 'POST /v1/link') return { webull: await link() };
    const s = url.searchParams.get('s') || '', t = url.searchParams.get('t');
    if (at === 'GET /v1/quote') { if (!SYM.test(s)) throw stop('nosym'); return { ...await hold('q' + s, 700, () => quote(s)), now: now() }; }
    if (at === 'GET /v1/bars') { if (!SYM.test(s)) throw stop('nosym'); if (t !== '1' && t !== '5') throw new Stop('no', 400); return hold('b' + t + s, 5000, () => bars(s, t)); }
    throw new Stop('no', 404);
  }
  return async function handle(req, ip = '') {
    const url = new URL(req.url), from = req.headers.get('origin');
    const h = { 'content-type': 'application/json', 'cache-control': 'no-store', 'x-content-type-options': 'nosniff', 'referrer-policy': 'no-referrer', vary: 'Origin' };
    const out = (status, o) => new Response(o === null ? null : JSON.stringify(o), { status, headers: h });
    if (from && from !== origin) return out(403, { error: 'no' });/* only the app's own site */
    if (from) { h['access-control-allow-origin'] = origin; }
    if (req.method === 'OPTIONS') { if (from) { h['access-control-allow-methods'] = 'GET, POST'; h['access-control-allow-headers'] = 'authorization'; h['access-control-max-age'] = '86400'; } return out(204, null); }
    if (url.pathname === '/health' && req.method === 'GET') return out(200, { ok: true });
    try { return out(200, await route(req, url, ip)); }
    catch (e) { if (e instanceof Stop) return out(e.status, { error: e.code }); log('fault ' + (e?.name || 'Error')); return out(500, { error: 'up' }); }
  };
}
