// Patterns describe relations between live controls and the caller's goal.
// Only these symbols can be stored or interpreted. Never execute page text.
const section = name => {
  if (/^(documentation|docs|文档)$/i.test(name)) return 'docs';
  if (/^(guides?|指南)$/i.test(name)) return 'guide';
};
const isSearch = c => c.kind === 'input' && c.role === 'searchbox' && c.target && c.field;
const sameForm = (a, b) => a.field === b.field && a.target === b.target;
const grammar = /^(?:(?:(?:docs|guide|expand)\.){0,2}(?:goal|input)|fill\.(?:press|submit)(?:\.goal)?)$/;

export function infer(trace, goal) {
  if (!trace.length || trace.length > 3 || trace.at(-1).heading !== goal) return;
  const symbols = [];
  for (const [i, step] of trace.entries()) {
    const {action, control, from, to, heading, proof} = step;
    const last = i === trace.length - 1;
    if (i && trace[i-1].to !== from) return;
    if (action === 'fill' && isSearch(control) && from === to && step.value === goal) {
      symbols.push('fill');
    } else if (i === 1 && symbols[0] === 'fill' && from !== to && sameForm(control, trace[0].control)) {
      if (action === 'press' && isSearch(control)) symbols.push('press');
      else if (action === 'click' && control.kind === 'submit') symbols.push('submit');
      else return;
    } else if (action === 'click' && control.kind === 'details' && proof === 'expanded' &&
        from === to && trace[i+1]?.control.disclosure === control.name &&
        control.reveals?.includes(trace[i+1].control.name)) {
      symbols.push('expand');
    } else if (action === 'click' && control.kind === 'link' && control.target === to && from !== to && heading) {
      if (last) symbols.push(control.name === goal ? 'goal' : 'input');
      else {
        const role = section(control.name);
        if (!role || section(heading) !== role) return;
        symbols.push(role);
      }
    } else return;
  }
  const pattern = symbols.join('.');
  if (grammar.test(pattern)) return pattern;
}

function linkName(symbol, name, goal, input) {
  if (symbol === 'goal') return name === goal;
  if (symbol === 'input') return name === input;
  return section(name) === symbol;
}

// Rebind after every step. Names, field keys, endpoints and refs always come
// from this origin's latest observation. A search needs an explicit input.
export function bind(symbols, controls, goal, input, field) {
  const [symbol, next] = symbols;
  let candidates;
  if (symbol === 'expand') {
    candidates = controls.filter(c => c.kind === 'details' && c.expanded === 'false' &&
      c.reveals?.filter(name => linkName(next, name, goal, input)).length === 1);
  } else if (symbol === 'fill') {
    candidates = controls.filter(isSearch);
    if (candidates.length === 1) {
      const buttons = controls.filter(c => c.kind === 'submit' && sameForm(c, candidates[0]));
      if (buttons.length > 1) return {ambiguous: true};
      if (next === 'submit' && !buttons.length) return {};
    }
  } else if (symbol === 'press' || symbol === 'submit') {
    if (!field) return {};
    candidates = controls.filter(c => sameForm(c, field) &&
      (symbol === 'press' ? isSearch(c) && c.name === field.name : c.kind === 'submit'));
  } else {
    candidates = controls.filter(c => c.kind === 'link' && linkName(symbol, c.name, goal, input));
  }
  if (candidates.length !== 1) return {ambiguous: candidates.length > 1};
  const control = candidates[0];
  if (controls.filter(c => c.role === control.role && c.name === control.name).length !== 1)
    return {ambiguous: true};
  return {control, action: ['press','fill'].includes(symbol) ? symbol : 'click'};
}

export function choose(patterns, controls, goal, input) {
  const choices = [];
  for (const method of patterns) {
    if (!grammar.test(method.pattern)) continue;
    const symbols = method.pattern.split('.');
    // A distinct input is a label hint only. Never submit it as a query.
    const expected = !input ? 'goal' : goal === input ? 'fill' : 'input';
    const search = symbols[0] === 'fill';
    if (expected !== (search ? 'fill' : symbols.at(-1))) continue;
    const first = bind(symbols, controls, goal, input);
    if (!first.control && !first.ambiguous) continue;
    // Prefer a visible exact link over a detour through a section index.
    const order = search ? Number(symbols[1] === 'press')
      : symbols.length === 1 ? 0 : symbols[0] === 'expand' ? 1 : 2;
    const rank = (method.layer === 'site' ? 0 : 10) + order;
    choices.push({...method, symbols, rank, ...first});
  }
  if (!choices.length) return {};
  const best = Math.min(...choices.map(c => c.rank));
  const top = choices.filter(c => c.rank === best);
  if (top.length !== 1 || top[0].ambiguous) return {ambiguous:true};
  return top[0];
}

export function confirmed(symbol, step) {
  if (!step) return false;
  if (symbol === 'docs' || symbol === 'guide')
    return step.from !== step.to && section(step.heading) === symbol;
  if (symbol === 'expand') return step.proof === 'expanded' && step.from === step.to;
  if (symbol === 'fill') return step.proof === 'fill' && step.from === step.to;
  return step.from !== step.to;
}
