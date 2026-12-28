import { randomUUID } from 'node:crypto';
import { setTimeout as delay } from 'node:timers/promises';
import { address, visit } from './browser.js';
import { Failure } from './core.js';
import { Paths } from './paths.js';
import { capture } from './surface.js';
import { bind, choose, confirmed } from './transfer.js';

function present(state, name) {
  if (!name) return false;
  const matches = state.headings.filter(h => h === name);
  return matches.length === 1 || (!matches.length && !state.primary.length && state.title === name);
}

function arrival(before, after, goal) {
  if (present(after, goal) && !present(before, goal)) return goal;
  const fresh = h => !present(before, h) && present(after, h);
  return after.primary.find(fresh) ||
    (after.title.length <= 240 && fresh(after.title) ? after.title : '') ||
    after.headings.find(fresh) || '';
}

// An expanded section can be a verified intermediate step even when it
// reveals links without adding an extra heading.
function opened(control, state) {
  if (!['panel', 'tab', 'details'].includes(control.kind)) return false;
  const matches = state.controls.filter(c => c.kind === control.kind &&
    c.name === control.name && c.relation === control.relation);
  if (matches.length !== 1) return false;
  const [current] = matches;
  if (control.kind === 'details') return control.expanded === 'false' && current.expanded === 'true';
  return !control.shown && current.shown && (control.kind === 'tab'
    ? current.selected === 'true' : current.expanded === 'true');
}

class Journey {
  constructor(page, origin, goal) {
    this.page = page;
    this.origin = origin;
    this.goal = goal;
    this.paths = new Paths(origin);
    this.trace = [];
    this.navigation = 0;
    page.on('response', res => {
      if (res.request().isNavigationRequest() && res.frame() === page.mainFrame()) {
        this.navigation++;
        this.valid = res.ok() && new URL(res.url()).origin === origin;
      }
    });
    this.valid = true; // visit already checked the first response.
  }

  async refresh() {
    await this.bound?.dispose();
    this.bound = null;
    if (!this.valid || new URL(this.page.url()).origin !== this.origin)
      throw new Failure('Unverified page or navigation outside this origin');
    this.bound = await capture(this.cdp, this.origin);
    return this.bound.state;
  }

  snapshot(status, extra = {}) {
    const state = this.bound.state;
    const suggested = this.paths.hints(state);
    const {url, title, text, headings} = state;
    const controls = state.controls.map(({ref, role, name, options, expanded}) =>
      ({ref, role, name, options, expanded: expanded ?? undefined}));
    const links = state.controls.filter(c => c.kind === 'link').slice(0, 40)
      .map(c => ({name: c.name, url: c.target}));
    return {status, url, title, text, headings, controls, suggested, links, ...extra};
  }

  async start(input) {
    this.cdp = await this.page.context().newCDPSession(this.page);
    const state = await this.refresh();
    if (!this.goal) return this.snapshot('ready');
    if (present(state, this.goal)) return this.snapshot('reached');
    const plan = this.paths.match(state.url, this.goal, input);
    if (plan.ambiguous) return this.snapshot('ambiguous');
    if (!plan.steps) return this.transfer(state, input);
    let hits = 0;
    try {
      for (const expected of plan.steps) {
        const current = this.bound.state;
        if (this.paths.source(current.url, input) !== expected.source)
          throw new Failure('Unexpected source');
        const matches = current.controls.filter(c => this.paths.binding(c, input) === expected.control);
        if (matches.length !== 1) throw new Failure('Control missing or ambiguous');
        const step = await this.perform(matches[0], expected.action, input);
        if (!step || JSON.stringify(this.paths.encode(step, input)) !== JSON.stringify(expected))
          throw new Failure('Page changed');
        hits++;
      }
      if (!present(this.bound.state, this.goal)) throw new Failure('Unverified destination');
    } catch {
      // Never issue another click to recover from an uncertain outcome.
      this.paths.mark(plan, false);
      this.trace = [];
      this.pending = undefined;
      await this.refresh();
      return this.snapshot('changed', {hits, layer:'page'});
    }
    this.paths.mark(plan, true);
    return this.snapshot('reused', {hits, layer:'page'});
  }

