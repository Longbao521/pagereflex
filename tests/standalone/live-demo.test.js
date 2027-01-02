import test from 'node:test';
import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { once } from 'node:events';
import { createServer } from 'node:http';
import { resolve } from 'node:path';
import { promisify } from 'node:util';
import { runSiteDemo } from '../../runtime/live-demo.js';

const cli = process.env.PAGEREFLEX_CLI || resolve('runtime/cli.js');
const exec = promisify(execFile);

test('live demo selects only the two built-in sites and rejects overrides', async () => {
  // Stop before any public navigation, including for accepted site names.
  const env = {...process.env, PAGEREFLEX_CHROMIUM: '/missing-demo-chrome',
    PAGEREFLEX_OFFLINE: '1', PAGEREFLEX_PROXY: 'http://127.0.0.1:1'};
  const run = (...args) => exec(process.execPath, [cli, 'demo', ...args], {env, timeout: 30000});
  for (const id of ['ruby', 'go']) {
    await assert.rejects(run(id), {stderr: /Invalid PAGEREFLEX_CHROMIUM path/});
  }
  for (const args of [
    ['constructor'], ['ruby', 'go'], ['go', 'https://example.org/'],
    ['ruby', '--driver', 'browser-use'], ['go', '--allow-origin', 'https://example.org'],
    ['ruby', '--goal', 'Other'],
  ]) {
    await assert.rejects(run(...args), {stderr: /pagereflex demo/});
  }
});

async function docs(t, id) {
  const goal = id === 'ruby' ? 'To Ruby From Python' : 'Writing Web Applications';
  const names = id === 'ruby' ? ['Docs', goal] : [goal];
  const paths = id === 'ruby' ? ['/', '/docs', '/article'] : ['/docs', '/article'];
  const requests = [];
  const server = createServer((req, res) => {
    if (!paths.includes(req.url)) return res.writeHead(404).end();
    requests.push(req.url);
    res.writeHead(200, {'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store'});
    if (req.url === '/') return res.end('<h1>Home</h1><a href="/docs">Docs</a>');
    if (req.url === '/docs') return res.end(`<h1>Docs</h1><a href="/article">${goal}</a>`);
    res.end(`<h1>${goal}</h1><p>Live revision ${requests.length}</p>`);
  }).listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => server.close());
  const origin = 'http://127.0.0.1:' + server.address().port;
  return {site: {id, url: origin + paths[0], goal, names, expected: origin + '/article'}, requests, paths};
}

for (const id of ['ruby', 'go']) {
  test(`live demo verifies the ${id} route in three MCP sessions on loopback`, async t => {
    const {site, requests, paths} = await docs(t, id);
    const result = await runSiteDemo(site, cli);
    const {trials} = result;
    assert.equal(result.site, id);
    assert.deepEqual(result.scriptedLinkNames, site.names);
    assert.deepEqual(trials.map(r => [r.phase, r.memory, r.count]), [
      ['learn', true, paths.length], ['revisit', true, 1], ['control', false, paths.length],
    ]);
    for (const {phase, count, calls, textBytes} of trials) {
      assert.equal(calls.length, count);
      assert.equal(calls.at(-1).address, site.expected);
      assert.ok(calls.every(c => Number.isInteger(c.bytes) && c.bytes > 0));
      assert.equal(textBytes, calls.reduce((n, c) => n + c.bytes, 0));
      assert.equal(calls[0].name, 'open');
      if (phase === 'revisit') {
        assert.equal(calls[0].status, 'reused');
        assert.equal(calls[0].layer, 'page');
        assert.equal(calls[0].hits, site.names.length);
      } else {
        assert.equal(calls[0].status, 'miss');
        assert.deepEqual(calls.slice(1).map(c => c.name), site.names.map(() => 'act'));
        assert.equal(calls.at(-1).status, phase === 'learn' ? 'learned' : 'observed');
      }
    }
    // One MCP call still fetches all documents again.
    assert.deepEqual(requests, [...paths, ...paths, ...paths]);
  });
}

test('live demo rejects a matching heading at the wrong destination', async t => {
  const {site, requests, paths} = await docs(t, 'go');
  await assert.rejects(runSiteDemo({...site, expected: site.expected + '-other'}, cli));
  assert.deepEqual(requests, paths);
});
