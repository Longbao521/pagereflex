import test from 'node:test';
import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { once } from 'node:events';
import { mkdtemp, rm } from 'node:fs/promises';
import { resolve } from 'node:path';
import { promisify } from 'node:util';
import { guideServer } from '../../examples/guide.js';

const cli = process.env.PAGEREFLEX_CLI || resolve('runtime/cli.js');
const exec = promisify(execFile);

test('ordinary browsing teaches a documentation path across CLI processes', async t => {
  const home = await mkdtemp('/tmp/pr-guide-');
  t.after(() => rm(home, {recursive: true, force: true}));
  const server = guideServer().listen(0, '127.0.0.1');
  await once(server, 'listening');
  t.after(() => server.close());
  const url = `http://127.0.0.1:${server.address().port}/`;
  const visits = [];
  server.on('request', req => {
    if (['/', '/guide', '/installation'].includes(req.url)) visits.push(req.url);
  });

  async function run(args, actions = []) {
    const proc = exec(process.execPath, [cli, ...args], {
      env: {...process.env, PAGEREFLEX_HOME: home}, cwd: home, timeout: 60000,
    });
    proc.child.stdin.end(actions.map(a => JSON.stringify(a) + '\n').join(''));
    const {stdout} = await proc;
    return stdout.trim().split('\n').map(line => JSON.parse(line));
  }

  const [start, guide, first] = await run(['browse', url], [
    {action: 'click', name: 'Guide'}, {action: 'click', name: 'Installation'},
  ]);
  assert.ok(start.controls.some(c => c.role === 'link' && c.name === 'Guide' && c.ref));
  assert.equal(guide.url, url + 'guide');
  assert.equal(first.url, url + 'installation');
  assert.match(first.text, /Live visit #1/);

  const [again] = await run(['read', url, '--goal', 'Installation']);
  assert.equal(again.status, 'reused');
  assert.equal(again.url, first.url);
  assert.match(again.text, /Live visit #2/);

  const [miss] = await run(['read', url, '--goal', 'Unknown']);
  assert.equal(miss.url, url);
  assert.notEqual(miss.status, 'reused');
  assert.deepEqual(visits, ['/', '/guide', '/installation', '/', '/guide', '/installation', '/']);
});
