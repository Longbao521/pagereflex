import { mkdtemp, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StdioClientTransport } from '@modelcontextprotocol/sdk/client/stdio.js';
import pkg from '../package.json' with {type: 'json'};
import { Failure } from './core.js';

// A user chooses a preset, never a URL, executable or extra browser permissions.
const sites = {
  ruby: {
    id: 'ruby', url: 'https://www.ruby-lang.org/en/', goal: 'To Ruby From Python',
    names: ['Docs', 'To Ruby From Python'],
    expected: 'https://www.ruby-lang.org/en/documentation/ruby-from-other-languages/to-ruby-from-python/',
  },
  go: {
    id: 'go', url: 'https://go.dev/doc/', goal: 'Writing Web Applications',
    names: ['Writing Web Applications'], expected: 'https://go.dev/doc/articles/wiki/',
  },
};

const script = fileURLToPath(new URL('./cli.js', import.meta.url));

async function visit({url, goal, names, expected}, phase, home, cli) {
  const memory = phase !== 'control';
  const env = {PATH: process.env.PATH, PAGEREFLEX_HOME: home, PAGEREFLEX_WORKSPACE: 'demo',
    PAGEREFLEX_TRANSFER: 'off', PAGEREFLEX_MEMORY: memory ? 'on' : 'off'};
  for (const key of ['PAGEREFLEX_CHROMIUM', 'PAGEREFLEX_OFFLINE', 'PAGEREFLEX_PROXY']) {
    if (process.env[key]) env[key] = process.env[key];
  }
  const client = new Client({name: 'pagereflex-demo', version: pkg.version});
  const calls = [];
  async function call(name, args) {
    const response = await client.callTool({name: 'pagereflex_' + name, arguments: args},
      undefined, {timeout: 360000}); // Chromium can take five minutes to install on first use.
    const text = response.content[0].text;
    if (response.isError) throw new Failure(text);
    const {status, layer, hits, url: address, headings, session} = JSON.parse(text);
    calls.push({name, status, layer, hits, address, bytes: Buffer.byteLength(text)});
    return {status, layer, hits, address, headings, session};
  }
  try {
    await client.connect(new StdioClientTransport({command: process.execPath,
      args: [cli, 'mcp', '--allow-origin', new URL(url).origin], cwd: home, env}));
    let page = await call('open', {url, goal});
    if (phase === 'revisit') {
      if (page.status !== 'reused' || page.layer !== 'page' || page.hits !== names.length)
        throw new Failure('The saved route could not be verified');
    } else {
      if (page.status !== 'miss') throw new Failure('Expected an unfamiliar route');
      const {session} = page;
      for (const name of names) page = await call('act', {session, action: 'click', name});
      if (page.status !== (memory ? 'learned' : 'observed'))
        throw new Failure('Unexpected learning state');
    }
    if (page.address !== expected || page.headings.filter(h => h === goal).length !== 1)
      throw new Failure('The destination URL or heading changed');
    return {phase, memory, count: calls.length, calls,
      textBytes: calls.reduce((n, item) => n + item.bytes, 0)};
  } finally {
    await client.close();
  }
}

// Each visit starts a new MCP server and browser. Only the temporary database is shared.
export async function runSiteDemo(site, cli = script, report = () => {}) {
  const home = await mkdtemp(join(tmpdir(), 'pr-live-'));
  const trials = [];
  try {
    for (const phase of ['learn', 'revisit', 'control']) {
      const result = await visit(site, phase, home, cli);
      trials.push(result);
      report(result);
    }
    return {site: site.id, version: pkg.version, url: site.url, goal: site.goal,
      scriptedLinkNames: site.names, expected: site.expected, trials};
  } finally {
    await rm(home, {recursive: true, force: true, maxRetries: 3});
  }
}

export async function liveDemo(id) {
  if (!Object.hasOwn(sites, id)) throw new Failure('Choose pagereflex demo ruby or pagereflex demo go');
  const site = sites[id];
  console.log('PageReflex   /   live website   /   temporary memory   /   no model calls');
  console.log('%s  →  %s\n', site.url, site.names.join(' → '));
  const labels = {learn: '1   First visit', revisit: '2   Return visit', control: '3   Memory off'};
  try {
    const result = await runSiteDemo(site, script, ({phase, count, calls}) => {
      console.log('%s  ·  %d MCP %s  ·  %s', labels[phase], count, count === 1 ? 'call' : 'calls',
        calls.map(c => c.status).join(' → '));
    });
    const [, revisit, control] = result.trials;
    console.log('\nVerified  %s', result.expected);
    const steps = revisit.calls[0].hits;
    console.log('MCP tool calls: %d → %d  ·  %d verified browser %s on return',
      control.count, revisit.count, steps, steps === 1 ? 'step' : 'steps');
  } catch (e) {
    const reason = e instanceof Failure ? e.message : 'MCP session failed';
    throw new Failure(reason + '. Check connectivity, Chrome and the live site. Try pagereflex demo for local sites.');
  }
}
