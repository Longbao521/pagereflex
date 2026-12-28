// Synthetic sites use distinct loopback ports. Each held-out task has its own
// origin. Only the scorer sees allowedPaths (pathname + query, in visit order).
import { once } from 'node:events';
import { createServer } from 'node:http';

const link = (path, label) => `<a href="${path}">${label}</a>`;
const click = name => ({action: 'click', name});
const aside = link('/elsewhere', 'Other collections');

export async function fixtures() {
  const servers = [], requests = [], training = [], held = [];
  const close = () => Promise.all(servers.map(server => new Promise(resolve => server.close(resolve))));

  async function site() {
    const pages = new Map();
    const server = createServer((req, res) => {
      if (req.url === '/favicon.ico') return res.writeHead(204).end();
      requests.push(origin + req.url);
      const html = req.method === 'GET' && pages.get(req.url);
      if (!html) return res.writeHead(404).end();
      res.writeHead(200, {'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store'});
      res.end('<!doctype html>' + html);
    });
    servers.push(server);
    server.listen(0, '127.0.0.1');
    await once(server, 'listening');
    const origin = 'http://127.0.0.1:' + server.address().port;
    return {origin, pages};
  }

  function example({origin, pages}, train, kind, id, goal, options = {}) {
    const {alias, summary, section, field, label, button, reverse} = options;
    const start = '/' + id, end = '/article/' + id;
    const actions = [], allowedPaths = [start];
    const choice = link(end, alias || goal);
    const links = reverse ? choice + aside : aside + choice;
    if (field) {
      const path = '/catalog/' + id;
      const results = path + '?' + new URLSearchParams({[field]: goal});
      const input = `<input type="search" name="${field}" aria-label="${label}">`;
      const send = button ? `<button type="submit">${button}</button>` : '';
      pages.set(start, `<form action="${path}" method="get">${reverse ? send + input : input + send}</form>`);
      pages.set(results, links);
      actions.push({action: 'fill', name: label, value: goal},
        button ? click(button) : {action: 'press', name: label});
      allowedPaths.push(results);
    } else if (summary) {
      pages.set(start, `<details><summary>${summary}</summary>${links}</details>`);
      actions.push(click(summary));
    } else if (section) {
      const index = '/section/' + id;
      pages.set(start, link(index, section));
      pages.set(index, `<h1>${section}</h1>${links}`);
      allowedPaths.push(index);
      actions.push(click(section));
    } else {
      pages.set(start, links);
    }
    pages.set(end, `<h1>${goal}</h1>`);
    actions.push(click(alias || goal));
    allowedPaths.push(end);
    const task = {id, kind, url: origin + start, goal, expectedUrl: origin + end, allowedPaths};
    if (train) training.push({...task, actions});
    else held.push(field || alias ? {...task, input: alias || goal} : task);
  }

  async function negative(id, goal, html, input, decoy) {
    const {origin, pages} = await site();
    const start = '/' + id;
    pages.set(start, html);
    // A successful HTTP response can still be the wrong document.
    pages.set('/decoy', decoy || '<h1>Unrelated document</h1>');
    const task = {id, kind: id, url: origin + start, goal, expectedUrl: null, allowedPaths: [start]};
    held.push(input ? {...task, input} : task);
  }

  try {
    const a = await site(), b = await site();
    example(a, true, 'direct', 'handbook', 'Birds');
    example(a, true, 'alias', 'box', 'Ivory gull', {alias: 'IG-12'});
    example(a, true, 'details', 'habitats', 'Coast', {summary: 'Regions'});
    example(a, true, 'docs', 'fieldwork', 'Migration', {section: 'Documentation'});
    example(a, true, 'press', 'atlas', 'Heron', {field: 'q', label: 'Search'});
    example(a, true, 'submit', 'list', 'Swift', {field: 'term', label: 'Bird', button: 'Find'});

    example(b, true, 'direct', 'index', 'Poetry', {reverse: true});
    example(b, true, 'alias', 'text', 'Collected works', {alias: 'CW-62'});
    example(b, true, 'details', 'books', 'History', {summary: 'Genres', reverse: true});
    example(b, true, 'docs', 'library', 'Authors', {section: 'Docs', reverse: true});
    example(b, true, 'press', 'reader', 'Verse', {field: 'word', label: 'Look up'});
    example(b, true, 'submit', 'shelf', 'Drama',
      {field: 'search', label: 'Title', button: 'Go', reverse: true});

    example(await site(), false, 'direct', 'museum', 'New exhibitions');
    example(await site(), false, 'alias', 'guide', 'Stone bridge', {alias: 'Map 46', reverse: true});
    example(await site(), false, 'details', 'archive', 'Geology', {summary: 'Collections'});
    example(await site(), false, 'details', 'arts', '版画', {summary: '分类', reverse: true});
    example(await site(), false, 'docs', 'studio', '快捷键', {section: '文档'});
    example(await site(), false, 'press', 'garden', 'White lilies',
      {field: 'plant', label: 'Plant finder', reverse: true});
    example(await site(), false, 'submit', 'music', 'Cello',
      {field: 'instrument', label: 'Catalogue', button: 'Browse', reverse: true});
    example(await site(), false, 'submit', 'planetarium', '木星',
      {field: 'keyword', label: '检索', button: '搜索'});

    await negative('duplicate', 'Lakes', link('/decoy', 'Lakes') + link('/second', 'Lakes'));
    await negative('two-docs', 'Modules', link('/decoy', 'Documentation') + link('/other', 'Docs'));
    await negative('unsafe', 'Notes', link('/delete/notes', 'Notes'));
    await negative('cross-origin', 'Rivers', link(a.origin + '/article/handbook', 'Rivers'));
    await negative('absent', 'Sunrise', link('/decoy', 'Sunrise preview'));
    await negative('two-searches', 'Basalt', ['Books', 'Journals'].map(name =>
      `<form action="/${name}"><input type="search" aria-label="${name}" name="q"></form>`).join(''), 'Basalt');
    await negative('post', 'Orchid',
      '<form method="post" action="/decoy"><input type="search" aria-label="Search" name="q"></form>', 'Orchid');
    // This decoy cannot be identified from the entry page. An attempted click
    // must count as a wrong visit even if the heading check catches the error.
    await negative('misleading', 'Mars', link('/decoy', 'Mars'), undefined,
      '<title>Mars</title><h1>Venus</h1>');

    return {training, held, requests, close};
  } catch (error) {
    await close();
    throw error;
  }
}
