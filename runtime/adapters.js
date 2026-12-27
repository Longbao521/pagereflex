import { execFile } from 'node:child_process';
import { accessSync, constants, readFileSync, statSync, writeFileSync } from 'node:fs';
import { delimiter, isAbsolute, join } from 'node:path';
import { randomBytes } from 'node:crypto';
import { setTimeout as delay } from 'node:timers/promises';
import { Failure } from './core.js';

export const drivers = ['cdp', 'agent-browser', 'browser-use'];

export function executable(file) {
  if (!file || !isAbsolute(file)) return false;
  try {
    accessSync(file, constants.X_OK);
    return statSync(file).isFile();
  } catch {
    return false;
  }
}

export function adapter(name) {
  if (name === 'cdp') return null;
  if (!drivers.includes(name)) throw new Failure('Unknown driver');
  const file = process.env.PATH?.split(delimiter).filter(isAbsolute)
    .map(dir => join(dir, name)).find(executable);
  if (!file) throw new Failure(name + ' executable not found. Install it or use --driver cdp.');
  return file;
}

async function debugPort(profile) {
  for (let i = 0; i < 100; i++) {
    try {
      const port = readFileSync(join(profile, 'DevToolsActivePort'), 'utf8').split('\n')[0];
      if (/^[1-9]\d{0,4}$/.test(port) && Number(port) <= 65535) return port;
    } catch (error) {
      if (error.code !== 'ENOENT') throw error;
    }
    await delay(50);
  }
  throw new Failure('No local Chrome debugging port');
}

// Run only the selected CLI, in its own home, with no model keys or personal profile.
export async function withAdapter(name, file, home, profile, url, run) {
  const port = await debugPort(profile);
  const env = {HOME: home, PATH: process.env.PATH, LANG: 'en_US.UTF-8'};
  function invoke(args, input = '') {
    return new Promise((resolve, reject) => {
      const child = execFile(file, args, {cwd: home, env, timeout: 30000}, (error, output) => {
        if (error) reject(new Failure(name + ' command failed. Check the installed CLI version.'));
        else resolve(output);
      });
      child.stdin.on('error', () => {});
      child.stdin.end(input);
    });
  }
  if (name === 'agent-browser') {
    const session = 'pr' + randomBytes(6).toString('hex');
    Object.assign(env, {AGENT_BROWSER_CONFIG: join(home, 'config.json'),
      AGENT_BROWSER_SOCKET_DIR: home, AGENT_BROWSER_IDLE_TIMEOUT_MS: '60000'});
    writeFileSync(env.AGENT_BROWSER_CONFIG, '{}');
    async function command(...args) {
      const output = await invoke(['--session', session, '--json', ...args]);
      if (JSON.parse(output).success !== true) throw new Failure('agent-browser rejected command');
    }
    try {
      await command('connect', port);
      await command('open', url);
      return await run();
    } finally {
      await command('close').catch(() => {});
    }
  }

  Object.assign(env, {BH_HOME: join(home, 'bh'), BU_CDP_URL: 'http://127.0.0.1:' + port,
    ANONYMIZED_TELEMETRY: 'false', BROWSER_USE_NO_UPDATE_CHECK: '1',
    BH_UPDATE_CHECK: '0', BH_TAB_MARKER: '0', PYTHONDONTWRITEBYTECODE: '1'});
  // Browser Use 1.x accepts Python over stdin. Pass the URL only as data.
  env.PAGEREFLEX_ENTRY = url;
  try {
    const output = await invoke([], 'import os\nnew_tab()\ngoto_url(os.environ["PAGEREFLEX_ENTRY"])\nprint("PR_OPENED")\n');
    if (!output.includes('PR_OPENED')) throw new Failure('Browser Use did not acknowledge navigation');
    return await run();
  } finally {
    await invoke(['--reload']).catch(() => {});
  }
}
