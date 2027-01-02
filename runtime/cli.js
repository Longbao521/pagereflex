#!/usr/bin/env node
import { parseArgs } from 'node:util';
import { drivers, adapter } from './adapters.js';
import { findChrome, originOf } from './browser.js';
import { binary, Failure } from './core.js';
import { createInterface } from 'node:readline';
import { Sessions } from './journey.js';
import { Paths } from './paths.js';
import { actionSchema, message, tools } from './tools.js';
import pkg from '../package.json' with {type: 'json'};

const usage = `PageReflex ${pkg.version}
  pagereflex demo   (local sites, temporary memory, no model key)
  pagereflex demo ruby | go   (live docs via MCP, temporary memory, no model key)
  pagereflex doctor
  pagereflex browse URL [--goal HEADING] [--input VALUE]   (JSON lines over stdin)
  pagereflex read URL [--goal HEADING [--input VALUE] | --subject HEADING]
  pagereflex paths ORIGIN [--forget]
  pagereflex quote ORIGIN --model MODEL --spec SPEC
  pagereflex wiki ORIGIN [--capability navigation|public-discovery|public-quote]
  pagereflex mcp --allow-origin ORIGIN [--allow-origin ORIGIN ...]
Browser: --driver cdp (default), agent-browser or browser-use.
Use PAGEREFLEX_CHROMIUM for a custom executable and PAGEREFLEX_HOME for memory.
PAGEREFLEX_TRANSFER=shared (default), site or off. PAGEREFLEX_MEMORY=off disables all navigation memory.`;

async function browse(args, config) {
  const lines = createInterface({input: process.stdin, crlfDelay: Infinity});
  // Start reading before the browser launches, including for piped action lists.
  const actions = lines[Symbol.asyncIterator]();
  try {
    const first = await tools.open.run(args, config);
    console.log(JSON.stringify(first));
    for await (const line of actions) {
      if (!line.trim()) continue;
      const parsed = actionSchema.safeParse(JSON.parse(line));
      if (!parsed.success) throw new Failure('Invalid browser action');
      const result = await config.sessions.act({session: first.session, ...parsed.data});
      console.log(JSON.stringify(result));
      if (result.status === 'closed') break;
    }
  } finally {
    lines.close();
    await config.sessions.shutdown();
  }
}

async function serve(config) {
  const {McpServer} = await import('@modelcontextprotocol/sdk/server/mcp.js');
  const {StdioServerTransport} = await import('@modelcontextprotocol/sdk/server/stdio.js');
  const server = new McpServer({name: pkg.name, version: pkg.version});
  for (const [name, tool] of Object.entries(tools)) {
    server.registerTool('pagereflex_' + name, {
      description: tool.description, inputSchema: tool.schema,
    }, async args => {
      try {
        const data = await tool.run(args, config);
        return {content: [{type: 'text', text: JSON.stringify(data)}]};
      } catch (error) {
        return {isError: true, content: [{type: 'text', text: message(error)}]};
      }
    });
  }
  process.stdin.once('end', () => config.sessions.shutdown());
  await server.connect(new StdioServerTransport());
}

async function main() {
  const {positionals, values} = parseArgs({
    allowPositionals: true,
    options: {
      driver: {type: 'string', default: 'cdp'},
      'allow-origin': {type: 'string', multiple: true},
      goal: {type: 'string'}, input: {type: 'string'}, forget: {type: 'boolean'},
      subject: {type: 'string'}, model: {type: 'string'}, spec: {type: 'string'},
      capability: {type: 'string'}, help: {type: 'boolean', short: 'h'},
      version: {type: 'boolean', short: 'v'},
    },
  });
  const [command, target] = positionals;
  const {driver, 'allow-origin': origins, help, version, ...args} = values;
  if (version) return console.log(pkg.version);
  if (help || !command) return console.log(usage);
  if (!drivers.includes(driver)) throw new Failure('Unknown driver: ' + drivers.join(', '));
  if (command === 'demo') {
    if (positionals.length > 2 || driver !== 'cdp' || origins || Object.keys(args).length)
      throw new Failure(usage);
    if (target !== undefined) {
      const {liveDemo} = await import('./live-demo.js');
      return liveDemo(target);
    }
    const {demo} = await import('./demo.js');
    return demo();
  }
  const core = binary();
  const config = {driver, sessions: new Sessions(), allowed: origins && new Set(origins.map(originOf))};
  if (command === 'mcp' || command === 'doctor') {
    if (positionals.length !== 1 || Object.keys(args).length) throw new Failure(usage);
    if (command === 'doctor') {
      console.log(JSON.stringify({version: pkg.version, core, driver, adapter: adapter(driver),
        chromium: findChrome() || (process.env.PAGEREFLEX_OFFLINE === '1' ? 'missing' : 'install on first visit')}));
      return;
    }
    if (!config.allowed?.size) throw new Failure('MCP requires at least one host --allow-origin');
    return serve(config);
  }
  if (positionals.length !== 2) throw new Failure(usage);
  if (command === 'paths') {
    const origin = originOf(target);
    if (config.allowed && !config.allowed.has(origin)) throw new Failure('Origin not allowed');
    if (Object.keys(args).some(k => k !== 'forget')) throw new Failure(usage);
    const paths = new Paths(origin);
    try { console.log(JSON.stringify(paths.inspect(args.forget))); }
    finally { paths.close(); }
    return;
  }
  if (command === 'browse') {
    const parsed = tools.open.schema.safeParse({url: target, ...args});
    if (!parsed.success) throw new Failure(usage);
    return browse(parsed.data, config);
  }
  if (!['read', 'wiki', 'quote'].includes(command)) throw new Failure(usage);
  const tool = tools[command];
  const parsed = tool.schema.safeParse({[command === 'read' ? 'url' : 'origin']: target, ...args});
  if (!parsed.success) throw new Failure(usage);
  console.log(JSON.stringify(await tool.run(parsed.data, config)));
}

main().catch(error => {
  console.error(error.code?.startsWith('ERR_PARSE_ARGS') ? usage : message(error));
  process.exitCode = 1;
});
