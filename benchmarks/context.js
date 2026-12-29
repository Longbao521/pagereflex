// Capture once on Chromium, then replay identical calls and MCP outputs across policies.
import assert from 'node:assert/strict';
import { once } from 'node:events';
import { mkdtemp, rm } from 'node:fs/promises';
import { createServer } from 'node:http';
import { resolve } from 'node:path';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StdioClientTransport } from '@modelcontextprotocol/sdk/client/stdio.js';
import { TaskContext } from '../runtime/context.js';

const open = 'pagereflex_open', act = 'pagereflex_act', history = 'pagereflex_history';
const variants = {
  raw: {stable: false, restore: false, mask: false, summarize: false},
  rawStable: {restore: false, mask: false, summarize: false},
  full: {}, noPreview: {preview: 16000}, dynamic: {stable: false}, noPreviewOrRecovery: {restore: false},
  noMask: {mask: false}, noCheckpoint: {summarize: false},
};
const task = {goal: 'Read the reference code', constraints: ['guest only']};
const marker = 'REFERENCE-417';
const home = await mkdtemp('/tmp/pr-context-');
const server = createServer((req, res) => {
  res.setHeader('Content-Type', 'text/html; charset=utf-8');
  res.end('<h1>Manual</h1><p>' + 'Page content. '.repeat(Number(req.url.slice(1))) + marker + '</p>');
});
server.listen(0, '127.0.0.1');
await once(server, 'listening');
const origin = 'http://127.0.0.1:' + server.address().port;
const client = new Client({name: 'context', version: '1'});
const rows = [];

async function capture(length) {
  const trace = [];
  let session;
  for (let i = 0; i < 24; i++) {
    const name = i ? act : open;
    const args = i ? {session, action: 'snapshot'} : {url: origin + '/' + length};
    const result = await client.callTool({name, arguments: args});
    assert.ok(!result.isError, result.content[0].text);
    const data = JSON.parse(result.content[0].text);
    assert.ok(data.text.includes(marker));
    session = data.session;
    trace.push({name, args, result});
  }
  await client.callTool({name: act, arguments: {session, action: 'close'}});
  return trace;
}

async function replay(catalog, trace, options) {
  let index = 0, chars = 0, shared = 0, previous = '', checkpoints = 0, through = 0;
  const ctx = new TaskContext({callTool(call) {
    const {name, args, result} = trace[index++];
    assert.deepEqual(call, {name, arguments: args});
    return result;
  }}, catalog, task, {budget: 7500, ...options});
  const policy = {authorize: () => true, plan: {next: 'verify code'}};
  const invoke = (name, args, id) => ({output: [{type: 'function_call',
    name, arguments: JSON.stringify(args), call_id: 'call_' + id}]});
  function measure({instructions, tools, input}) {
    const current = JSON.stringify([instructions, tools, ...input]);
    let n = 0;
    while (n < current.length && current[n] === previous[n]) n++;
    shared += n;
    chars += current.length;
    previous = current;
    const end = input[1]?.role === 'user' && JSON.parse(input[1].content).through;
    if (end && end !== through) { checkpoints++; through = end; }
  }
  for (const [i, {name, args}] of trace.entries()) {
    const allowed = i % 2 ? [act, open] : [name];
    if (options.restore !== false) allowed.push(history);
    await ctx.turn({...policy, allowed}, r => {
      measure(r);
      return invoke(name, args, i);
    });
  }
  // Probe step 1 specifically. Do not credit a repeated marker in a later snapshot.
  let visible = false;
  await ctx.turn({...policy, allowed: [act]}, r => {
    measure(r);
    visible = r.input.some(x => x.type === 'function_call_output'
      && x.call_id === 'call_0' && x.output.includes(marker));
    return {output: []};
  });
  const base = chars, fresh = chars - shared;
  let pages = 0, raw = '', offset = 0;
  if (!visible && options.restore !== false) {
    do {
      const {data} = await ctx.turn({...policy, allowed: [history]}, r => {
        measure(r);
        return invoke(history, {step: 1, offset}, 'history_' + pages++);
      });
      raw += data.fragment;
      offset = data.next;
    } while (offset !== null);
    assert.deepEqual(JSON.parse(raw), JSON.parse(trace[0].result.content[0].text));
    await ctx.turn({...policy, allowed: [history]}, r => { measure(r); return {output: []}; });
  }
  return {base, fresh, checkpoints, visible, recovered: visible || pages > 0, pages, extra: chars - base};
}

try {
  await client.connect(new StdioClientTransport({command: process.execPath,
    args: [process.env.PAGEREFLEX_CLI || resolve('runtime/cli.js'), 'mcp', '--allow-origin', origin],
    env: {...process.env, PAGEREFLEX_HOME: home}}));
  const catalog = (await client.listTools()).tools;
  const live = await TaskContext.connect(client, task);
  const check = await live.turn({allowed: ['pagereflex_read'], authorize: () => true},
    () => ({output: [{type: 'function_call', name: 'pagereflex_read', call_id: 'live',
      arguments: JSON.stringify({url: origin + '/300'})}]}));
  assert.equal(check.data.truncated, true);
  for (const length of [20, 300, 1000]) {
    const trace = await capture(length);
    for (const [variant, options] of Object.entries(variants)) {
      rows.push({length, variant, ...await replay(catalog, trace, options)});
    }
  }
  console.table(rows);
} finally {
  await client.close();
  server.close();
  await rm(home, {recursive: true, force: true});
}
