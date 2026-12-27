import { randomUUID } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { database, exchange, Failure, memory, scope } from './core.js';

const bind = readFileSync(new URL('../benchmarks/shops/controls.js', import.meta.url), 'utf8');

// Same AX -> DOM binding and one-shot closure as the Python reference host.
// The script and all protocol methods are fixed here, never supplied by a caller.
async function capture(cdp, job) {
  const objectGroup = randomUUID();
  const send = (method, args) => cdp.send(method, {...args, objectGroup});
  const close = () => cdp.send('Runtime.releaseObjectGroup', {objectGroup}).catch(() => {});
  try {
    const {nodes} = await cdp.send('Accessibility.getFullAXTree');
    const controls = nodes.filter(n => !n.ignored && n.backendDOMNodeId &&
      ['searchbox', 'button', 'link'].includes(n.role?.value) &&
      !n.properties?.some(p => p.name === 'disabled' && p.value.value));
    if (controls.length > 128 || new Set(controls.map(n => n.backendDOMNodeId)).size !== controls.length)
      throw new Failure('Ambiguous control');
    const doc = await send('Runtime.evaluate', {expression: 'document'});
    const objects = await Promise.all(controls.map(({backendDOMNodeId}) =>
      send('DOM.resolveNode', {backendNodeId: backendDOMNodeId})));
    const ax = controls.map((n, i) => ({ref: objectGroup + '-' + i, role: n.role.value,
      name: (n.name?.value || '').trim().replace(/\s+/g, ' ')}));
    const snapshot = await send('Runtime.callFunctionOn', {
      objectId: doc.result.objectId, functionDeclaration: bind,
      arguments: [{value: job}, {value: ax}, ...objects.map(o => ({objectId: o.object.objectId}))],
    });
    if (snapshot.exceptionDetails || !snapshot.result.objectId) throw new Failure('Binding failed');
    async function call(fn, ...args) {
      const response = await send('Runtime.callFunctionOn', {
        objectId: snapshot.result.objectId, functionDeclaration: fn,
        arguments: args.map(value => ({value})), returnByValue: true,
      });
      if (response.exceptionDetails) throw new Failure('Unconfirmed action');
      return response.result.value;
    }
    const fields = await call('function(){return {controls:this.controls,view:this.view}}');
    return {...fields, close, consume: (...args) =>
      call('function(...args){return this.consume(...args)}', ...args)};
  } catch (error) {
    await close();
    throw error;
  }
}

async function transition(page, step, job) {
  if (step === 'fill_model') return;
  await page.waitForFunction(({step, job}) => {
    if (location.origin !== job.origin || document.readyState !== 'complete') return false;
    const visible = selector => document.querySelector(selector)?.getClientRects().length;
    if (step === 'search' || step === 'next_page') {
      const params = new URLSearchParams(location.search);
      return location.pathname === '/' && !location.hash && params.getAll('q').length === 1 &&
        params.get('q') === job.model && params.getAll('page').length <= 1 &&
        (params.get('page') ?? '1') === String(job.page) &&
        visible('section[aria-label="商品列表"] a');
    }
    if (step === 'open_model') return visible('.panel output');
    if (step === 'select_spec') return visible('.panel output[aria-busy=false]');
    return visible('.panel [role=group]') || visible('.panel .capacity') || visible('.panel #shipping');
  }, {step, job}, {timeout: 6000});
}

// Only a fresh, matching network response AND independently observed DOM can
// confirm the quote. A cached price, a click or a planned step alone cannot.
async function verify(page, job, result, replies) {
  if (!result.offer || replies.length !== 1 || result.url !== page.url() ||
      result.model !== job.model || result.spec !== job.spec) return false;
  const response = replies[0];
  const url = new URL(response.url());
  const product = await page.locator('.panel').getAttribute('data-product');
  if (!product || !response.ok() || url.origin !== job.origin ||
      url.pathname !== '/api/quote/' + encodeURIComponent(product) ||
      url.searchParams.get('spec') !== job.spec || url.searchParams.size !== 1) return false;
  const wire = await response.json();
  const out = page.locator('.panel output[aria-busy=false]:visible');
  const selected = page.locator('.panel [role=group] button[aria-pressed=true]:visible');
  if ((await selected.innerText()).trim() !== job.spec ||
      (await page.locator('article h1:visible,dialog[open] h2:visible').innerText()).trim() !== job.model)
    return false;
  for (const field of ['sku', 'version', 'spec', 'price']) {
    const value = (await out.locator(field === 'price' ? '.amount' : '.' + field).innerText()).trim();
    if (wire[field] !== result.offer[field] || String(wire[field]) !== value) return false;
  }
  return page.url() === result.url;
}

export async function quote(page, {origin, model, spec}) {
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Accessibility.enable');
  const job = {origin, model, spec, page: 1};
  const key = scope(origin, 'public-quote');
  const replies = [];
  let bound, negotiated = false, selecting = false, verified = false, operations = 0;
  page.on('response', res => {
    if (selecting && new URL(res.url()).pathname.startsWith('/api/quote/')) replies.push(res);
  });
  async function respond(msg) {
    if (++operations > 40 || new URL(page.url()).origin !== origin) throw new Failure('Invalid session');
    if (msg.op === 'bind' && msg.version === 2 && !negotiated) return negotiated = true;
    if (!negotiated) throw new Failure('Binding protocol 2 required');
    switch (msg.op) {
      case 'view':
      case 'controls':
        if (!bound || msg.op === 'view') {
          await bound?.close();
          bound = await capture(cdp, job);
        }
        if (!bound[msg.op]) throw new Failure('Missing product details');
        return bound[msg.op];
      case 'act': {
        const {ref, step, text} = msg;
        let state = 'unknown';
        try {
          if (step === 'select_spec') selecting = true;
          const receipt = await bound.consume(ref, step, text);
          if (receipt === false) state = 'rejected';
          if (receipt === 'sent_unverified') state = 'sent_unverified';
          if (receipt === true) {
            state = 'sent_unverified';
            if (step === 'next_page') job.page++;
            await transition(page, step, job);
            state = 'sent';
          }
        } catch {
          // Never retry an action when dispatch or its outcome is uncertain.
        } finally {
          await bound?.close();
          bound = null;
        }
        return {ref, step, state};
      }
      case 'verify':
        verified = await verify(page, job, msg.result, replies).catch(() => false);
        return verified;
      case 'choose':
        throw new Failure('Additional trusted selection required');
      default:
        throw new Failure('Unsupported runtime operation');
    }
  }
  try {
    const {result, route} = await exchange(['--db', database(), 'exact'],
      {binding_protocol: 2, action_driver: 'cdp', scope: key, model, spec}, respond);
    if (!verified) throw new Failure('No verified result');
    await memory('dream', key);
    const {url, offer, mode, hits} = result;
    return {url, model, spec, offer, mode, hits, route, verified};
  } finally {
    await bound?.close();
    await cdp.detach().catch(() => {});
  }
}
