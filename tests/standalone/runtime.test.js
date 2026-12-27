import test from 'node:test';
import assert from 'node:assert/strict';
import { mkdtemp, rm } from 'node:fs/promises';
import { spawnSync } from 'node:child_process';
import { createServer } from 'node:http';
import { once } from 'node:events';
import { resolve } from 'node:path';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StdioClientTransport } from '@modelcontextprotocol/sdk/client/stdio.js';
import { address, findChrome, originOf } from '../../runtime/browser.js';

const cli = process.env.PAGEREFLEX_CLI || resolve('runtime/cli.js');

test('CLI defaults to CDP, with optional executables absent', () => {
  const run = (...args) => spawnSync(process.execPath, [cli, ...args], {
    encoding: 'utf8', env: {...process.env, PATH: '/nonexistent'},
  });
  const status = JSON.parse(run('doctor').stdout);
  assert.equal(status.driver, 'cdp');
  assert.equal(status.adapter, null);
  for (const driver of ['browser-use', 'agent-browser']) {
    const error = run('doctor', '--driver', driver);
    assert.equal(error.status, 1);
    assert.match(error.stderr, /executable not found/);
  }
  assert.equal(run('mcp').status, 1);
  assert.equal(run('read', 'file:///etc/hosts').status, 1);
  assert.equal(run('read', 'https://example.org/', '--driver', 'unknown').status, 1);
  assert.throws(() => findChrome({PAGEREFLEX_CHROMIUM: '/incorrect/path'}));
  assert.equal(findChrome({}, ['/invalid', process.execPath]), process.execPath);
});

test('origin grants exclude lookalikes, credentials, and other ports', () => {
  const allow = new Set(['https://test.invalid']);
  assert.equal(address('https://test.invalid/a', allow).pathname, '/a');
  for (const s of ['https://test.invalid.evil', 'https://test.invalid:8080', 'file:///tmp',
    'https://a@test.invalid', 'http://test.invalid', 'data:text/html,hello']) {
    assert.throws(() => address(s, allow));
  }
  assert.throws(() => originOf('https://test.invalid/a'));
});

test('MCP reads live pages, isolates permissions, and publishes scoped evidence', async t => {
  const home = await mkdtemp('/tmp/pr-mcp-');
  t.after(() => rm(home, {recursive: true, force: true}));
  let blocked = 0;
  async function listen(handler) {
    const server = createServer(handler);
    server.listen(0, '127.0.0.1');
    await once(server, 'listening');
    t.after(() => server.close());
    return 'http://127.0.0.1:' + server.address().port;
  }
  const denied = await listen((_, res) => { blocked++; res.end(); });
  const origin = await listen((req, res) => {
    if (req.url === '/redirect') {
      res.writeHead(302, {Location: denied});
      return res.end();
    }
    if (req.method !== 'GET') blocked++;
    const subject = req.url.slice(1);
    res.writeHead(200, {'Content-Type': 'text/html; charset=utf-8'});
    res.end(`<article><h1>${subject}</h1><output>¥100</output>
      <a href="/R2">R2</a><img src="${denied}/img">
      <script>fetch('/write',{method:'POST'}).catch(()=>{})</script></article>`);
  });
  const client = new Client({name: 'smoke', version: '1.0.0'});
  await client.connect(new StdioClientTransport({command: process.execPath,
    args: [cli, 'mcp', '--allow-origin', origin], cwd: home,
    env: {...process.env, PAGEREFLEX_HOME: home},
  }));
  t.after(() => client.close());
  const listing = await client.listTools();
  assert.deepEqual(listing.tools.map(t => t.name).sort(),
    ['pagereflex_act', 'pagereflex_open', 'pagereflex_quote', 'pagereflex_read', 'pagereflex_wiki']);
  const read = args => client.callTool({name: 'pagereflex_read', arguments: args});
  const wiki = async () => {
    const res = await client.callTool({name: 'pagereflex_wiki', arguments: {origin}});
    return JSON.parse(res.content[0].text).pages;
  };
  assert.ok((await read({url: denied})).isError);
  assert.ok((await read({url: origin, driver: 'browser-use'})).isError);
  assert.ok((await read({url: origin + '/redirect'})).isError);
  assert.ok((await read({url: origin + '/R1', subject: 'other'})).isError);
  assert.deepEqual(await wiki(), []);
  for (const subject of ['R1', 'R2']) {
    const res = await read({url: origin + '/' + subject, subject});
    assert.ok(!res.isError, res.content[0].text);
    const data = JSON.parse(res.content[0].text);
    assert.equal(data.links[0].url, origin + '/R2');
    assert.equal(data.observation.outcome, 'verified');
    if (subject === 'R1') assert.deepEqual(await wiki(), []);
  }
  assert.ok((await wiki()).some(card => card.role === 'quote'));
  assert.equal(blocked, 0);
});
