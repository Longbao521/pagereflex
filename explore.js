'use strict';
(() => {
  const $ = selector => document.querySelector(selector);
  const $$ = selector => [...document.querySelectorAll(selector)];
  const zh = document.documentElement.lang === 'zh-CN';
  const t = (en, cn) => zh ? cn : en;
  const rows = window.PAGE_TRIALS;
  const names = {
    bu: 'Browser Use CLI',
    ab: 'agent-browser',
    pr: 'agent-browser + PageReflex',
    direct: t('PageReflex direct*', 'PageReflex 直连*')
  };
  function element(type, value, className) {
    const node = document.createElement(type);
    if (value != null) node.textContent = value;
    if (className) node.className = className;
    return node;
  }
  function select(group, active) {
    for (const button of $$(group)) {
      button.setAttribute('aria-pressed', String(button === active));
    }
  }
  const sum = (list, field) => list.reduce((n, row) => n + Number(row[field]), 0);
  const fmt = value => Math.round(value).toLocaleString('en-US');
  function showStudy(scope) {
    select('[data-scope]', $('[data-scope="' + scope + '"]'));
    const filtered = rows.filter(r => scope === 'all' || r.visit > 1);
    const chart = $('#chart');
    chart.replaceChildren();
    const head = element('div', null, 'graph-row labels');
    head.append(element('span', t('Browser setup','浏览器配置')),
      element('span', t('Calls', '规划')), element('span',t('Tokens / task','Token / 题')));
    chart.append(head);
    const stats = {};
    for (const [arm, name] of Object.entries(names)) {
      const group = filtered.filter(r => r.arm === arm);
      const calls = sum(group, 'calls');
      const tokens = sum(group, 'tokens');
      const count = group.length;
      stats[arm] = {calls, tokens, count, correct: sum(group, 'correct')};
      const row = element('div', null, 'graph-row ' + arm);
      const bar = element('div', null, 'bar');
      bar.setAttribute('aria-hidden', 'true');
      for (let i = 0; i < count; i++) bar.append(element('i', null, i < calls ? 'on' : ''));
      const label = element('span', name);
      label.append(bar);
      row.append(label, element('b', calls), element('b', fmt(tokens/count)));
      chart.append(row);
    }
    const {ab, pr} = stats;
    const drop = ((1 - pr.tokens / ab.tokens) * 100).toFixed(1) + '%';
    const score = pr.correct + '/' + pr.count;
    $('#calls').textContent = ab.calls + ' → ' + pr.calls;
    $('#take').textContent = t(score + ' correct · ' + drop + ' fewer tokens with agent-browser + PageReflex',
      'agent-browser + 识途 · ' + score + ' 答对 · Token −' + drop);
  }
  $$('[data-scope]').forEach(button => button.onclick = () => showStudy(button.dataset.scope));
  showStudy('repeat');

  const cases = {
    py: [t('Release date','发布日期'), t('Change the version number. Each link still follows the same pattern, so the browser opens a different release page on every visit.','只换版本号，链接文字依然遵循相同格式。识途沿用选择链接的步骤，每次打开不同的版本页。')],
    mdn: [t('Status heading','状态码标题'),t('All three replans happened here. Replacing 201 in “201 Created” with 307 would yield “307 Created”. The actual link says “307 Temporary Redirect”, so Codex had to choose again.','三次重新规划都发生在这里。把“201 Created”的数字换成 307，会得到“307 Created”。页面上的链接却是“307 Temporary Redirect”，于是交回 Codex 重新选择。')],
    django: [t('Release date','发布日期'),t('Each patch number leads to a new release note. The browser checks the destination and reads the release date again.','补丁版本号不同，发布说明页也不同。识途核对每次打开的页面，再读取发布日期。')],
    sqlite: [t('Release date','发布日期'),t('A new version points to a different changelog. All three later queries matched a single link and a single date field.','每个版本有独立的变更记录。后三次都找到了唯一匹配的链接和日期字段。')],
    pep: [t('Created','创建日期'),t('Each PEP has its own number. After the first lookup, the browser read the creation date from three other proposals.','每份提案都有独立编号。查完第一份后，识途把同一种查法用在另外三份提案上，逐次读取创建日期。')],
    nobel: [t('Physics laureates','物理学奖得主'),t('The year changes and so does the list of laureates. All four results came from separate prize pages.','年份变了，获奖人也变了。四条结果分别来自四个不同年份的奖项页面。')]
  };
  let active;
  function showSite(site) {
    if (!Object.hasOwn(cases, site)) site = 'py';
    active = site;
    select('[data-site]', $('[data-site="' + site + '"]'));
    const [field, explanation] = cases[site];
    $('#explain').textContent = explanation;
    const records = $('#records');
    records.replaceChildren();
    const headings = element('div', null, 'record labels');
    headings.append(element('span',t('Query','输入')), element('span', field), element('span',t('Planning','模型规划')), element('span','Tokens'));
    records.append(headings);
    for (const r of rows.filter(r => r.site === site && r.arm === 'pr').sort((a,b) => a.visit-b.visit)) {
      const line = element('div', null, 'record');
      const result = element('a', r.answer.replaceAll(' | ', ' · ') + ' ↗');
      result.href = r.url;
      result.target = '_blank';
      result.rel = 'noopener noreferrer';
      const action = r.visit === 1 ? t('First plan','首次规划') : r.calls ? t('Replanned','重新规划') : t('Reused','直接复用');
      line.append(element('b', r.query), result, element('span', action, r.calls ? '' : 'reuse'), element('code',fmt(r.tokens)));
      records.append(line);
    }
    const toggle = $('#language');
    toggle.href = (zh ? '../' : './zh/') + (location.hash ? '#' + site : '');
  }
  const selectedHash = () => location.hash.slice(1);
  function syncHash() {
    if (Object.hasOwn(cases, selectedHash())) {
      showSite(selectedHash());
      $('#trials').scrollIntoView();
    }
  }
  for (const button of $$('[data-site]')) button.onclick = () => {
    history.replaceState(null, '', '#' + button.dataset.site);
    showSite(button.dataset.site);
  };
  showSite('py');
  window.addEventListener('hashchange', syncHash);
  syncHash();

  function copyOnClick(button, getText) {
    const original = button.textContent;
    let timer;
    button.onclick = async () => {
      const value = getText();
      try {
        await navigator.clipboard.writeText(value);
        if (getText() !== value) return;
        button.textContent = t('Copied ✓','已复制 ✓');
        clearTimeout(timer);
        timer = setTimeout(() => button.textContent = original, 1600);
      } catch {
        window.prompt(t('Copy this text', '请复制以下内容'), value);
      }
    };
  }
  const command = $('#command');
  const copyLabel = $('#copy').textContent;
  const base = command.textContent.replace(/ ruby$/, '');
  const summaries = {
    ruby: $('#expected').textContent,
    go: t('Find “Writing Web Applications” on go.dev. Expect 2 MCP calls on the first visit, 1 on return and 2 with memory off.',
      '在 Go 官网查找《Writing Web Applications》。首次访问调用 MCP 工具 2 次，复访 1 次，关闭记忆后 2 次。'),
    '': t('Three local sites show fresh content on return (Live visit #2) and a shared method on a new site (layer: shared).',
      '在三个本地文档站上观察复访时的新内容（Live visit #2），以及首次访问第三个站点时的跨站复用（layer: shared）。')
  };
  for (const button of $$('[data-demo]')) button.onclick = () => {
    select('[data-demo]', button);
    $('#copy').textContent = copyLabel;
    const site = button.dataset.demo;
    command.textContent = site ? base + ' ' + site : base;
    $('#expected').textContent = summaries[site];
  };
  $('#demos').hidden = false;
  copyOnClick($('#copy'), () => command.textContent);
  copyOnClick($('#share'), () => location.origin + location.pathname + '#' + active);
  const player = $('#player');
  const clip = $('video');
  $('#watch').onclick = () => {
    player.showModal();
    clip.currentTime = 0;
    clip.play().catch(() => { /* Native video controls remain available. */ });
  };
  player.onclose = () => clip.pause();
  player.onclick = e => { if (e.target === player) player.close(); };
})();
