import test from 'node:test';
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdtemp, readdir, readFile, rm } from 'node:fs/promises';
import { createServer } from 'node:http';
import { join, resolve } from 'node:path';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StdioClientTransport } from '@modelcontextprotocol/sdk/client/stdio.js';

const cli = process.env.PAGEREFLEX_CLI || resolve('runtime/cli.js');

async function listen(t, handler) {
  const server = createServer(handler);
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => server.close());
  return 'http://127.0.0.1:' + server.address().port;
}

async function connect(t, home, origin) {
  const client = new Client({name: 'journey', version: '1.0.0'});
  await client.connect(new StdioClientTransport({
    command: process.execPath, args: [cli, 'mcp', '--allow-origin', origin],
    cwd: home, env: {...process.env, PAGEREFLEX_HOME: home},
  }));
  t.after(() => client.close());
  return async (tool, args, denied = false) => {
    const res = await client.callTool({name: 'pagereflex_' + tool, arguments: args});
    assert.equal(Boolean(res.isError), denied, res.content[0].text);
    if (!denied) return JSON.parse(res.content[0].text);
  };
}

test('ordinary searches teach a different MCP process how to find a new document', async t => {
  const home = await mkdtemp('/tmp/pr-docs-');
  t.after(() => rm(home, {recursive: true, force: true}));
  const requests = [];
  const origin = await listen(t, (req, res) => {
    const {pathname, searchParams} = new URL(req.url, 'http://localhost');
    res.setHeader('Content-Type', 'text/html; charset=utf-8');
    if (pathname === '/' || pathname === '/other') {
      return res.end(`<form action="/search" method="get">
        <label for="q">Search</label><input id="q" type="search" name="q">
        <button type="submit">Find</button></form>`);
    }
    const term = pathname === '/search' ? searchParams.get('q') : pathname.slice('/entry/'.length);
    if (!['Alpha10', 'Beta20', 'Gamma30'].includes(term)) return res.writeHead(404).end();
    requests.push(req.url);
    if (pathname === '/search') return res.end(`<a href="/entry/${term}">${term}</a>`);
    res.end(`<h1>${term}</h1><p>Current edition ${requests.length}</p>`);
  });
  const url = origin + '/';
  const learn = await connect(t, home, origin);
  for (const value of ['Alpha10', 'Beta20']) {
    const page = await learn('open', {url});
    const {session} = page;
    const ref = page.controls.find(c => c.name === 'Search')?.ref;
    assert.ok(ref);
    await learn('act', {session, action: 'fill', ref, value});
    await learn('act', {session, action: 'click', name: 'Find'});
    const detail = await learn('act', {session, action: 'click', name: value});
    assert.equal(detail.url, url + 'entry/' + value);
    await learn('act', {session, action: 'close'});
  }

  const revisit = await connect(t, home, origin);
  const task = {goal: 'Gamma30', input: 'Gamma30'};
  const unrelated = await revisit('open', {url: url + 'other', ...task});
  assert.notEqual(unrelated.status, 'reused');
  assert.equal(unrelated.url, url + 'other');
  await revisit('act', {session: unrelated.session, action: 'close'});
  const result = await revisit('open', {url, ...task});
  assert.equal(result.status, 'reused');
  assert.equal(result.url, url + 'entry/Gamma30');
  assert.match(result.text, /Gamma30/);
  assert.match(result.text, /Current edition 6/);
  assert.deepEqual(requests, ['Alpha10', 'Beta20', 'Gamma30'].flatMap(term =>
    ['/search?q=' + term, '/entry/' + term]));
  await revisit('act', {session: result.session, action: 'close'});
  const summary = await revisit('wiki', {origin, capability: 'navigation'});
  assert.ok(summary.paths.some(p => p.samples === 2 && p.hits === 1 && p.actions.length === 3));
  for (const file of await readdir(home, {recursive: true, withFileTypes: true})) {
    if (file.isFile()) {
      const data = await readFile(join(file.parentPath, file.name), 'utf8');
      assert.doesNotMatch(data, /Alpha10|Beta20|Gamma30/);
    }
  }
});

test('ordinary actions reject cross-origin navigation, passwords and POST forms', async t => {
  const home = await mkdtemp('/tmp/pr-boundary-');
  t.after(() => rm(home, {recursive: true, force: true}));
  let forbidden = 0;
  const outside = await listen(t, (_, res) => { forbidden++; res.end(); });
  const origin = await listen(t, (req, res) => {
    if (req.method !== 'GET' || req.url === '/write') forbidden++;
    res.setHeader('Content-Type', 'text/html; charset=utf-8');
    res.end(`<a href="${outside}/">External</a>
      <label for="secret">Password</label><input id="secret" type="password">
      <form method="post" action="/write"><button type="submit">Save</button></form>
      <form id="override"><input type="search" aria-label="Query" name="q"></form>
      <button form="override" formaction="/write">Look up</button>
      <a href="/write?action=delete">Details</a>`);
  });
  const call = await connect(t, home, origin);
  await call('open', {url: outside}, true);
  const {session} = await call('open', {url: origin + '/'});
  await call('act', {session, action: 'fill', name: 'Password', value: 'example'}, true);
  await call('act', {session, action: 'click', name: 'Save'}, true);
  await call('act', {session, action: 'click', name: 'External'}, true);
  await call('act', {session, action: 'click', name: 'Details'}, true);
  await call('act', {session, action: 'fill', name: 'Query', value: 'term'}, true);
  await call('act', {session, action: 'close'});
  assert.equal(forbidden, 0);
});

