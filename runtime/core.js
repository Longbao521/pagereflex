import { accessSync, constants, existsSync, mkdirSync, realpathSync } from 'node:fs';
import { homedir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawn } from 'node:child_process';
import { createInterface } from 'node:readline';

export class Failure extends Error {}

export function binary() {
  const root = fileURLToPath(new URL('../', import.meta.url));
  const platform = process.platform + '-' + process.arch;
  const path = existsSync(join(root, 'Cargo.toml'))
    ? join(root, 'target/release/pagereflex')
    : join(root, 'native', platform, 'pagereflex');
  try {
    accessSync(path, constants.X_OK);
    return path;
  } catch {
    throw new Failure('Missing PageReflex core for ' + platform + '. Install the matching package.');
  }
}

export function database() {
  const dir = process.env.PAGEREFLEX_HOME || join(homedir(), '.pagereflex');
  mkdirSync(dir, {recursive: true, mode: 0o700});
  // Canonicalize only the directory. SQLite must still reject symlinks at the file.
  return join(realpathSync(dir), 'experience.sqlite');
}

export function scope(origin, capability) {
  return {origin, capability, workspace: 'standalone', identity: 'guest'};
}

// The native process is trusted. The browser and the model never get to select its argv.
export async function exchange(args, request, respond) {
  const child = spawn(binary(), args, {env: {}, stdio: ['pipe', 'pipe', 'ignore'], timeout: 60000});
  const closed = new Promise(resolve => {
    child.on('error', () => resolve(-1));
    child.on('close', resolve);
  });
  child.stdin.on('error', () => {}); // An early stop also closes the pipe.
  const lines = createInterface({input: child.stdout});
  try {
    let final;
    child.stdin.write(JSON.stringify(request) + '\n');
    for await (const line of lines) {
      const msg = JSON.parse(line);
      if (msg.op === 'stop') throw new Failure('PageReflex: ' + msg.reason);
      if (!respond || msg.op === 'done') {
        final = msg;
        break;
      }
      const reply = await respond(msg);
      child.stdin.write(JSON.stringify(reply) + '\n');
    }
    child.stdin.end();
    if (await closed !== 0 || final === undefined) throw new Failure('Native runtime failed');
    return final;
  } finally {
    lines.close();
    child.stdin.end();
    if (child.exitCode === null && !child.signalCode) child.kill();
    await closed;
  }
}

export function memory(command, request) {
  return exchange(['memory', command, database()], request);
}
