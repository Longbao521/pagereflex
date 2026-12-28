import test from 'node:test';
import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { once } from 'node:events';
import { mkdtemp, rm } from 'node:fs/promises';
import { createServer } from 'node:http';
import { resolve } from 'node:path';
import { promisify } from 'node:util';

const cli = process.env.PAGEREFLEX_CLI || resolve('runtime/cli.js');
const exec = promisify(execFile);

async function library(t) {
  const home = await mkdtemp('/tmp/pr-transfer-');
  t.after(() => rm(home, {recursive: true, force: true}));
  async function run(args, options = {}, action) {
    const env = {...process.env, PAGEREFLEX_HOME: home, PAGEREFLEX_WORKSPACE: 'docs',
      PAGEREFLEX_MEMORY: 'on', ...options};
    if (!options.PAGEREFLEX_TRANSFER) delete env.PAGEREFLEX_TRANSFER;
    const proc = exec(process.execPath, [cli, ...args], {cwd: home, env, timeout: 60000});
    proc.child.stdin.end(action ? JSON.stringify(action) + '\n' : '');
    return JSON.parse((await proc).stdout.trim().split('\n').at(-1));
  }
  return {
    async teach(page, options) {
      const result = await run(['browse', page.url], options, {action: 'click', name: page.goal});
      assert.equal(result.status, 'learned');
      assert.equal(result.url, page.origin + page.href);
    },
    read: (page, options) => run(['read', page.url, '--goal', page.goal], options),
    forget: page => run(['paths', page.origin, '--forget']),
  };
}

// Each server is a different origin. Record requests even if a replay later fails
// its heading check, so a refusal cannot hide an unintended click.
async function website(t) {
  const entries = new Map();
  const server = createServer((req, res) => {
    res.writeHead(200, {'Content-Type': 'text/html', 'Cache-Control': 'no-store'});
    const entry = entries.get(req.url);
    if (entry) {
      const link = href => `<a href="${href}">${entry.goal}</a>`;
      return res.end(`<h1>Library</h1>${link(entry.href)}${entry.duplicate ? link('/copy' + entry.href) : ''}`);
    }
    if (req.url === '/favicon.ico') return res.end();
    for (const page of entries.values()) {
      if (req.url.endsWith('/' + page.goal)) {
        page.visits.push(req.url);
        return res.end(`<h1>${page.goal}</h1>`);
      }
    }
    res.end();
  }).listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => server.close());
  const origin = `http://127.0.0.1:${server.address().port}`;
  return (path, goal) => {
    const page = {origin, url: origin + path, goal, href: '/article/' + goal, visits: []};
    entries.set(path, page);
    return page;
  };
}

test('site transfer requires different examples and cannot bypass a quarantined path', async t => {
  const {teach, read} = await library(t);
  const site = await website(t);
  const first = site('/maps', 'Atlas');
  const second = site('/languages', 'Glossary');
  const third = site('/history', 'Timeline');
  const local = {PAGEREFLEX_TRANSFER: 'site'};
  await teach(first, local);
  await teach(first, local);
  assert.equal((await read(third, local)).status, 'miss');
  await teach(second, local);
  assert.equal((await read(third, {PAGEREFLEX_TRANSFER: 'off'})).status, 'miss');
  assert.deepEqual(third.visits, []);
  const result = await read(third, local);
  assert.equal(result.status, 'reused');
  assert.equal(result.layer, 'site');
  assert.deepEqual(third.visits, ['/article/Timeline']);

  third.href = '/revised/Timeline';
  assert.equal((await read(third)).status, 'changed');
  assert.equal((await read(third)).status, 'miss');
  assert.deepEqual(third.visits, ['/article/Timeline']);
});

test('shared transfer needs two independent origins and only local evidence survives forgetting', async t => {
  const {teach, read, forget} = await library(t);
  const [a, b, c, d] = await Promise.all(Array.from({length: 4}, () => website(t)));
  const first = a('/one', 'Mercury');
  const second = b('/two', 'Venus');
  const third = c('/three', 'Earth');
  const fourth = d('/four', 'Mars');
  await teach(first);
  await teach(a('/extra', 'Jupiter'));
  assert.equal((await read(third)).status, 'miss');
  await teach(second);
  for (const options of [{PAGEREFLEX_WORKSPACE: 'private'}, {PAGEREFLEX_TRANSFER: 'site'},
    {PAGEREFLEX_TRANSFER: 'off'}, {PAGEREFLEX_MEMORY: 'off'}]) {
    assert.equal((await read(third, options)).status, 'miss');
  }
  third.duplicate = true;
  assert.notEqual((await read(third)).status, 'reused');
  assert.deepEqual(third.visits, []);
  third.duplicate = false;
  const result = await read(third);
  assert.equal(result.status, 'reused');
  assert.equal(result.layer, 'shared');
  assert.equal(result.url, third.origin + third.href);
  const exact = await read(third, {PAGEREFLEX_TRANSFER: 'off'});
  assert.equal(exact.status, 'reused');
  assert.equal(exact.layer, 'page');
  assert.deepEqual(third.visits, ['/article/Earth', '/article/Earth']);

  // The third site was only visited automatically. It cannot replace site B.
  assert.ok((await forget(second)).forgottenSamples > 0);
  assert.equal((await read(fourth, {PAGEREFLEX_TRANSFER: 'shared'})).status, 'miss');
  assert.deepEqual(fourth.visits, []);
});

test('a hidden or risky submit control does not turn a form into an Enter-only search', async t => {
  const home = await mkdtemp('/tmp/pr-forms-');
  t.after(() => rm(home, {recursive:true, force:true}));
  const server = createServer((req, res) => {
    res.writeHead(200, {'Content-Type':'text/html'});
    res.end('<form action="/lookup"><input type="search" name="q" aria-label="Find"><button>Delete</button></form>' +
      '<form action="/catalog"><input type="search" name="k" aria-label="Lookup"><button hidden>Run</button></form>');
  }).listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => server.close());
  const {stdout} = await exec(process.execPath, [cli, 'read', 'http://127.0.0.1:' + server.address().port],
    {env:{...process.env, PAGEREFLEX_HOME:home}});
  assert.equal(JSON.parse(stdout).controls.filter(c => c.role === 'searchbox').length, 0);
});
