// Opt-in metered experiment. Run from the repository root. Only generated pages leave this host.
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { createServer } from 'node:http';
import { mkdtemp, rm } from 'node:fs/promises';
import { createInterface } from 'node:readline';
import { resolve } from 'node:path';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StdioClientTransport } from '@modelcontextprotocol/sdk/client/stdio.js';
import { TaskContext } from '../runtime/context.js';

const read = 'pagereflex_read', history = 'pagereflex_history';
// Run the deployment baselines separately to keep the stress-test rotation fixed.
const policies = process.argv.includes('--baseline') ? {
  default48k: {budget: 48000},
  rawDynamic: {stable: false, mask: false, summarize: false, restore: false},
} : {
  full: {}, dynamic: {stable: false}, noPreview: {preview: 16000},
  noMask: {mask: false}, noCheckpoint: {summarize: false},
  rawStable: {mask: false, summarize: false, restore: false},
  noRecovery: {restore: false},
};
const code = (n, seed) => String((n * 743 + seed * 517 + 1371) % 9973).padStart(4, '0');
const server = createServer((req, res) => {
  const n = Number(req.url.slice(1));
  res.setHeader('Content-Type', 'text/html; charset=utf-8');
  res.end('<h1>Record ' + n + '</h1>Label ' + code(n, 1) + ' ' +
    'Stock item. '.repeat(135) + ' Seal ' + code(n, 2) + ' ' + 'Catalog reference. '.repeat(160));
});
const home = await mkdtemp('/tmp/pr-live-');
const client = new Client({name: 'context-live', version: '1'});
const proc = spawn('python', ['-m', 'benchmarks.context_meter'], {stdio: ['pipe', 'pipe', 'inherit']});
const lines = createInterface({input: proc.stdout})[Symbol.asyncIterator]();

async function run(catalog, trace, variant, task) {
  const options = policies[variant];
  const ctx = new TaskContext({callTool: ({arguments: {url}}) => trace.get(url)}, catalog,
    {goal: 'Read record values exactly, including leading zeroes.'}, {budget: 6500, ...options});
  let previous = [], id = 0;
  const authorize = (name, args) => name === history || trace.has(args.url);
  const call = (name, args) => ({output: [{type: 'function_call', name,
    arguments: JSON.stringify(args), call_id: 'c' + (++id)}]});
  const urls = [...trace.keys()];
  for (let i = 1; i <= 9; i++) {
    await ctx.turn({allowed: [read], authorize}, () => call(read, {url: urls[i-1]}));
    if (![1, 2, 9].includes(i)) continue;
    const target = i < 9 || task === 'current' ? i : 3;
    const field = i === 9 && task === 'tail' ? 'Seal' : 'Label';
    const question = 'Give only the four digits of ' + field + ' in record ' + target +
      ' (step ' + target + '). If needed request history for this step.';
    const allowed = i === 2 ? [read, 'pagereflex_open'] : [read];
    if (options.restore !== false) allowed.push(history);
    for (let attempt = 0; attempt <= 1; attempt++) {
      const step = await ctx.turn({allowed, authorize}, async r => {
        const parts = [r.instructions, r.tools, ...r.input].map(x => JSON.stringify(x));
        const reset = !previous.length || !previous.every((x,j) => x === parts[j]);
        const text = [...parts.slice(reset ? 0 : previous.length), JSON.stringify({allowed, question})].join('\n');
        previous = parts;
        proc.stdin.write(JSON.stringify({text, reset}) + '\n');
        const row = await lines.next();
        if (row.done) throw new Error('meter stopped');
        const {answer, ...metrics} = JSON.parse(row.value);
        const recover = !attempt && i === 9 && answer === 'history' && allowed.includes(history);
        console.log(JSON.stringify({task, variant, i, attempt, ...metrics, recover,
          correct: answer.trim() === code(target, field === 'Seal' ? 2 : 1)}));
        return recover ? call(history, {step: target, offset: 0}) : {output: []};
      });
      if (step.done) break;
    }
  }
}

try {
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const origin = 'http://127.0.0.1:' + server.address().port;
  await client.connect(new StdioClientTransport({command: process.execPath,
    args: [resolve('runtime/cli.js'), 'mcp', '--allow-origin', origin],
    env: {...process.env, PAGEREFLEX_HOME: home}}));
  const catalog = (await client.listTools()).tools;
  const trace = new Map();
  for (let i = 1; i <= 9; i++) {
    const url = origin + '/' + i;
    const result = await client.callTool({name: read, arguments: {url}});
    if (result.isError || !JSON.parse(result.content[0].text).text.includes('Seal ' + code(i, 2)))
      throw new Error('bad capture');
    trace.set(url, result);
  }
  const variants = Object.keys(policies);
  for (const [j, task] of ['current', 'past', 'tail'].entries()) {
    for (let k = 0; k < variants.length; k++) {
      await run(catalog, trace, variants[(j * 3 + k) % variants.length], task);
    }
  }
} finally {
  proc.stdin.end();
  await client.close();
  server.close();
  await rm(home, {recursive: true, force: true});
}
