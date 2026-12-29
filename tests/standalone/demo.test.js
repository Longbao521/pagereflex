import test from 'node:test';
import assert from 'node:assert/strict';
import { execFile } from 'node:child_process';
import { mkdtemp, readdir, rm } from 'node:fs/promises';
import { join, resolve } from 'node:path';
import { promisify } from 'node:util';

const cli = process.env.PAGEREFLEX_CLI || resolve('runtime/cli.js');
const exec = promisify(execFile);

test('demo verifies a fresh page and a new origin with temporary memory', async t => {
  const dir = await mkdtemp('/tmp/pr-demo-test-');
  t.after(() => rm(dir, {recursive: true, force: true}));
  const env = {...process.env, TMPDIR: dir, PAGEREFLEX_HOME: join(dir, 'personal'),
    PAGEREFLEX_TRANSFER: 'off', PAGEREFLEX_MEMORY: 'off'};
  const run = (...args) => exec(process.execPath, [cli, 'demo', ...args], {cwd: dir, env, timeout: 90000});
  const {stdout} = await run();
  assert.match(stdout, /Guide → Installation[\s\S]*Live visit #1[\s\S]*Live visit #2/);
  assert.match(stdout, /layer: page.*2 verified steps/);
  assert.match(stdout, /Guides → Configuration[\s\S]*Guide → Shortcuts/);
  assert.match(stdout, /layer: shared.*2 verified steps/);
  assert.deepEqual((await readdir(dir)).filter(s => s === 'personal' || s.startsWith('pr-demo-')), []);

  env.PAGEREFLEX_CHROMIUM = '/missing-demo-chrome';
  await assert.rejects(run(), /Invalid PAGEREFLEX_CHROMIUM path/);
  assert.deepEqual((await readdir(dir)).filter(s => s === 'personal' || s.startsWith('pr-demo-')), []);
});

test('demo does not accept external targets, adapters or extra arguments', async () => {
  const {stdout} = await exec(process.execPath, [cli, '--help']);
  assert.match(stdout, /pagereflex demo/);
  for (const args of [['https://example.org'], ['--driver', 'browser-use'], ['--allow-origin', 'https://example.org'], ['--goal', 'X']]) {
    await assert.rejects(exec(process.execPath, [cli, 'demo', ...args]), /pagereflex demo/);
  }
});
