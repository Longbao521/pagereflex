import test from 'node:test';
import assert from 'node:assert/strict';
import { TaskContext } from '../../runtime/context.js';

const read = 'pagereflex_read', history = 'pagereflex_history';
const url = 'https://example.org/';
const policy = {allowed: [read, history], authorize: () => true};
const call = (name = read, args = {url}) => ({output: [
  {type: 'function_call', call_id: 'c1', name, arguments: JSON.stringify(args)},
]});
const text = '报价'.repeat(2000) + 'END';
function context(options, run = () => ({content: [{text: JSON.stringify({text})}]})) {
  return new TaskContext({callTool: run}, [{name: read, inputSchema: {type: 'object'}}],
    {goal: 'compare', constraints: ['no purchase']}, options);
}

test('stable tools, append-only inputs, no mutation by transport, usage passthrough', async () => {
  const ctx = context();
  let first;
  await ctx.turn(policy, r => { first = structuredClone(r); r.tools.pop(); return call(); });
  const last = await ctx.turn({...policy, allowed: []}, r => {
    assert.deepEqual(first.tools, r.tools);
    assert.deepEqual(r.input.slice(0, first.input.length), first.input);
    assert.equal(r.tool_choice, 'none');
    assert.equal(r.input.length, 3);
    return {output: [], usage: {input_tokens: 321}};
  });
  assert.equal(last.usage.input_tokens, 321);
});

test('masking then checkpoint keeps task and latest pair, archive pages are exact and isolated', async () => {
  const ctx = context({budget: 2500});
  for (let i = 0; i < 6; i++) {
    const res = await ctx.turn({...policy, plan: {next: 'review'}}, r => {
      if (i === 2) assert.equal(JSON.parse(r.input[2].output).recoverable, true);
      return call();
    });
    assert.equal(res.data.truncated, true);
  }
  let offset = 0, raw = '';
  do {
    const {data} = await ctx.turn(policy, r => {
      assert.match(r.input[0].content, /no purchase/);
      assert.match(r.input[1].content, /review/);
      assert.equal(r.input.filter(x => x.type).at(-2).type, 'function_call');
      return call(history, {step: 1, offset});
    });
    raw += data.fragment;
    offset = data.next;
  } while (offset !== null);
  assert.equal(JSON.parse(raw).text, text);
  await assert.rejects(context().turn(policy, () => call(history, {step: 1, offset: 0})), /Unknown history/);
});

test('invalid, parallel, denied and out-of-phase calls never reach MCP', async () => {
  let count = 0;
  const ctx = context({}, () => { count++; });
  await assert.rejects(ctx.turn({...policy, allowed: [history]}, () => call()), /Disallowed/);
  await assert.rejects(ctx.turn({...policy, authorize: () => false}, () => call()), /Unauthorized/);
  await assert.rejects(ctx.turn(policy, () => call(read, {})), /url/);
  await assert.rejects(ctx.turn(policy, () => ({output: [...call().output, ...call().output]})), /Disallowed/);
  assert.equal(count, 0);
});

test('trusted restart keeps historical evidence and plan without resuming live controls', async () => {
  const ctx = context();
  await ctx.turn({...policy, plan: {next: 'check price'}}, () => call());
  const saved = JSON.parse(JSON.stringify(ctx.checkpoint()));
  const resumed = await TaskContext.resume({listTools: () => ({tools: []})}, saved);
  const {data} = await resumed.turn({...policy, allowed: [history]}, r => {
    assert.match(r.input[1].content, /check price/);
    assert.match(r.input[1].content, /Reopen/);
    return call(history, {step: 1, offset: 0});
  });
  assert.match(data.fragment, /报价/);
});

test('retains failure steps and rejects re-entry while a request is pending', async () => {
  const ctx = context({budget: 1}, () => ({isError: true, content: [{text: 'unavailable'}]}));
  await ctx.turn(policy, async () => {
    await assert.rejects(ctx.turn(policy, () => call()), /Concurrent/);
    return call();
  });
  await ctx.turn(policy, () => call());
  await ctx.turn(policy, r => {
    assert.deepEqual(JSON.parse(r.input[1].content).failures, [1]);
    assert.equal(JSON.parse(r.input.at(-1).output).error, true);
    return {output: []};
  });
});
