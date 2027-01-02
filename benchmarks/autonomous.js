// Live, metered, local fixtures only. No model-provided URLs, scripts or selectors.
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {mkdtemp, rm} from 'node:fs/promises';
import {createServer} from 'node:http';
import {createInterface} from 'node:readline';
import {resolve} from 'node:path';
import {Client} from '@modelcontextprotocol/sdk/client/index.js';
import {StdioClientTransport} from '@modelcontextprotocol/sdk/client/stdio.js';
import {TaskContext} from '../runtime/context.js';

const open = 'pagereflex_open', act = 'pagereflex_act', history = 'pagereflex_history';
const raw = {restore:false, mask:false, summarize:false};
const variants = {dynamic:{...raw, stable:false}, stable:raw, defaults:{}};
const goal = '按甲站当前已选型号和容量，去乙站查看同款公开价。缺少相同容量就报告缺货。';
const link = (path, name) => '<a href="' + path + '">' + name + '</a> ';

function fixture(seed, kind) {
  const model = seed ? 'Aurora 7 Pro' : 'Aurora 7';
  const spec = seed ? '512 GB' : '256 GB';
  const price = 813 + seed * 84 + (kind === 'tail' ? 46 : 0);
  const pages = new Map([['/', '<h1>乙站</h1>' + link('/p', 'Aurora 7 Pro') +
    link('/s', 'Aurora 7') + link('/mini', 'Aurora 7 Mini')]]);
  const product = seed ? '/p' : '/s';
  const target = kind === 'missing' ? product : product + '/' + spec.split(' ')[0];
  for (const [path, name] of [['/p','Aurora 7 Pro'], ['/s','Aurora 7'], ['/mini','Aurora 7 Mini']]) {
    const sizes = ['128','256','512'].filter(n =>
      !(kind === 'missing' && name === model && n + ' GB' === spec));
    pages.set(path, '<h1>' + name + '</h1>全部在售容量 ' +
      sizes.map(n => link(path + '/' + n, n + ' GB')).join('') + link('/', '返回商城'));
    for (const n of sizes) {
      const url = path + '/' + n;
      const filler = kind === 'tail' ? '环保包装。'.repeat(312) : '';
      pages.set(url, '<h1>' + name + ' ' + n + ' GB</h1>会员价 599 元 ' + filler +
        '公开价 ' + (url === target ? price : 715) + ' 元 ' + link(path, '返回规格'));
    }
  }
  return {source:'<h1>甲站已选</h1>' + model + ' / ' + spec, pages, target,
    evidence:kind === 'missing' ? '全部在售容量' : '公开价 ' + price + ' 元',
    answer:kind === 'missing' ? 'missing' : 'price ' + price};
}

const proc = spawn('python', ['-m','benchmarks.context_meter','--browse'], {stdio:['pipe','pipe','inherit']});
const lines = createInterface({input:proc.stdout})[Symbol.asyncIterator]();
let current;
const sites = [0,1].map(index => createServer((req,res) => {
  const html = index ? current.pages.get(req.url) : current.source;
  res.writeHead(html ? 200 : 404, {'Content-Type':'text/html; charset=utf-8'});
  res.end(html);
}));
for (const server of sites) {
  server.listen(0,'127.0.0.1');
  await once(server,'listening');
}
const [a,b] = sites.map(s => 'http://127.0.0.1:' + s.address().port);
const home = await mkdtemp('/tmp/pr-auto-');
const client = new Client({name:'autonomous',version:'1'});

