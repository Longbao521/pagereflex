import assert from 'node:assert/strict';
import {mkdtempSync, readFileSync, rmSync} from 'node:fs';
import {join} from 'node:path';
import test from 'node:test';
import { Paths } from '../../runtime/paths.js';

function workspace(t) {
  const home = mkdtempSync('/tmp/pr-patterns-');
  const env = process.env;
  process.env = {...env, PAGEREFLEX_HOME: home, PAGEREFLEX_TRANSFER: 'shared', PAGEREFLEX_MEMORY: 'on'};
  const opened = [];
  t.after(() => {
    for (const p of opened) p.close();
    process.env = env;
    rmSync(home, {recursive: true, force: true});
  });
  return id => {
    const p = new Paths('https://' + id + '.example');
    opened.push(p);
    return p;
  };
}

function link(from, to, name, heading = name) {
  return {from, to, heading, proof:'heading', action:'click',
    control:{name, kind:'link', role:'link', target:to}};
}

test('induce a composed method before redaction, with independent active evidence', t => {
  const store = workspace(t);
  const a = store('red'), b = store('blue'), cold = store('green');
  const observe = (p, caption, goal, automated = false) => {
    const url = p.origin + '/';
    const trace = [link(url, url + 'help', caption), link(url + 'help', url + 'end', goal)];
    p.learn(trace, goal, {automated});
  };
  observe(a, 'Documentation', 'Amberwood');
  observe(a, 'Documentation', 'Amberwood');
  observe(b, 'Docs', 'Silverpine', true);
  assert.deepEqual(cold.patterns(), []);
  observe(b, 'Docs', 'Silverpine');
  assert.deepEqual(cold.patterns().map(p => [p.layer, p.pattern]), [['shared', 'docs.goal']]);
  const bytes = readFileSync(join(process.env.PAGEREFLEX_HOME, 'paths.sqlite'));
  assert.doesNotMatch(bytes.toString(), /Amberwood|Silverpine|Documentation|red\.example|\/help/);
  process.env.PAGEREFLEX_WORKSPACE = 'elsewhere';
  assert.deepEqual(store('green').patterns(), []);
  const plan = a.match(a.origin + '/', 'Amberwood');
  a.mark(plan, false);
  assert.deepEqual(cold.patterns(), []);
  observe(a, 'Documentation', 'Amberwood');
  assert.equal(cold.patterns().length, 1);
  a.inspect(true);
  assert.deepEqual(cold.patterns(), []);
});

test('no promotion for unrelated step sequences or identical objects', t => {
  const store = workspace(t);
  for (const p of [store('one'), store('two')]) {
    const from = p.origin + '/';
    p.learn([link(from, from + 'a', 'Identical')], 'Identical');
    p.learn([link(from, from + 'b', 'Arbitrary'), link(from + 'b', from + 'c', p.origin)], p.origin);
  }
  assert.deepEqual(store('three').patterns(), []);
});

test('a verified search method does not retain the query, form field or endpoint', t => {
  const store = workspace(t);
  for (const [p, value] of [[store('alpha'), 'CherryRed'], [store('beta'), 'SeaBlue']]) {
    const from = p.origin + '/';
    const control = {name:'Search', role:'searchbox', kind:'input', field:'privateField', target:from+'lookup'};
    const results = control.target + '?privateField=' + value;
    p.learn([{action:'fill', value, control, from, to:from, proof:'fill'},
      {action:'press', control, from, to:results, proof:'navigation'},
      link(results, from+'item', value)], value);
  }
  assert.deepEqual(store('gamma').patterns().map(p => p.pattern), ['fill.press.goal']);
  const bytes = readFileSync(join(process.env.PAGEREFLEX_HOME, 'paths.sqlite'));
  assert.doesNotMatch(bytes.toString(), /CherryRed|SeaBlue|privateField|lookup/);
});

test('bind only learned methods to unambiguous current controls', async () => {
  const {choose} = await import('../../runtime/transfer.js');
  const patterns = ['goal','input','docs.goal','expand.goal','fill.press.goal','fill.submit.goal']
    .map(pattern => ({layer:'shared', pattern}));
  const docs = {kind:'link', name:'Documentation'};
  const item = {kind:'link', name:'Topic'};
  const search = {kind:'input', role:'searchbox', name:'Find', field:'q', target:'https://example.org/s'};
  const pick = (controls, input) => choose(patterns, controls, 'Topic', input);
  assert.equal(pick([docs, item]).pattern, 'goal');
  assert.equal(pick([docs, item, item]).ambiguous, true);
  assert.equal(pick([docs]).pattern, 'docs.goal');
  assert.equal(pick([docs, {...docs, name:'Docs'}]).ambiguous, true);
  assert.equal(pick([item], 'n/a').pattern, undefined);
  assert.equal(pick([search], 'Topic').pattern, 'fill.press.goal');
  assert.equal(pick([search, search], 'Topic').ambiguous, true);
  assert.equal(pick([{...search, target:''}], 'Topic').pattern, undefined);
  assert.equal(pick([search]).pattern, undefined);
  assert.equal(pick([{kind:'details', expanded:'false', reveals:['Elsewhere']}]).pattern, undefined);
  assert.equal(choose([], [item], 'Topic').pattern, undefined);
});

test('automatic local copies are exact only', t => {
  const p = workspace(t)('green');
  const from = p.origin + '/';
  const control = {name:'Search', role:'searchbox', kind:'input', field:'q', target:from+'lookup'};
  for (const value of ['Red', 'Blue']) {
    p.learn([{action:'fill', value, control, from, to:from, proof:'fill'},
      {action:'press', control, from, to:control.target+'?q='+value, proof:'heading', heading:value}],
    value, {automated:true});
  }
  assert.ok(p.match(from, 'Blue', 'Blue').steps);
  assert.ok(!p.match(from, 'Green', 'Green').steps);
});

test('a safe single submit button does not prevent a demonstrated Enter action', async () => {
  const {choose} = await import('../../runtime/transfer.js');
  const field = {kind:'input', role:'searchbox', name:'Search', field:'q', target:'https://example.org/'};
  const controls = [field, {...field, kind:'submit', role:'button', name:'Find'}];
  const press = {pattern:'fill.press.goal', layer:'shared'};
  assert.equal(choose([press], controls, 'Foo', 'Foo').pattern, press.pattern);
  const submit = {pattern:'fill.submit.goal', layer:'shared'};
  assert.equal(choose([press,submit], controls, 'Foo', 'Foo').pattern, submit.pattern);
});

test('failed transfers stop only the affected goal and forget drops the block', t => {
  const store = workspace(t), p = store('cold');
  const url = p.origin + '/';
  for (const q of [store('one'),store('two')]) {
    q.learn([link(q.origin + '/', q.origin + '/a', q.origin)], q.origin);
  }
  p.stop(url, 'One');
  assert.deepEqual(p.patterns(url, 'One'), []);
  assert.equal(p.patterns(url, 'Two').length, 1);
  p.inspect(true);
  assert.equal(p.patterns(url, 'One').length, 1);
});
