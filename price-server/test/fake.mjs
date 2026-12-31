/* a made-up Webull: made-up stock, key, prices. It checks every call the receiver makes */
import { sign, UP, HOST } from '../core.mjs';
export const KEY = 'made-up-app-key-7f3a', SECRET = 'made-up-app-secret-91bc', PASS = 'made-up-passcode-for-the-tests-0001', SITE = 'https://tack-jj001.github.io';
export const T0 = Date.parse('2026-12-30T15:45:20Z');
export function fakeWebull(o = {}) {
  const w = { calls: [], bad: [], token: null, n: 0, reply: {}, needToken: true, ...o };
  w.row = { symbol: 'DEMO1', price: '79.26', pre_close: '79.81', open: '79.40', close: '79.26', high: '80.10', low: '78.98', volume: '1200345', last_trade_time: String(T0 - 1200), extend_hour_last_price: '79.31', extend_hour_last_trade_time: String(T0 - 45e5), extend_hour_volume: '20500' };
  w.fetch = async (url, init) => {
    const u = new URL(url), at = init.method + ' ' + u.pathname, h = init.headers, q = Object.fromEntries(u.searchParams), body = init.body ?? null;
    w.calls.push({ at, q, body, h });
    if (u.host !== HOST || u.protocol !== 'https:' || !Object.values(UP).some(([m, p]) => m + ' ' + p === at)) w.bad.push(at);
    const again = await sign({ path: u.pathname, query: q, body, key: KEY, secret: SECRET, ts: h['x-timestamp'], nonce: h['x-signature-nonce'] });
    if (again['x-signature'] !== h['x-signature']) w.bad.push('signature ' + at);
    const json = (s, b) => new Response(JSON.stringify(b), { status: s });
    const own = w.reply[u.pathname]; if (own) { const r = await own({ q, body, h }); if (r) return r; }
    if (u.pathname === '/openapi/config') return json(200, { token_check_enabled: w.needToken });
    if (u.pathname === '/auth/tokens/create') { w.token = { token: 'made-up-token-' + ++w.n, expires: T0 + 9e8, status: 'PENDING' }; return json(200, w.token); }
    if (u.pathname === '/auth/tokens/check') return json(200, w.token);
    if (w.needToken && (h['x-access-token'] !== w.token?.token || w.token.status !== 'NORMAL')) return json(401, { error_code: 'TOKEN', message: 'secret detail ' + KEY });
    if (u.pathname.endsWith('/snapshots/list')) return json(200, q.category === 'US_STOCK' && q.symbols === 'DEMO1' ? [w.row] : q.category === 'US_ETF' && q.symbols === 'DEMOE' ? [{ ...w.row, symbol: 'DEMOE' }] : []);
    const b = JSON.parse(body), g = b.timespan === 'M5' ? 3e5 : 6e4, base = Math.floor(T0 / g) * g;
    return json(200, { result: b.symbols[0] === 'DEMO1' && b.category === 'US_STOCK' ? [{ symbol: 'DEMO1', instrument_id: '1', result: [0, 1, 2, 3].map(i => ({ time: new Date(base - i * g).toISOString().replace('Z', '+0000'), open: '79.2', high: '79.4', low: '79.1', close: String(79.3 - i / 10), volume: '900' })) }] : [] });
  };
  return w;
}
export const memStore = (t = null) => ({ t, get: async function () { return this.t; }, set: async function (x) { this.t = { ...x }; } });
