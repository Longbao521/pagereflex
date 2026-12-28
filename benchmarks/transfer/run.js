// Cold-start evaluation. Only the local training demonstrations contain actions.
// Never use a participant's normal browser profile or experience directory.
import assert from 'node:assert/strict';
import {createHash} from 'node:crypto';
import {copyFile, mkdtemp, readFile, rm, writeFile} from 'node:fs/promises';
import {join} from 'node:path';
import {DatabaseSync} from 'node:sqlite';
import {Sessions, readPage} from '../../runtime/journey.js';
import {Paths} from '../../runtime/paths.js';
import {fixtures} from './fixtures.js';
import {score} from './score.js';

const [suite, out] = process.argv.slice(2);
if (!['local','public'].includes(suite) || !out)
  throw Error('Usage: node benchmarks/transfer/run.js local|public OUTPUT.json');
const arms = ['site','rule','links','shared'];
const db = home => join(home, 'paths.sqlite');
const origin = url => new URL(url).origin;
const config = url => ({driver:'cdp', allowed:new Set([origin(url)])});
const heading = (state, goal) => state.headings.filter(name => name === goal).length === 1;
const temp = await mkdtemp('/tmp/pr-eval-');
const sites = await fixtures();
process.env.PAGEREFLEX_MEMORY = 'on';
process.env.PAGEREFLEX_WORKSPACE = 'evaluation';
process.env.PAGEREFLEX_OFFLINE = '1';
process.env.PAGEREFLEX_TRANSFER = 'shared';
process.env.PAGEREFLEX_HOME = temp;
const hash = async name => createHash('sha256').update(await readFile(new URL(name, import.meta.url))).digest('hex');

async function demonstrate({url, actions, goal, expectedUrl, allowedPaths}) {
  const sessions = new Sessions();
  const before = sites.requests.length;
  try {
    const {session} = await sessions.open({url}, config(url));
    let state;
    for (const action of actions) state = await sessions.act({session, ...action});
    assert.equal(state.status, 'learned');
    assert.equal(state.url, expectedUrl);
    assert(heading(state, goal));
    assert.deepEqual(sites.requests.slice(before), allowedPaths.map(path => origin(url) + path));
  } finally {
    await sessions.shutdown();
  }
}

// A stronger baseline than waiting for a known path. Give it the same label
// hint, controls and heading check. It sees no annotations or target URLs.
async function rule({url, goal, input}) {
  const sessions = new Sessions();
  try {
    const start = await sessions.open({url}, config(url));
    if (heading(start, goal)) return {...start, status:'reached'};
    const matches = start.controls.filter(c => c.role === 'link' && c.name === (input ?? goal));
    if (matches.length !== 1) return {...start, status:matches.length ? 'ambiguous' : 'miss'};
    const result = await sessions.act({session:start.session, action:'click', ref:matches[0].ref});
    return {...result, status:heading(result, goal) ? 'learned' : 'changed', hits:1};
  } finally {
    await sessions.shutdown();
  }
}

async function trial({id, url, goal, input}, arm) {
  const home = await mkdtemp(join(temp, 'trial-'));
  try {
    await copyFile(db(temp), db(home));
    process.env.PAGEREFLEX_HOME = home;
    process.env.PAGEREFLEX_TRANSFER = arm === 'site' || arm === 'rule' ? 'site' : 'shared';
    if (arm === 'links') {
      // Remove only composed methods from a private copy of the same snapshot.
      const copy = new DatabaseSync(db(home));
      try { copy.exec("DELETE FROM methods_v1 WHERE pattern NOT IN ('goal','input')"); }
      finally { copy.close(); }
    }
    const store = new Paths(origin(url));
    try {
      const memory = store.inspect();
      assert.equal(memory.paths.length, 0);
      assert.equal(memory.stoppedEntries, 0);
      assert(memory.methods.every(m => m.layer === 'shared' && m.support === 2));
    } finally { store.close(); }
    const before = sites.requests.length, start = performance.now();
    const row = {id, arm, status:'error', url:'', heading:false, steps:0};
    try {
      const args = {url, goal, input};
      const state = arm === 'rule' ? await rule(args) : await readPage(args, config(url));
      const {status, layer, pattern, hits} = state;
      Object.assign(row, {status, layer, pattern, steps:hits ?? 0, url:state.url, heading:heading(state, goal)});
    } catch (error) {
      row.error = error.message;
    }
    row.ms = Math.round(performance.now() - start);
    if (suite === 'local') row.requests = sites.requests.slice(before);
    console.error(id, arm, row.status, row.pattern || '', row.ms);
    return row;
  } finally { await rm(home, {recursive:true, force:true}); }
}

try {
  const files = ['fixtures.js','run.js','score.js','public.json',
    ...['paths','journey','surface','transfer','browser'].map(name => '../../runtime/' + name + '.js')];
  const report = {
    suite, started:new Date().toISOString(), node:process.version,
    sha256:Object.fromEntries(await Promise.all(files.map(async f => [f, await hash(f)]))),
    trainingOrigins:[...new Set(sites.training.map(t => origin(t.url)))],
    tasks:suite === 'local' ? sites.held : JSON.parse(await readFile(new URL('public.json', import.meta.url))),
    rows:[],
  };
  const begin = performance.now();
  for (const task of sites.training) await demonstrate(task);
  report.trainingMs = Math.round(performance.now() - begin);
  report.demonstrations = sites.training.map(({id, kind}) => ({id, kind}));
  const probe = new Paths(origin(report.tasks[0].url));
  try { report.methods = probe.patterns(); } finally { probe.close(); }
  console.error('Frozen training', report.methods);
  const frozen = await hash('file://' + db(temp));
  for (const [i, task] of report.tasks.entries()) {
    for (let j = 0; j < arms.length; j++) {
      report.rows.push(await trial(task, arms[(i+j) % arms.length]));
    }
  }
  assert.equal(await hash('file://' + db(temp)), frozen);
  report.finished = new Date().toISOString();
  report.summary = score(report);
  await writeFile(out, JSON.stringify(report, null, 2) + '\n', {flag:'wx'});
  console.log(JSON.stringify(report.summary, null, 2));
} finally {
  await sites.close();
  await rm(temp, {recursive:true, force:true});
}
