import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createApp, sign, toBars, toQuote, UP, when } from '../core.mjs';
import { fakeWebull, KEY, memStore, PASS, SECRET, SITE, T0 } from './fake.mjs';

function make(o = {}) {
  const w = fakeWebull(o.web), logs = [], c = { t: T0 }, store = memStore(o.token);
  const app = createApp({ cfg: { key: KEY, secret: SECRET, pass: PASS, ...o.cfg }, store, fetch: w.fetch, now: () => c.t, log: m => logs.push(m) });
  const seen = [], go = async (path, { pass = PASS, method = 'GET', origin = SITE, ip = '1.1.1.1', auth } = {}) => {
    const h = new Headers(); if (pass) h.set('authorization', auth ?? 'Bearer ' + pass); if (origin) h.set('origin', origin);
    const r = await app(new Request('https://x.example' + path, { method, headers: h }), ip), text = await r.text(); seen.push(text, JSON.stringify([...r.headers]));
    return { s: r.status, j: text ? JSON.parse(text) : null, h: r.headers };
  };
  /* what must hold after every test: only the five known calls, and nothing secret in an answer or a log */
  const clean = () => { assert.deepEqual(w.bad, []); const all = seen.join('\n') + logs.join('\n'); for (const x of [KEY, SECRET, PASS, 'made-up-token', 'secret detail', 'x-signature']) assert.ok(!all.includes(x), x); };
  return { w, go, logs, c, store, clean };
}
const linked = async (o = {}) => { const m = make(o); await m.go('/v1/link', { method: 'POST' }); m.w.token.status = 'NORMAL'; m.c.t += 4000; return m; };

