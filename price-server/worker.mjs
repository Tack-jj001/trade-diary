/* The receiver on Cloudflare Workers. One Durable Object holds the login token, the short cache and the call counter.
   WEBULL_APP_KEY, WEBULL_APP_SECRET and PASSCODE are set as Secrets in the Cloudflare dashboard, never in wrangler.toml. */
import { createApp } from './core.mjs';
export class Receiver {
  constructor(ctx, env) {
    this.app = createApp({ cfg: { key: env.WEBULL_APP_KEY, secret: env.WEBULL_APP_SECRET, pass: env.PASSCODE },
      store: { get: () => ctx.storage.get('token'), set: t => ctx.storage.put('token', t) }, log: m => console.log(m) });
  }
  fetch(req) { return this.app(req, req.headers.get('cf-connecting-ip') || ''); }
}
export default { fetch(req, env) { return env.RECEIVER.get(env.RECEIVER.idFromName('one'), { locationHint: 'apac' }).fetch(req); } };
