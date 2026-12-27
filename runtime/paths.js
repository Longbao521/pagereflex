// Local navigation memory. Raw values, labels, URLs and browser handles never
// enter SQLite. Each witness comes from a successful, non-replayed interaction.
import { createHmac } from 'node:crypto';
import { closeSync, constants, openSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { database, Failure } from './core.js';

const limit = 12;

// A placeholder occupies a whole name, path segment or query value. It cannot
// change the destination host, the query key, or a substring inside an ID.
function token(text, input) {
  return input && text === input ? null : text;
}

function urlShape(raw, input) {
  if (!raw) return '';
  const url = new URL(raw);
  const parts = url.pathname.split('/').map(p => {
    try { return token(decodeURIComponent(p), input); } catch { return p; }
  });
  return [url.origin, parts, [...url.searchParams].map(([k, v]) => [k, token(v, input)]), url.hash];
}

export class Paths {
  constructor(origin) {
    this.origin = origin;
    if (process.env.PAGEREFLEX_MEMORY === 'off') return;
    const file = join(dirname(database()), 'paths.sqlite');
    closeSync(openSync(file, constants.O_CREAT | constants.O_RDWR | constants.O_NOFOLLOW, 0o600));
    const db = this.db = new DatabaseSync(file, {allowExtension: false});
    db.exec('PRAGMA busy_timeout=3000; PRAGMA trusted_schema=OFF; PRAGMA secure_delete=ON;');
    db.exec('CREATE TABLE IF NOT EXISTS local_key (id INTEGER PRIMARY KEY, salt BLOB NOT NULL);' +
      'INSERT OR IGNORE INTO local_key VALUES (1,randomblob(32));' +
      'CREATE TABLE IF NOT EXISTS journeys_v1 (' +
      'site TEXT, start TEXT, goal TEXT, recipe TEXT, sample TEXT, steps TEXT, ' +
      'active INTEGER, hits INTEGER, updated INTEGER, PRIMARY KEY(site,start,goal,recipe,sample))');
    this.key = db.prepare('SELECT salt FROM local_key WHERE id=1').get().salt;
    this.site = this.hash(['guest', process.env.PAGEREFLEX_WORKSPACE || 'default', origin]);
  }

  close() { this.db?.close(); }

  hash(value) {
    return createHmac('sha256', this.key).update(JSON.stringify(value)).digest('hex');
  }

  // Keep the meaning of a control, including its destination and form contract,
  // independent of screen coordinates, node numbers and sibling order.
  binding(node, input) {
    return this.hash([node.role, token(node.name, input), node.kind, node.field,
      urlShape(node.target, input), node.relation, node.expanded, node.selected, node.shown,
      node.options?.map((label, i) => [label, node.values[i]]).sort()]);
  }

  source(url, input) {
    return this.hash(urlShape(url, input));
  }

  encode(step, input) {
    return {
      action: step.action,
      control: this.binding(step.control, input),
      source: this.source(step.from, input),
      destination: this.hash(urlShape(step.to, input)),
      assertion: this.hash([step.proof, token(step.heading, input)]),
    };
  }

  learn(trace, goal) {
    if (!this.db || !goal || !trace.length || trace.length > limit) return false;
    const values = trace.filter(s => s.value !== undefined).map(s => s.value);
    if (values.length > 1) return false;
    const input = values[0];
    const steps = trace.map(step => this.encode(step, input));
    const site = this.site, start = this.hash(trace[0].from);
    const destination = this.hash([token(goal, input), Boolean(input)]);
    const recipe = this.hash(steps), sample = this.hash(input ?? null);
    this.db.prepare('INSERT INTO journeys_v1 VALUES(?,?,?,?,?,?,1,0,?) ' +
      'ON CONFLICT(site,start,goal,recipe,sample) DO UPDATE SET active=1, updated=excluded.updated')
      .run(site, start, destination, recipe, sample, JSON.stringify(steps), Date.now());
    this.db.prepare('DELETE FROM journeys_v1 WHERE rowid IN (SELECT rowid FROM journeys_v1 ' +
      'WHERE site=? ORDER BY updated DESC, rowid DESC LIMIT -1 OFFSET 256)').run(site);
    return true;
  }

  rows(url) {
    if (!this.db) return [];
    return this.db.prepare('SELECT goal,recipe,steps,sample FROM journeys_v1 ' +
      'WHERE site=? AND start=? AND active=1 ORDER BY updated DESC').all(this.site, this.hash(url));
  }

  hints(snapshot) {
    const known = new Set(this.rows(snapshot.url).map(row => JSON.parse(row.steps)[0].control));
    if (!known.size) return [];
    const counts = new Map();
    for (const node of snapshot.controls) counts.set(node.name, (counts.get(node.name) || 0) + 1);
    return snapshot.controls.filter(node => counts.get(node.name) === 1 && known.has(this.binding(node)))
      .map(node => node.ref);
  }

  match(url, goal, input) {
    if (!this.db) return {};
    const target = this.hash([token(goal, input), Boolean(input)]);
    const sample = this.hash(input ?? null);
    const routes = new Map();
    for (const row of this.rows(url)) {
      if (row.goal !== target) continue;
      if (!routes.has(row.recipe)) routes.set(row.recipe, {...row, samples: new Set()});
      routes.get(row.recipe).samples.add(row.sample);
    }
    const exact = [...routes.values()].filter(r => r.samples.has(sample));
    // Two *different* inputs must have reached matching targets by the same
    // method before the live browser is allowed to try a third input.
    const candidates = exact.length ? exact : [...routes.values()].filter(r =>
      r.samples.size >= 2 && goal === input);
    if (candidates.length !== 1) return {ambiguous: candidates.length > 1};
    const route = candidates[0];
    const steps = JSON.parse(route.steps);
    if (!Array.isArray(steps) || !steps.length || steps.length > limit || this.hash(steps) !== route.recipe)
      throw new Failure('Invalid path memory');
    return {steps, recipe: route.recipe, start: this.hash(url), goal: target};
  }

  mark(route, success) {
    this.db.prepare('UPDATE journeys_v1 SET active=?, hits=hits+?, updated=? ' +
      'WHERE site=? AND start=? AND goal=? AND recipe=? AND active=1')
      .run(+success, +success, Date.now(), this.site, route.start, route.goal, route.recipe);
  }

  inspect(forget) {
    if (!this.db) return {enabled: false};
    if (forget) {
      const {changes} = this.db.prepare('DELETE FROM journeys_v1 WHERE site=?').run(this.site);
      return {origin: this.origin, forgottenSamples: changes};
    }
    const rows = this.db.prepare('SELECT recipe,steps,active,count(*) AS samples,max(hits) AS hits,' +
      'max(updated) AS updated FROM journeys_v1 WHERE site=? GROUP BY start,goal,recipe,active ORDER BY updated DESC')
      .all(this.site);
    return {origin: this.origin, paths: rows.map(({recipe, steps, active, ...counts}) => ({
      id: recipe.slice(0, 12), actions: JSON.parse(steps).map(s => s.action),
      state: active ? 'available' : 'quarantined', ...counts,
    }))};
  }
}
