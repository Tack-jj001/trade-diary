/* The receiver on any computer with Node 20 or newer: node node.mjs
   Settings come from the environment only: WEBULL_APP_KEY, WEBULL_APP_SECRET, PASSCODE.
   Optional: PORT, HOST, TOKEN_FILE, TRUST_PROXY=1 when a host's own proxy stands in front. Put HTTPS in front of it: the app takes no plain http address. */
import { createServer } from 'node:http';
import { chmod, mkdir, readFile, rename, writeFile } from 'node:fs/promises';
import { dirname } from 'node:path';
import { pathToFileURL } from 'node:url';
import { createApp } from './core.mjs';

export function fileStore(file) {
  return {
    async get() { try { return JSON.parse(await readFile(file, 'utf8')); } catch { return null; } },
    async set(t) { await mkdir(dirname(file), { recursive: true, mode: 0o700 }); const tmp = file + '.new'; await writeFile(tmp, JSON.stringify(t), { mode: 0o600 }); await chmod(tmp, 0o600); await rename(tmp, file); },
  };
}
export function serve(app, { proxy = false } = {}) {
  return createServer({ maxHeaderSize: 8192, requestTimeout: 15000 }, async (q, s) => {
    try {
      const fwd = String(q.headers['x-forwarded-for'] || '').split(',').pop().trim(), ip = proxy && fwd ? fwd : q.socket.remoteAddress || '';
      const headers = new Headers(); for (const k of ['authorization', 'origin']) if (typeof q.headers[k] === 'string') headers.set(k, q.headers[k]);
      q.resume();/* no route reads a body */
      const r = await app(new Request(new URL(q.url.startsWith('/') ? 'http://x' + q.url : 'http://x/'), { method: q.method, headers }), ip);
      s.writeHead(r.status, Object.fromEntries(r.headers)); s.end(q.method === 'HEAD' ? undefined : await r.text());
    } catch { if (!s.headersSent) s.writeHead(400); s.end(); }
  });
}
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const e = process.env, app = createApp({ cfg: { key: e.WEBULL_APP_KEY, secret: e.WEBULL_APP_SECRET, pass: e.PASSCODE }, store: fileStore(e.TOKEN_FILE || './private/token.json'), log: m => console.log(new Date().toISOString(), m) });
  serve(app, { proxy: e.TRUST_PROXY === '1' }).listen(+(e.PORT || 8787), e.HOST || '127.0.0.1', () => console.log('price receiver is up'));
}