  async transfer(entry, input) {
    const methods = this.paths.patterns(entry.url, this.goal);
    const plan = choose(methods, entry.controls, this.goal, input);
    if (!plan.control) return this.snapshot(plan.ambiguous ? 'ambiguous' : 'miss');
    const {layer, pattern, symbols} = plan;
    const trace = [];
    try {
      for (const [i, symbol] of symbols.entries()) {
        const next = i === 0 ? plan : bind(symbols.slice(i), this.bound.state.controls,
          this.goal, input, trace[0].control);
        if (!next.control) throw new Failure('Missing or ambiguous transfer control');
        if (symbols[i-1] === 'expand' && next.control.disclosure !== trace[i-1].control.name)
          throw new Failure('Link outside the expanded section');
        const step = await this.perform(next.control, next.action, input);
        if (!confirmed(symbol, step)) throw new Failure('Unverified transfer step');
        trace.push(step);
      }
      if (trace.at(-1).heading !== this.goal || !present(this.bound.state, this.goal))
        throw new Failure('Unverified transfer destination');
    } catch {
      // An action may already have happened. Do not try a different pattern
      // or let an uncertain trace join subsequent manual observations.
      this.paths.stop(entry.url, this.goal);
      this.pending = undefined;
      await this.refresh();
      return this.snapshot('changed', {layer, pattern, hits:trace.length});
    }
    // A verified transfer can short-cut this particular visit in future, but
    // cannot train the next site or teach a method from its own predictions.
    this.paths.learn(trace, this.goal, {automated:true, linkInput:input});
    return this.snapshot('reused', {layer, pattern, hits:trace.length});
  }

  async perform(control, action, input) {
    const before = this.bound.state;
    const value = ['fill', 'select'].includes(action) ? input : undefined;
    if (['fill', 'select'].includes(action) && !value)
      throw new Failure('A value is required');
    const nav = this.navigation;
    const sent = await this.bound.act(control.ref, action, value ?? null, this.pending ?? null);
    if (sent !== true) throw new Failure(sent === false ?
      'Unavailable or stale control. Request a fresh snapshot.' : 'Action outcome unknown');

    const submission = control.kind === 'submit' || action === 'press';
    const until = Date.now() + (submission || control.kind === 'link' ? 15000 : 1800);
    let after, heading, candidate, expanded, stable = false;
    do {
      await delay(40);
      try {
        await this.page.waitForLoadState('domcontentloaded', {timeout: 3000});
        after = await this.refresh();
      } catch (error) {
        if (Date.now() < until && this.valid && !this.page.isClosed()) continue;
        throw error;
      }
      heading = arrival(before, after, this.goal);
      expanded = opened(control, after);
      if (action === 'fill' && !heading) {
        stable = true;
        break;
      }
      // pushState alone is not a completed transition. Wait for the new
      // heading or an acknowledged panel/selection state to settle.
      const settled = JSON.stringify([after.url, heading, after.primary, after.title, expanded]);
      const loading = /^(loading|please wait|加载中|正在加载)[. …!]*$/i.test(heading);
      if (!loading && candidate === settled &&
          (heading || expanded || (this.navigation !== nav && before.url !== after.url) ||
            (action === 'select' && control.target))) {
        stable = true;
        break;
      }
      candidate = settled;
      await delay(80);
    } while (Date.now() < until);
    if (!after || !this.valid || !stable) throw new Failure('No successful page observation');
    const moved = before.url !== after.url;
    const destination = new URL(after.url);
    if (control.kind === 'link' && moved && after.url !== control.target)
      throw new Failure('Link destination changed');
    if (submission) {
      const target = new URL(control.target);
      const sentValues = destination.searchParams.getAll(control.field);
      if (!moved || destination.pathname !== target.pathname || sentValues.length !== 1 ||
          sentValues[0] !== this.pending || destination.searchParams.size !== 1)
        throw new Failure('Unconfirmed search submission');
    }
    this.pending = !moved && value ? (action === 'select'
      ? control.values[control.options.indexOf(value)] : value) : undefined;
    // A plain script button can be operated explicitly, but it carries no
    // declarative evidence of a read-only effect. Never replay it unattended.
    if (control.kind === 'button' ||
        (['details', 'panel', 'tab'].includes(control.kind) && !expanded)) return null;
    if (moved && this.navigation === nav && !heading) return null;
    const proof = expanded ? 'expanded' : heading ? 'heading' : moved ? 'navigation' : action;
    return {from: before.url, to: after.url, control, action, value, heading, proof};
  }

