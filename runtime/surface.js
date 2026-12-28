// This function runs in a private Chromium world. Original element references
// stay there until one action consumes the observation. Nothing from a stored
// path is interpreted as HTML, JavaScript or a selector.
import { randomUUID } from 'node:crypto';
import { Failure } from './core.js';

function observe(origin, nonce) {
  const doc = document;
  const start = location.href;
  if (location.origin !== origin || !doc.body) throw Error();
  const norm = s => (s || '').trim().replace(/\s+/g, ' ');
  const visible = el => el && el.isConnected && el.ownerDocument === doc &&
    !el.closest('[hidden],[inert],[aria-hidden=true]') &&
    el.checkVisibility({checkOpacity: true, checkVisibilityCSS: true}) && el.getClientRects().length;
  const sensitive = /password|passcode|secret|credential|otp|one.time|\bauth\b|token|session|\bkey\b|credit|card.number|phone|e-?mail|username|address|密码|验证码|手机|邮箱|登录|凭证|密钥|银行卡/i;
  const risky = /(?:^|[\W_])(log[ -]?(in|out)|sign[ -]?(up|in|out)|register|delete|remove|send|post|pay|purchase|order|checkout|buy|subscribe|unsubscribe|submit|save|confirm|publish|update|create|invite|accept|approve|cancel|reset|revoke|edit|upload|download|share|follow|like|vote|add|merge|install)(?:$|[\W_])|删除|付款|支付|购买|下单|发送|提交|保存|确认|批准|注册|退出|登出|注销|发布|上传|转账|订阅|授权|同意|取消|点赞|关注|加入购物车/i;
  const safeURL = raw => {
    try {
      const url = new URL(raw, doc.baseURI);
      return url.origin === origin && ['https:', 'http:'].includes(url.protocol) &&
        !url.username && !url.password && !risky.test(decodeURIComponent(url.pathname)) &&
        !risky.test(decodeURIComponent(url.hash)) &&
        ![...url.searchParams].some(([k, v]) => sensitive.test(k) || risky.test(k) || risky.test(v)) && url.href;
    } catch { return false; }
  };
  function label(n, collapsed = false) {
    const labelled = norm(n.getAttribute('aria-labelledby')).split(' ')
      .map(id => id && doc.getElementById(id)?.innerText).filter(Boolean).join(' ');
    const caption = [...(n.labels || [])].map(el => {
      if (!el.contains(n)) return el.innerText;
      const copy = el.cloneNode(true);
      copy.querySelectorAll('select,input,textarea,button').forEach(child => child.remove());
      return copy.textContent;
    }).join(' ');
    const text = n.matches('input[type=submit]') ? n.value :
      n.matches('input,select') ? caption : collapsed ? n.textContent : n.innerText;
    const aria = norm(labelled || n.getAttribute('aria-label'));
    if (aria && norm(text) && aria !== norm(text)) return '';
    return aria || norm(text || n.placeholder || n.title || n.querySelector('img')?.alt);
  }
  function fieldAllowed(n) {
    return n.matches('select:not([multiple]),input') &&
      ['text', 'search', 'select-one'].includes(n.type) && !n.readOnly &&
      !sensitive.test([label(n), n.name, n.id, n.autocomplete, n.placeholder].join(' '));
  }
  function formTarget(form) {
    if (!form) return '';
    const submits = [...form.elements].filter(n => n.type === 'submit');
    if (submits.length > 1) return false;
    if (submits.length) {
      const [n] = submits, name = label(n);
      if (!visible(n) || n.matches(':disabled') || n.closest('[aria-disabled=true]') ||
          !name || name.length > 240 || risky.test(name)) return false;
    }
    if (form.method !== 'get' || form.target || doc.querySelector('base[target]') ||
        [...form.elements].some(n => n.matches('[formmethod],[formaction],[formtarget],input[type=image]') ||
          (n.type === 'submit' && n.name)))
      return false;
    const fields = [...form.elements].filter(n => !n.disabled && !['button','submit','reset','fieldset'].includes(n.type));
    if (fields.length !== 1 || !fieldAllowed(fields[0]) || !fields[0].name) return false;
    return safeURL(form.action);
  }
  function describe(n) {
    if (!visible(n) || n.matches(':disabled') || n.closest('[aria-disabled=true]')) return;
    const name = label(n);
    if (!name || name.length > 240 || risky.test(name)) return;
    const base = {name, relation: n.getAttribute('aria-controls'), expanded: n.getAttribute('aria-expanded')};
    if (n.matches('a[href]')) {
      const target = safeURL(n.href);
      if (!target || doc.querySelector('base[target]') || n.hasAttribute('download') || n.hasAttribute('ping') || (n.target && n.target !== '_self'))
        return;
      const summary = n.closest('details')?.querySelector(':scope > summary');
      return {...base, role: 'link', kind: 'link', target, disclosure: summary ? label(summary) : null};
    }
    if (n.matches('summary') && n.parentElement?.matches('details')) {
      // Only expand a native disclosure if the requested link is inside it.
      // These labels stay in the private observation, never the public snapshot.
      const details = n.parentElement;
      const reveals = details.open ? [] : [...details.querySelectorAll('a[href]')]
        .filter(a => a.closest('details') === details && safeURL(a.href) &&
          !a.closest('[hidden],[inert],[aria-hidden=true],[aria-disabled=true]') && !a.hasAttribute('download') &&
          !a.hasAttribute('ping') && (!a.target || a.target === '_self'))
        .map(a => label(a, true)).filter(name => name && name.length <= 240 && !risky.test(name));
      return {...base, role: 'button', kind: 'details', expanded: String(details.open), reveals};
    }
    const target = formTarget(n.form);
    if (target === false) return;
    if (n.matches('select,input:not([type=submit])')) {
      if (!fieldAllowed(n)) return;
      const field = n.name;
      if (n.matches('select')) {
        const choices = [...n.options].filter(o => !o.matches(':disabled'));
        return {...base, field, target, role: 'combobox', kind: 'select',
          options: choices.map(o => norm(o.label)), values: choices.map(o => o.value)};
      }
      return {...base, field, target, role: n.type === 'search' ? 'searchbox' : 'textbox', kind: 'input'};
    }
    if (n.type === 'reset') return;
    if (n.form && n.type === 'submit') {
      const field = [...n.form.elements].find(fieldAllowed);
      if (!target || !field) return;
      return {...base, field: field.name, role: 'button', kind: 'submit', target};
    }
    if (n.form) return;
    const tab = n.getAttribute('role') === 'tab';
    const panel = base.relation && doc.getElementById(base.relation);
    if (base.relation && (!panel || panel === n || doc.querySelectorAll('#' + CSS.escape(base.relation)).length !== 1))
      return;
    return {...base, role: tab ? 'tab' : 'button',
      kind: panel ? (tab ? 'tab' : 'panel') : 'button',
      selected: n.getAttribute('aria-selected'), shown: Boolean(visible(panel))};
  }
  const selectors = 'a[href],button,summary,input,select,[role=button],[role=tab]';
  const entries = () => [...doc.querySelectorAll(selectors)].flatMap(n => {
    const data = describe(n);
    return data ? [{n, data}] : [];
  });
  const nodes = entries();
  const controls = nodes.map(({data}, i) => ({...data, ref: nonce + '-' + i}));
  const headings = [...doc.querySelectorAll('h1,h2,h3,h4,h5,h6,[role=heading]')]
    .filter(visible).map(n => norm(n.innerText)).filter(s => s && s.length <= 240);
  const primary = [...doc.querySelectorAll('h1,[role=heading][aria-level="1"]')]
    .filter(visible).map(n => norm(n.innerText));
  const state = {url: start, primary, title: norm(doc.title).slice(0, 512),
    text: doc.body.innerText.slice(0, 16000), headings, controls};
  // This WeakMap lives only in our isolated world, never in the page's JS realm.
  const pending = window.prFilledForms ??= new WeakMap();
  let used = false;
  function act(ref, action, value, expectedInput) {
    if (used || location.href !== start || doc !== document) return false;
    used = true;
    const index = controls.findIndex(c => c.ref === ref);
    if (index < 0) return false;
    const {n, data} = nodes[index];
    const live = entries().filter(e => e.data.name === data.name && e.data.role === data.role);
    if (live.length !== 1 || live[0].n !== n || JSON.stringify(live[0].data) !== JSON.stringify(data)) return false;
    if (data.kind === 'submit' || action === 'press') {
      if (!n.form) return false;
      const field = [...n.form.elements].find(fieldAllowed);
      if (!field || pending.get(n.form) !== field) return false;
      if (!expectedInput || field.value !== expectedInput || field.name !== data.field) return false;
    }
    let event, dispatch, effect;
    if (action === 'click' && ['link','button','tab','panel','submit','details'].includes(data.kind)) {
      event = 'click';
      dispatch = () => n.click();
      effect = () => true;
    } else if (action === 'press' && data.kind === 'input' && n.form) {
      event = 'submit';
      dispatch = () => n.form.requestSubmit();
      effect = () => true;
    } else if (action === 'fill' && data.kind === 'input') {
      event = 'input';
      dispatch = () => {
        n.value = value;
        n.dispatchEvent(new InputEvent('input', {bubbles: true, data: value}));
      };
      effect = () => n.value === value;
    } else if (action === 'select' && data.kind === 'select') {
      const options = [...n.options].filter(o => !o.matches(':disabled') && norm(o.label) === value);
      if (options.length !== 1 || options[0].selected || risky.test(value) || risky.test(options[0].value)) return false;
      event = 'change';
      dispatch = () => {
        n.selectedIndex = options[0].index;
        n.dispatchEvent(new Event('input', {bubbles: true}));
        n.dispatchEvent(new Event('change', {bubbles: true}));
      };
      effect = () => n.selectedOptions[0] === options[0];
    } else return false;
    const receiver = event === 'submit' ? n.form : n;
    let acknowledged = false;
    const onEvent = e => { acknowledged = e.composedPath()[0] === receiver; };
    receiver.addEventListener(event, onEvent, {capture: true, once: true});
    dispatch();
    receiver.removeEventListener(event, onEvent, true);
    if (!acknowledged || !effect()) return 'unknown';
    if (n.form && ['fill', 'select'].includes(action)) pending.set(n.form, n);
    else if (n.form) pending.delete(n.form);
    return true;
  }
  return {state, act};
}

export async function capture(cdp, origin) {
  const group = randomUUID();
  const dispose = () => cdp.send('Runtime.releaseObjectGroup', {objectGroup: group}).catch(() => {});
  try {
    const {frameTree} = await cdp.send('Page.getFrameTree');
    const {executionContextId} = await cdp.send('Page.createIsolatedWorld', {
      frameId: frameTree.frame.id, worldName: 'pagereflex.observer',
    });
    const response = await cdp.send('Runtime.callFunctionOn', {
      executionContextId, functionDeclaration: observe.toString(), objectGroup: group,
      arguments: [{value: origin}, {value: group}],
    });
    if (response.exceptionDetails || !response.result.objectId) throw new Failure('No live document');
    const call = async (fn, ...args) => {
      const result = await cdp.send('Runtime.callFunctionOn', {
        objectId: response.result.objectId, functionDeclaration: fn,
        arguments: args.map(value => ({value})), returnByValue: true,
      });
      if (result.exceptionDetails) throw new Failure('Operation not confirmed');
      return result.result.value;
    };
    const state = await call('function(){return this.state}');
    return {state, dispose, act: (...args) => call('function(...args){return this.act(...args)}', ...args)};
  } catch (error) {
    await dispose();
    throw error;
  }
}