test('signature matches the one Webull\'s own SDK makes', async () => {
  const v = JSON.parse(await readFile(new URL('./vectors.json', import.meta.url), 'utf8')); assert.equal(v.length, 5);
  for (const x of v) assert.equal((await sign({ ...x, key: 'made-up-app-key', secret: 'made-up-app-secret', ts: '2026-12-30T07:00:00Z', nonce: '11111111-2222-3333-4444-555555555555' }))['x-signature'], x.sig, x.path);
});
test('only five upstream calls exist, and none is for orders, accounts or positions', async () => {
  assert.deepEqual(Object.values(UP).map(x => x[1]).sort(), ['/auth/tokens/check', '/auth/tokens/create', '/market-data/stocks/bars/list', '/market-data/stocks/snapshots/list', '/openapi/config']);
  assert.ok(Object.isFrozen(UP) && Object.values(UP).every(Object.isFrozen));
  for (const f of ['core.mjs', 'node.mjs', 'worker.mjs']) { const code = (await readFile(new URL('../' + f, import.meta.url), 'utf8')).replace(/\/\*[\s\S]*?\*\//g, ''); assert.doesNotMatch(code, /order|position|balance|\/trade|account|instrument/i, f); }
});
test('nothing is answered without the passcode', async () => {
  const m = await linked(), n = m.w.calls.length; let i = 0;
  for (const p of ['/v1/quote?s=DEMO1', '/v1/bars?s=DEMO1&t=1', '/v1/status', '/v1/other', '/'])
    for (const o of [{ pass: '' }, { pass: 'wrong' }, { pass: PASS + 'x' }, { pass: PASS.slice(0, -1) }, { auth: 'Basic ' + PASS }]) { const r = await m.go(p, { ...o, ip: 'ip' + i++ }); assert.equal(r.s, 401); assert.deepEqual(r.j, { error: 'pass' }); }
  assert.equal((await m.go('/v1/quote?s=DEMO1&pass=' + PASS, { pass: '', ip: 'q' })).s, 401);
  assert.equal(m.w.calls.length, n); m.clean();
});
test('ten wrong passcodes close the door for that address, and only that one', async () => {
  const m = await linked(); for (let i = 0; i < 10; i++) assert.equal((await m.go('/v1/status', { pass: 'x', ip: 'bad' })).s, 401);
  assert.equal((await m.go('/v1/status', { ip: 'bad' })).s, 429); assert.equal((await m.go('/v1/status', { ip: 'mine' })).s, 200);
  m.c.t += 6e5 + 1; assert.equal((await m.go('/v1/status', { ip: 'bad' })).s, 200); m.clean();
});
test('with no passcode, or a short one, it serves nothing', async () => {
  for (const pass of [undefined, '', 'short-one']) { const m = make({ cfg: { pass } }), r = await m.go('/v1/quote?s=DEMO1', { pass: pass || 'undefined' }); assert.equal(r.s, 503); assert.deepEqual(r.j, { error: 'setup' }); assert.equal(m.w.calls.length, 0); }
});
test('with no Webull key it says so and calls nothing', async () => {
  const m = make({ cfg: { key: '' } }); assert.deepEqual((await m.go('/v1/status')).j, { webull: 'setup' }); assert.deepEqual((await m.go('/v1/quote?s=DEMO1')).j, { error: 'setup' }); assert.deepEqual((await m.go('/v1/link', { method: 'POST' })).j, { error: 'setup' }); assert.equal(m.w.calls.length, 0);
});
test('other sites are refused, the app\'s site is allowed', async () => {
  const m = await linked(); for (const origin of ['https://evil.example', 'null', 'https://tack-jj001.github.io.evil.example', 'http://tack-jj001.github.io']) { const r = await m.go('/v1/quote?s=DEMO1', { origin }); assert.equal(r.s, 403); assert.equal(r.h.get('access-control-allow-origin'), null); }
  const pre = await m.go('/v1/quote?s=DEMO1', { method: 'OPTIONS', pass: '' }); assert.equal(pre.s, 204); assert.equal(pre.h.get('access-control-allow-origin'), SITE); assert.equal(pre.h.get('access-control-allow-headers'), 'authorization');
  assert.equal((await m.go('/v1/quote?s=DEMO1')).h.get('access-control-allow-origin'), SITE); m.clean();
});
test('health says nothing about the set-up', async () => { const m = make(); const r = await m.go('/health', { pass: '' }); assert.deepEqual(r.j, { ok: true }); assert.equal(m.w.calls.length, 0); });
test('no way to name a path, a host or another call', async () => {
  const m = await linked(), n = m.w.calls.length;
  for (const p of ['/v1/orders', '/trade/orders/place', '/v1/quote/../../trade', '/openapi/config', '/v1/link', '/v1/up?name=create']) assert.equal((await m.go(p)).s, 404, p);
  for (const s of ['', 'demo1', 'DEMO1,DEMO2', '../x', 'A&category=X', 'AAAAAAAA', '%00', 'https://x']) assert.equal((await m.go('/v1/quote?s=' + encodeURIComponent(s))).j.error, 'nosym', s);
  for (const t of ['', '2', '60', 'D']) assert.equal((await m.go('/v1/bars?s=DEMO1&t=' + t)).s, 400);
  for (const method of ['POST', 'PUT', 'DELETE']) assert.equal((await m.go('/v1/quote?s=DEMO1', { method })).s, 404); assert.equal(m.w.calls.length, n); m.clean();
});
test('linking: asks once, waits for the owner, then works and keeps the token', async () => {
  const m = make(); assert.deepEqual((await m.go('/v1/status')).j, { webull: 'none' }); assert.deepEqual((await m.go('/v1/quote?s=DEMO1')).j, { error: 'link' });
  assert.ok(!m.w.calls.some(c => /create/.test(c.at)), 'a price call never starts a link by itself');
  assert.deepEqual((await m.go('/v1/link', { method: 'POST' })).j, { webull: 'pending' }); assert.deepEqual((await m.go('/v1/link', { method: 'POST' })).j, { webull: 'pending' });
  assert.equal(m.w.calls.filter(c => /create/.test(c.at)).length, 1); assert.equal((await m.go('/v1/quote?s=DEMO1')).j.error, 'link');
  m.w.token.status = 'NORMAL'; m.c.t += 4000; assert.deepEqual((await m.go('/v1/status')).j, { webull: 'ready' }); assert.equal((await m.go('/v1/quote?s=DEMO1')).s, 200); assert.equal(m.store.t.status, 'NORMAL');
  assert.deepEqual((await m.go('/v1/link', { method: 'POST' })).j, { webull: 'ready' }); assert.equal(m.w.n, 1); m.clean();
});
test('two questions right after the owner allows it both get an answer', async () => { const m = await linked(), r = await Promise.all([m.go('/v1/quote?s=DEMO1'), m.go('/v1/bars?s=DEMO1&t=1')]); assert.deepEqual(r.map(x => x.s), [200, 200]); m.clean(); });
test('a request the owner let run out can be made again', async () => {
  const m = make(); await m.go('/v1/link', { method: 'POST' }); m.w.token.status = 'EXPIRED'; m.c.t += 4000; assert.deepEqual((await m.go('/v1/status')).j, { webull: 'expired' });
  assert.equal((await m.go('/v1/link', { method: 'POST' })).j.error, 'busy'); m.c.t += 60000; assert.deepEqual((await m.go('/v1/link', { method: 'POST' })).j, { webull: 'pending' }); assert.equal(m.w.n, 2); m.clean();
});
test('a token that stops working is told to the app, not hidden', async () => {
  const m = await linked(); assert.equal((await m.go('/v1/quote?s=DEMO1')).s, 200); m.w.token = { token: 'other', status: 'NORMAL' }; m.c.t += 1000;
  assert.deepEqual((await m.go('/v1/quote?s=DEMO1')).j, { error: 'link' }); const n = m.w.calls.length; m.c.t += 1000; assert.equal((await m.go('/v1/quote?s=DEMO1')).j.error, 'link'); assert.ok(m.w.calls.length - n <= 1); m.clean();
});
test('an account without the token check works with no link', async () => { const m = make({ web: { needToken: false } }); assert.deepEqual((await m.go('/v1/status')).j, { webull: 'ready' }); assert.equal((await m.go('/v1/quote?s=DEMO1')).s, 200); m.clean(); });
test('quote in regular hours', async () => {
  const m = await linked(), { j } = await m.go('/v1/quote?s=DEMO1');
  assert.deepEqual(j, { s: 'DEMO1', p: 79.26, t: T0 - 1200, ses: 'reg', pc: 79.81, ch: -0.55, cp: -0.6891, o: 79.4, h: 80.1, l: 78.98, c: 79.26, v: 1220845, rt: T0 - 1200, now: m.c.t }); m.clean();
});
test('quote outside regular hours compares with the right close', () => {
  const pre = toQuote({ price: '79.81', pre_close: '78.17', last_trade_time: Date.parse('2026-12-29T21:00:00Z'), extend_hour_last_price: '80.00', extend_hour_last_trade_time: Date.parse('2026-12-30T12:00:00Z') }, 'A');
  assert.equal(pre.ses, 'ext'); assert.equal(pre.p, 80); assert.equal(pre.pc, 79.81); assert.equal(pre.ch, 0.19);
  const post = toQuote({ price: '80.96', pre_close: '79.81', last_trade_time: Date.parse('2026-12-30T21:00:00Z'), extend_hour_last_price: '80.72', extend_hour_last_trade_time: Date.parse('2026-12-31T00:59:00Z') }, 'A');
  assert.equal(post.pc, 79.81); assert.equal(post.ch, 0.91); assert.equal(post.c, 80.96);
  assert.equal(toQuote({ price: '0', last_trade_time: '' }, 'A'), null); assert.equal(toQuote({}, 'A'), null);
});
test('candles: oldest first, numbers, broken rows left out', async () => {
  const m = await linked(), { j } = await m.go('/v1/bars?s=DEMO1&t=5'); assert.equal(j.b.length, 4); assert.ok(j.b.every((x, i) => !i || x[0] > j.b[i - 1][0])); assert.deepEqual(j.b[3], [Date.parse('2026-12-30T15:45:00Z'), 79.2, 79.4, 79.1, 79.3, 900]);
  const sent = JSON.parse(m.w.calls.at(-1).body); assert.equal(sent.timespan, 'M5'); assert.equal(sent.trading_sessions, 'PRE,RTH,ATH');
  assert.deepEqual(toBars([{ time: 'x', open: 1, high: 1, low: 1, close: 1 }, { time: T0, open: '1', high: '0.5', low: '1', close: '1' }, null, { time: T0, open: '', high: 1, low: 1, close: 1 }]), []); assert.deepEqual(toBars('x'), []); m.clean();
});
test('time formats', () => { const t = Date.parse('2021-12-28T09:00:09.945Z'); assert.equal(when('2021-12-28T09:00:09.945+0000'), t); assert.equal(when(String(t)), t); assert.equal(when(1640682000), 1640682000000); assert.equal(when('no'), null); assert.equal(when(undefined), null); });
test('an ETF is found in its own group, and that is remembered', async () => {
  const m = await linked(); assert.equal((await m.go('/v1/quote?s=DEMOE')).j.p, 79.26); m.c.t += 1000; const n = m.w.calls.length; await m.go('/v1/quote?s=DEMOE'); assert.equal(m.w.calls.length, n + 1);
  assert.equal((await m.go('/v1/quote?s=NOPE')).j.error, 'nosym'); m.clean();
});
test('many questions make few calls, and it stops short of Webull\'s limit', async () => {
  const m = await linked(); await m.go('/v1/status'); const n = m.w.calls.length; await Promise.all(Array.from({ length: 20 }, () => m.go('/v1/quote?s=DEMO1'))); assert.equal(m.w.calls.length, n + 1);
  let busy = 0; for (let i = 0; i < 260; i++) { m.c.t += 701 / 4; m.c.t = Math.ceil(m.c.t); const a = 'AAAA' + String.fromCharCode(65 + i % 26); if ((await m.go('/v1/quote?s=' + a)).j.error === 'busy') busy++; }
  assert.ok(busy > 0); assert.ok(m.w.calls.length - n <= 202, String(m.w.calls.length - n)); m.clean();
});
test('Webull\'s troubles become short names, never its own words', async () => {
  for (const [st, code] of [[403, 'noright'], [429, 'busy'], [500, 'up'], [302, 'up'], [400, 'nosym']]) { const m = await linked(); m.w.reply['/market-data/stocks/snapshots/list'] = () => new Response('secret detail', { status: st }); assert.deepEqual((await m.go('/v1/quote?s=DEMO1')).j, { error: code }); m.clean(); }
  const m = await linked(); m.w.reply['/market-data/stocks/snapshots/list'] = () => { throw new Error('secret detail ' + KEY); }; assert.deepEqual((await m.go('/v1/quote?s=DEMO1')).j, { error: 'up' });
  m.w.reply['/market-data/stocks/snapshots/list'] = () => new Response('<html>', { status: 200 }); assert.deepEqual((await m.go('/v1/quote?s=DEMO1')).j, { error: 'up' }); m.clean();
});
test('a wrong Webull key is told as a set-up fault', async () => { const m = make(); m.w.reply['/openapi/config'] = () => new Response('{}', { status: 401 }); assert.deepEqual((await m.go('/v1/link', { method: 'POST' })).j, { error: 'setup' }); m.clean(); });
