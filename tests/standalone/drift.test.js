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

test('changed link destinations stop replay and ordinary browsing repairs the path', async t => {
  const home = await mkdtemp('/tmp/pr-drift-');
  t.after(() => rm(home, {recursive: true, force: true}));
  let href = '/notes';
  const opened = [];
  const server = createServer((req, res) => {
    res.writeHead(200, {'Content-Type': 'text/html', 'Cache-Control': 'no-store'});
    if (req.url === '/') return res.end(`<h1>Journal</h1><a href="${href}">Field notes</a>`);
    if (req.url === '/favicon.ico') return res.end();
    opened.push(req.url);
    // Even the decoy has the expected heading. It must never be requested.
    res.end('<h1>Field notes</h1>');
  }).listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => server.close());
  const origin = `http://127.0.0.1:${server.address().port}`;

  async function run(args, workspace = 'journal', memory = 'on') {
    const proc = exec(process.execPath, [cli, ...args], {cwd: home, timeout: 60000,
      env: {...process.env, PAGEREFLEX_HOME: home, PAGEREFLEX_WORKSPACE: workspace,
        PAGEREFLEX_MEMORY: memory}});
    proc.child.stdin.end(args[0] === 'browse' ? '{"action":"click","name":"Field notes"}\n' : '');
    return JSON.parse((await proc).stdout.trim().split('\n').at(-1));
  }
  const browse = ['browse', origin];
  const read = ['read', origin, '--goal', 'Field notes'];
  const paths = ['paths', origin];
  assert.equal((await run(browse)).status, 'learned');
  assert.equal((await run(read, 'journal', 'off')).status, 'miss');
  assert.equal((await run(read, 'private')).status, 'miss');
  await run(browse, 'private', 'off');
  assert.deepEqual((await run(paths, 'private')).paths, []);

  href = '/archive';
  assert.equal((await run(read)).status, 'changed');
  assert.equal((await run(read)).status, 'miss');
  assert.equal((await run(paths)).paths[0].state, 'quarantined');
  assert.deepEqual(opened, ['/notes', '/notes']);

  href = '/revised';
  assert.equal((await run(browse)).status, 'learned');
  assert.equal((await run(read)).status, 'reused');
  assert.ok((await run([...paths, '--forget'])).forgottenSamples > 0);
  assert.deepEqual((await run(paths)).paths, []);
  assert.equal((await run(read)).status, 'miss');
  assert.deepEqual(opened, ['/notes', '/notes', '/revised', '/revised']);
});
