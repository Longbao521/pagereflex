import { once } from 'node:events';
import { mkdtemp, rm } from 'node:fs/promises';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { guideServer } from '../examples/guide.js';
import { Failure } from './core.js';
import { readPage, Sessions } from './journey.js';

// Keep all three origins alive so each has a distinct port. The two other
// sites use different paths, intermediate headings and destination labels.
function library(section, index, article, goal) {
  const pages = new Map([
    ['/', `<h1>Library</h1><a href="${index}">${section}</a>`],
    [index, `<h1>${section}</h1><a href="${article}">${goal}</a>`],
    [article, `<h1>${goal}</h1>`],
  ]);
  return createServer((req, res) => {
    if (req.method !== 'GET' || !pages.has(req.url)) return res.writeHead(404).end();
    res.writeHead(200, {'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store'});
    res.end('<!doctype html><main>' + pages.get(req.url) + '</main>');
  });
}

async function start(server) {
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const origin = 'http://127.0.0.1:' + server.address().port;
  return {url: origin + '/', config: {driver: 'cdp', allowed: new Set([origin])}};
}

async function teach({url, config}, section, goal) {
  const sessions = new Sessions();
  try {
    const {session} = await sessions.open({url}, config);
    await sessions.act({session, action: 'click', name: section});
    const result = await sessions.act({session, action: 'click', name: goal});
    if (result.status !== 'learned' || !result.headings.includes(goal))
      throw new Failure('Demo could not learn ' + goal);
    return result;
  } finally {
    await sessions.shutdown();
  }
}

async function reuse({url, config}, goal, layer) {
  const result = await readPage({url, goal}, config);
  if (result.status !== 'reused' || result.layer !== layer || result.hits !== 2 ||
      !result.headings.includes(goal))
    throw new Failure('Demo could not verify ' + goal);
  return result;
}

function liveVisit(page, number) {
  const counter = page.text.match(/Live visit #\d+/)?.[0];
  if (counter !== 'Live visit #' + number) throw new Failure('Demo expected fresh content');
  return counter;
}

export async function demo() {
  const servers = [guideServer(), library('Guides', '/topics', '/config', 'Configuration'),
    library('Guide', '/manual', '/keys', 'Shortcuts')];
  const home = await mkdtemp(join(tmpdir(), 'pr-demo-'));
  const env = process.env;
  try {
    // Only this CLI invocation uses these settings. Ignore any existing
    // workspace, profile or proxy and never touch the user's path database.
    process.env = {...env, PAGEREFLEX_HOME: home, PAGEREFLEX_WORKSPACE: 'demo',
      PAGEREFLEX_MEMORY: 'on', PAGEREFLEX_TRANSFER: 'shared', PAGEREFLEX_PROXY: ''};
    console.log('PageReflex   /   3 local sites   /   temporary memory   /   no model calls\n');
    const a = await start(servers[0]);
    const b = await start(servers[1]);
    const c = await start(servers[2]);

    console.log('1   Site A    Guide → Installation');
    const first = await teach(a, 'Guide', 'Installation');
    console.log('    %s   ·   %s\n', first.status, liveVisit(first, 1));

    console.log('2   Site A    Fresh session, goal only → Installation');
    const again = await reuse(a, 'Installation', 'page');
    console.log('    %s   ·   %s   ·   layer: %s   ·   %d verified steps\n',
      again.status, liveVisit(again, 2), again.layer, again.hits);

    console.log('3   Site B    Guides → Configuration');
    const second = await teach(b, 'Guides', 'Configuration');
    console.log('    %s   ·   two sites now support the same method\n', second.status);

    console.log('4   Site C    First visit, goal only → Shortcuts');
    const fresh = await reuse(c, 'Shortcuts', 'shared');
    console.log('    Guide → %s   ·   layer: %s   ·   %d verified steps',
      fresh.headings[0], fresh.layer, fresh.hits);
  } finally {
    process.env = env;
    await Promise.all(servers.map(server => new Promise(resolve => server.close(resolve))));
    await rm(home, {recursive: true, force: true, maxRetries: 3});
  }
}
