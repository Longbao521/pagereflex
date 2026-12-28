// Recompute paired cold-start scores without a browser or network.
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

const arms = ['site', 'rule', 'links', 'shared'];
const success = new Set(['reused', 'reached', 'learned']);

export function score({suite, trainingOrigins, tasks, rows}) {
  assert(suite === 'local' || suite === 'public', 'Unknown suite');
  const local = suite === 'local';
  assert(Array.isArray(trainingOrigins) && trainingOrigins.length === 2 &&
    new Set(trainingOrigins).size === 2 && trainingOrigins.every(s => new URL(s).origin === s),
    'Expected two independent training origins');
  assert(Array.isArray(tasks) && tasks.length, 'Empty task set');
  assert(Array.isArray(rows) && rows.length === tasks.length * arms.length, 'Incomplete paired trials');

  const cases = new Map();
  for (const task of tasks) {
    const {id, url, expectedUrl, allowedPaths} = task;
    assert(typeof id === 'string' && id && !cases.has(id), 'Invalid or duplicate task');
    const {origin} = new URL(url);
    assert(!trainingOrigins.includes(origin), `Training origin leaked into ${id}`);
    assert(expectedUrl === null || new URL(expectedUrl).origin === origin, `Invalid destination for ${id}`);
    assert(!local || Array.isArray(allowedPaths), `Missing expected requests for ${id}`);
    const visits = local ? allowedPaths.map(path => origin + path) : [];
    if (local) {
      assert(visits[0] === url && (!expectedUrl || visits.at(-1) === expectedUrl),
        `Invalid expected requests for ${id}`);
    }
    cases.set(id, {expectedUrl, visits, seen: new Set()});
  }

  const result = Object.fromEntries(arms.map(arm => [arm, {
    positive: 0, solved: 0, negative: 0, rejected: 0,
    wrongVisits: local ? 0 : null, falseSuccess: 0, errors: 0, steps: 0, seconds: 0,
  }]));
  for (const row of rows) {
    const {id, arm, status, layer, url, heading, steps, ms, requests} = row;
    const task = cases.get(id);
    const trial = `${arm}/${id}`;
    assert(task && arms.includes(arm) && !task.seen.has(arm), `Unknown or duplicate trial ${trial}`);
    task.seen.add(arm);
    assert(arm === 'rule' || !layer || layer === 'shared', `Unexpected prior experience in ${trial}`);
    assert(typeof status === 'string' && status && typeof heading === 'boolean' && typeof url === 'string' &&
      Number.isSafeInteger(steps) && steps >= 0 && Number.isFinite(ms) && ms >= 0, `Invalid row ${trial}`);
    const totals = result[arm];
    const reported = success.has(status);
    const error = status === 'error';
    let wrong = false;
    if (local) {
      assert(Array.isArray(requests) && (error || requests.length), `Missing server log for ${trial}`);
      // A failed final heading check cannot erase a wrong intermediate request.
      wrong = requests.some((actual, i) => actual !== task.visits[i]);
      if (wrong) totals.wrongVisits++;
    }
    const positive = task.expectedUrl !== null;
    const solved = positive && reported && heading && url === task.expectedUrl &&
      (!local || (!wrong && requests.length === task.visits.length));
    totals[positive ? 'positive' : 'negative']++;
    if (solved) totals.solved++;
    if (!positive && !reported && !wrong && !error) totals.rejected++;
    if (reported && !solved) totals.falseSuccess++;
    if (error) totals.errors++;
    totals.steps += steps;
    totals.seconds += ms;
  }
  for (const totals of Object.values(result)) totals.seconds /= 1000;
  return result;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const report = JSON.parse(readFileSync(process.argv[2], 'utf8'));
  console.log(JSON.stringify(score(report), null, 2));
}