  async act({action, ref, name, value}) {
    if (value !== undefined && !['fill', 'select'].includes(action) &&
        !(action === 'press' && value === 'Enter')) throw new Failure('Unexpected action value');
    if (action === 'snapshot' || action === 'wait') {
      if (action === 'wait') {
        const until = Date.now() + 5000;
        do {
          await delay(100);
          if (!name || present(await this.refresh(), name)) break;
          if (Date.now() >= until) throw new Failure('Heading did not appear');
        } while (true);
      }
      await this.refresh();
      return this.snapshot('ready');
    }
    if (!this.bound) throw new Failure('Request a fresh snapshot first');
    const matches = this.bound.state.controls.filter(c => ref ? c.ref === ref : c.name === name);
    if (matches.length !== 1 || Boolean(ref) === Boolean(name))
      throw new Failure('Provide one unique control name or current ref');
    let step;
    try {
      step = await this.perform(matches[0], action, value);
    } catch (error) {
      this.trace = [];
      this.pending = undefined;
      await this.bound?.dispose();
      this.bound = null;
      throw error;
    }
    let learned = false;
    if (step) {
      const last = this.trace.at(-1);
      if (last && last.to !== step.from) this.trace = [];
      this.trace.push(step);
      if (this.trace.length > 12) this.trace.shift();
      if (step.heading) {
        // Learn useful suffixes as well as the route from the original entry.
        // Never start a suffix halfway through a form on the same page.
        for (let i = 0; i < this.trace.length; i++) {
          if (i && this.trace[i - 1].from === this.trace[i].from) continue;
          if (this.trace[i].control.kind === 'submit' || this.trace[i].action === 'press') continue;
          learned = this.paths.learn(this.trace.slice(i), step.heading) || learned;
        }
      }
    } else this.trace = [];
    return this.snapshot(learned ? 'learned' : 'observed');
  }

  async close() {
    this.paths.close();
    await this.bound?.dispose();
    await this.cdp?.detach().catch(() => {});
  }
}

export async function readPage({url, goal, input}, {driver, allowed}) {
  const target = address(url, allowed);
  return visit(target, driver, async page => {
    const journey = new Journey(page, target.origin, goal);
    try { return await journey.start(input); }
    finally { await journey.close(); }
  });
}

// The visit callback owns the guest profile, driver and tab. Keeping the callback
// alive across tool calls makes EOF, explicit close and expiry share one cleanup.
export class Sessions {
  live = new Map();

  async open({url, goal, input}, {allowed, driver}) {
    const target = address(url, allowed);
    if (this.live.size >= 8) throw new Failure('Close an existing session first');
    const session = randomUUID();
    const ready = Promise.withResolvers(), release = Promise.withResolvers();
    const record = {release: release.resolve};
    this.live.set(session, record);
    record.done = visit(target, driver, async page => {
      const journey = record.journey = new Journey(page, target.origin, goal);
      try {
        const state = await journey.start(input);
        this.expire(session, record);
        ready.resolve({session, ...state});
        await release.promise;
      } finally {
        await journey.close();
      }
    }).catch(ready.reject).finally(() => {
      clearTimeout(record.timer);
      this.live.delete(session);
    });
    return ready.promise;
  }

  expire(session, record) {
    record.timer = setTimeout(() => this.close(session), 300000);
    record.timer.unref();
  }

  async act({session, ...args}) {
    const record = this.live.get(session);
    if (!record || record.closing) throw new Failure('Session missing or expired');
    if (record.busy) throw new Failure('Another action is in progress');
    if (args.action === 'close') return this.close(session);
    clearTimeout(record.timer);
    record.busy = true;
    try {
      return {session, ...await record.journey.act(args)};
    } finally {
      record.busy = false;
      if (!record.closing) this.expire(session, record);
    }
  }

  async close(session) {
    const record = this.live.get(session);
    if (record) {
      record.closing = true;
      record.release();
      await record.done;
    }
    return {status: 'closed'};
  }

  async shutdown() {
    await Promise.all([...this.live.keys()].map(id => this.close(id)));
  }
}