async function trial(seed, kind, variant) {
  const ctx = await TaskContext.connect(client, {goal}, variants[variant]);
  const started = performance.now(), calls = [], sessions = [], paths = new Map();
  const lengths = new Map();
  let page, prior = [], seen = false, answer, failure = 'limit';
  const command = (name, args) => ({output:[{type:'function_call', name,
    call_id:'call_' + calls.length, arguments:JSON.stringify(args)}]});
  try {
    const source = await ctx.turn({allowed:[open], authorize:(_,args) => args.url === a + '/'},
      () => command(open,{url:a + '/'}));
    if (source.error || !source.data.text.includes('甲站已选')) throw new Error('bad source');
    sessions.push(source.data.session);
    for (let i=0; i<7; i++) {
      const actions = new Map();
      if (!page) actions.set('open B', [open,{url:b + '/'}]);
      else for (const control of page.controls) {
        if (control.role === 'link') actions.set('click ' + control.name,
          [act,{session:page.session,action:'click',name:control.name}]);
      }
      const allowed = [page ? act : open];
      if (variant === 'defaults') allowed.push(history);
      const step = await ctx.turn({allowed, authorize:(name,args) => {
        if (name === history) return paths.has(args.step) && args.offset <= 16000;
        if (name === open) return !page && args.url === b + '/';
        return name === act && args.action === 'click' && args.session === page.session &&
          actions.has('click ' + args.name);
      }}, async r => {
        const parts = [r.instructions, r.tools, ...r.input].map(x => JSON.stringify(x));
        const reset = !prior.length || !prior.every((x,j) => parts[j] === x);
        const menu = [...actions.keys(), 'price <digits>', 'missing'];
        if (allowed.includes(history)) menu.push('history <step> <offset>');
        const text = [...parts.slice(reset ? 0 : prior.length),JSON.stringify({goal,menu})].join('\n');
        prior = parts;
        proc.stdin.write(JSON.stringify({reset,text}) + '\n');
        const line = await lines.next();
        if (line.done) throw new Error('meter stopped');
        const {answer:choice,...usage} = JSON.parse(line.value);
        const lookup = /^history (\d+) (\d+)$/.exec(choice);
        if (lookup && allowed.includes(history) && Number(lookup[2]) <= 16000 &&
            Number(lookup[2]) < lengths.get(Number(lookup[1]))) actions.set(choice,[history,
          {step:Number(lookup[1]),offset:Number(lookup[2])}]);
        const selected = actions.get(choice);
        answer = /^(price \d+|missing)$/.test(choice) ? choice : undefined;
        calls.push({...usage,action:selected ? choice : answer ?? 'invalid'});
        return selected ? command(...selected) : {output:[]};
      });
      if (step.done) {
        failure = !answer ? 'invalid' : !seen ? 'unverified' : answer !== current.answer ? 'wrong' : null;
        break;
      }
      if (step.error) { failure = 'browser'; break; }
      const data = step.data;
      if (!data.historical) {
        page = data;
        if (!sessions.includes(page.session)) sessions.push(page.session);
        paths.set(step.step, page.url);
        if (variant === 'defaults') lengths.set(step.step, data.truncated
          ? ctx.checkpoint().archive.at(-1).raw.length : JSON.stringify(data).length);
      }
      const url = data.historical ? paths.get(data.step) : page.url;
      calls.at(-1).path = new URL(url).pathname;
      if (url === b + current.target && (data.fragment ?? data.text).includes(current.evidence)) seen = true;
    }
  } finally {
    for (const session of sessions) await client.callTool({name:act,arguments:{session,action:'close'}});
  }
  console.log(JSON.stringify({seed,kind,variant,elapsed:Math.round(performance.now()-started),
    seen,failure,calls}));
}

try {
  await client.connect(new StdioClientTransport({command:process.execPath,
    args:[resolve('runtime/cli.js'),'mcp','--allow-origin',a,'--allow-origin',b],
    env:{...process.env,PAGEREFLEX_HOME:home,PAGEREFLEX_MEMORY:'off'}}));
  const names = Object.keys(variants);
  for (let j=0; j<6; j++) {
    const seed = Math.floor(j/3), kind = ['match','missing','tail'][j%3];
    current = fixture(seed,kind);
    for (let k=0; k<3; k++) await trial(seed,kind,names[(j+k+seed)%3]);
  }
} finally {
  proc.stdin.end();
  await client.close();
  for (const server of sites) server.close();
  await rm(home,{recursive:true,force:true});
}
