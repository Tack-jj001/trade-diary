/* the two ways to run it, and the app's own price code (cut out of ../index.html) talking to a running receiver */
import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, readFile, stat } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import vm from 'node:vm';
import { createApp } from '../core.mjs';
import { fileStore, serve } from '../node.mjs';
import worker, { Receiver } from '../worker.mjs';
import { fakeWebull, KEY, PASS, SECRET, SITE, T0 } from './fake.mjs';

async function up() {
  const w = fakeWebull(), dir = await mkdtemp(join(tmpdir(), 'pr-')), file = join(dir, 'in', 'token.json'), c = { t: T0 };
  const srv = serve(createApp({ cfg: { key: KEY, secret: SECRET, pass: PASS }, store: fileStore(file), fetch: w.fetch, now: () => c.t })); await new Promise(r => srv.listen(0, '127.0.0.1', r));
  return { w, file, c, srv, at: 'http://127.0.0.1:' + srv.address().port };
}
test('Node: serves over http, keeps the token file private', async t => {
  const m = await up(); t.after(() => m.srv.close()); const H = { authorization: 'Bearer ' + PASS };
  assert.deepEqual(await (await fetch(m.at + '/health')).json(), { ok: true }); assert.equal((await fetch(m.at + '/v1/quote?s=DEMO1')).status, 401);
  assert.deepEqual(await (await fetch(m.at + '/v1/link', { method: 'POST', headers: H, body: 'x'.repeat(9999) })).json(), { webull: 'pending' });
  assert.equal((await stat(m.file)).mode & 0o777, 0o600); m.w.token.status = 'NORMAL'; m.c.t += 4000;
  assert.equal((await (await fetch(m.at + '/v1/quote?s=DEMO1', { headers: H })).json()).p, 79.26); assert.equal(JSON.parse(await readFile(m.file, 'utf8')).status, 'NORMAL');
});
test('Cloudflare Worker: passes the question to its one object', async () => {
  const kv = new Map(), w = fakeWebull({ needToken: false }), was = globalThis.fetch; globalThis.fetch = w.fetch;
  try {
    const obj = new Receiver({ storage: { get: async k => kv.get(k), put: async (k, v) => { kv.set(k, v); } } }, { WEBULL_APP_KEY: KEY, WEBULL_APP_SECRET: SECRET, PASSCODE: PASS }), env = { RECEIVER: { idFromName: n => n, get: () => obj } };
    assert.equal((await worker.fetch(new Request('https://x.example/v1/quote?s=DEMO1'), env)).status, 401);
    assert.equal((await (await worker.fetch(new Request('https://x.example/v1/quote?s=DEMO1', { headers: { authorization: 'Bearer ' + PASS, origin: SITE } }), env)).json()).p, 79.26);
  } finally { globalThis.fetch = was; }
});
test('the app\'s own code reads the receiver', async t => {
  const m = await up(); t.after(() => m.srv.close()); const html = await readFile(new URL('../../index.html', import.meta.url), 'utf8');
  const a = html.indexOf('const LIVE=(()=>{'), z = html.indexOf('\n})();', a); assert.ok(a > 0 && z > a, 'the live price code is in index.html');
  const mem = new Map(), box = { localStorage: { getItem: k => mem.get(k) ?? null, setItem: (k, v) => mem.set(k, v), removeItem: k => mem.delete(k) }, URL, AbortController, setTimeout, clearTimeout, Intl, Date, encodeURIComponent,
    fetch: (u, o) => fetch(u.replace('https://receiver.example', m.at), { method: o.method, headers: { ...o.headers, origin: SITE }, signal: o.signal }) };
  const LIVE = vm.runInNewContext(html.slice(a, z + 6) + ';LIVE', box), err = p => p.then(() => 'none', e => e.message);
  assert.equal(LIVE.on(), false); assert.equal(await err(LIVE.quote('DEMO1')), 'setup');
  for (const bad of ['http://receiver.example', 'https://u:p@receiver.example', 'receiver', 'javascript:1']) assert.equal(LIVE.cleanUrl(bad), null);
  const u = LIVE.cleanUrl(' https://receiver.example/?x=1#y'); assert.equal(u, 'https://receiver.example');
  LIVE.save({ u, p: 'wrong' }); assert.equal(await err(LIVE.quote('DEMO1')), 'pass'); LIVE.save({ u, p: PASS }); assert.equal(await err(LIVE.quote('DEMO1')), 'link');
  assert.equal((await LIVE.ask(LIVE.conf(), '/v1/link', { post: 1 })).webull, 'pending'); m.w.token.status = 'NORMAL'; m.c.t += 4000;
  const q = await LIVE.quote('DEMO1'); assert.equal(q.p, 79.26); assert.equal(q.ch, -0.55); assert.ok(Math.abs(LIVE.now() - m.c.t) < 2000, 'follows the server\'s clock');
  const b = await LIVE.bars('DEMO1', 1); assert.equal(b.length, 4); assert.equal(b[3].t, '2026-12-30T15:45'); assert.equal(b[3].c, 79.3); assert.equal(b[3].x, 0); assert.equal(await err(LIVE.quote('NOPE')), 'nosym'); assert.equal(await err(LIVE.bars('NOPE', 5)), 'nosym');
  assert.equal(LIVE.status({ q, f: 0, err: '', due: Date.now() }, Date.now()).k, 'live'); assert.equal(LIVE.status({ q: { ...q, t: q.t - 9e5 }, f: 0, err: '', due: Date.now() }, Date.now()).k, 'slow');
  m.srv.closeAllConnections(); m.srv.close(); assert.equal(await err(LIVE.quote('DEMO1')), 'net'); assert.equal(LIVE.status({ q, f: 2, err: 'net', due: Date.now() }, Date.now()).k, 'lost'); assert.deepEqual(m.w.bad, []);
});