test('a disclosure and an asynchronous in-page transition are learned as one path', async t => {
  const home = await mkdtemp('/tmp/pr-spa-');
  t.after(() => rm(home, {recursive: true, force: true}));
  const origin = await listen(t, (_, res) => {
    res.setHeader('Content-Type', 'text/html; charset=utf-8');
    res.end(`<h1>Map</h1><details><summary>Trails</summary><a href="/river">Riverside</a></details>
      <script>
        document.querySelector('a').onclick = e => {
          e.preventDefault();
          history.pushState({}, '', '/river');
          document.querySelector('h1').textContent = 'Loading...';
          setTimeout(() => document.querySelector('h1').textContent = 'River trail', 300);
        };
      </script>`);
  });
  const call = await connect(t, home, origin);
  const {session} = await call('open', {url: origin});
  await call('act', {session, action: 'click', name: 'Trails'});
  const first = await call('act', {session, action: 'click', name: 'Riverside'});
  assert.equal(first.status, 'learned');
  await call('act', {session, action: 'close'});
  const hint = await call('open', {url: origin});
  assert.equal(hint.url, origin + '/');
  assert.deepEqual(hint.suggested, [hint.controls.find(c => c.name === 'Trails').ref]);
  await call('act', {session: hint.session, action: 'close'});
  const again = await call('read', {url: origin, goal: 'River trail'});
  assert.equal(again.status, 'reused');
  assert.equal(again.hits, 2);
  assert.equal(again.url, origin + '/river');
});

test('filter labels are bound to actual option values, and old references expire', async t => {
  const home = await mkdtemp('/tmp/pr-filter-');
  t.after(() => rm(home, {recursive: true, force: true}));
  let id = 'fr';
  const requested = [];
  const origin = await listen(t, (req, res) => {
    res.setHeader('Content-Type', 'text/html; charset=utf-8');
    if (req.url.startsWith('/events?')) {
      requested.push(req.url);
      return res.end('<h1>Paris</h1>');
    }
    res.end(`<form action="/events">
      <label>City<select name="region"><option>All</option>
      <option value="${id}">Paris</option></select></label><button>Filter</button></form>`);
  });
  const call = await connect(t, home, origin);
  const page = await call('open', {url: origin});
  const {session} = page;
  await call('act', {session, action: 'snapshot'});
  const ref = page.controls.find(c => c.role === 'combobox').ref;
  await call('act', {session, action: 'select', ref, value: 'Paris'}, true);
  await call('act', {session, action: 'select', name: 'City', value: 'Paris'});
  await call('act', {session, action: 'click', name: 'Filter'});
  await call('act', {session, action: 'close'});
  const goal = {url: origin, goal: 'Paris', input: 'Paris'};
  assert.equal((await call('read', goal)).status, 'reused');
  id = 'other';
  const drift = await call('read', goal);
  assert.equal(drift.status, 'changed');
  assert.equal(drift.hits, 0);
  assert.deepEqual(requested, ['/events?region=fr', '/events?region=fr']);
});

test('one search is exact only, and conflicting page text cannot confirm its title', async t => {
  const home = await mkdtemp('/tmp/pr-enter-');
  t.after(() => rm(home, {recursive: true, force: true}));
  let requests = 0;
  const origin = await listen(t, (req, res) => {
    res.setHeader('Content-Type', 'text/html; charset=utf-8');
    if (req.url === '/') return res.end('<form action="/index"><label>Lookup<input name="q"></label></form>');
    if (!req.url.startsWith('/index?')) return res.writeHead(404).end();
    requests++;
    res.end(`<title>Oak</title><h1>${requests > 2 ? 'Pine' : 'Oak'}</h1>`);
  });
  const call = await connect(t, home, origin);
  const {session} = await call('open', {url: origin});
  await call('act', {session, action: 'fill', name: 'Lookup', value: 'Oak'});
  await call('act', {session, action: 'press', name: 'Lookup', value: 'Escape'}, true);
  await call('act', {session, action: 'press', name: 'Lookup'});
  await call('act', {session, action: 'close'});
  const search = term => call('read', {url: origin, input: term, goal: term});
  assert.equal((await search('Elm')).status, 'miss');
  assert.equal(requests, 1);
  assert.equal((await search('Oak')).status, 'reused');
  assert.equal((await search('Oak')).status, 'changed');
  assert.equal(requests, 3);
});

test('MCP transfers a native disclosure only when the target belongs to the live section', async t => {
  const home = await mkdtemp('/tmp/pr-accordion-');
  t.after(() => rm(home, {recursive:true, force:true}));
  const calls = [];
  for (const [name, goal] of [['Topics','Science'],['Chapters','Sculpture'],['目录','地理']]) {
    const origin = await listen(t, (req, res) => {
      res.setHeader('Content-Type','text/html; charset=utf-8');
      if (req.url === '/favicon.ico') return res.end();
      calls.push(req.url);
      if (req.url === '/item') return res.end(`<h1>${goal}</h1>`);
      res.end(`<details><summary>${name}</summary><a href="/item">${goal}</a></details>`);
    });
    const call = await connect(t, home, origin);
    const url = origin + '/';
    if (goal !== '地理') {
      const {session} = await call('open', {url});
      await call('act', {session, action:'click', name});
      await call('act', {session, action:'click', name:goal});
      await call('act', {session, action:'close'});
    } else {
      const data = await call('read', {url, goal});
      assert.equal(data.status, 'reused');
      assert.equal(data.layer, 'shared');
      assert.equal(data.pattern, 'expand.goal');
      assert.equal(data.hits, 2);
    }
  }
  assert.deepEqual(calls, ['/', '/item', '/', '/item', '/', '/item']);
});
