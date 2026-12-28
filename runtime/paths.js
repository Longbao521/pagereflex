// Local navigation memory. Raw values, labels, URLs and browser handles never
// enter SQLite. Only independent observations can support a transferable method.
import { createHmac } from 'node:crypto';
import { closeSync, constants, openSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { DatabaseSync } from 'node:sqlite';
import { database, Failure } from './core.js';
import { infer } from './transfer.js';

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
    db.exec('PRAGMA busy_timeout=3000; PRAGMA trusted_schema=OFF; PRAGMA secure_delete=ON; PRAGMA foreign_keys=ON;');
    db.exec('CREATE TABLE IF NOT EXISTS local_key (id INTEGER PRIMARY KEY, salt BLOB NOT NULL);' +
      'INSERT OR IGNORE INTO local_key VALUES (1,randomblob(32));' +
      'CREATE TABLE IF NOT EXISTS journeys_v1 (' +
      'site TEXT, start TEXT, goal TEXT, recipe TEXT, sample TEXT, steps TEXT, ' +
      'active INTEGER, hits INTEGER, updated INTEGER, PRIMARY KEY(site,start,goal,recipe,sample));');
    // The evidence is valid exactly as long as the underlying journey is
    // active. Deletion/eviction removes the corresponding vote as well.
    db.exec(`
      CREATE TABLE IF NOT EXISTS methods_v1 (
        workspace TEXT, site TEXT, start TEXT, goal TEXT, recipe TEXT, sample TEXT,
        pattern TEXT, object TEXT,
        PRIMARY KEY(site,start,goal,recipe,sample),
        FOREIGN KEY(site,start,goal,recipe,sample)
          REFERENCES journeys_v1(site,start,goal,recipe,sample) ON DELETE CASCADE);
      CREATE INDEX IF NOT EXISTS methods_workspace ON methods_v1(workspace,pattern);
      CREATE TABLE IF NOT EXISTS stopped_v1 (
        site TEXT, start TEXT, PRIMARY KEY(site,start));`);
    this.key = db.prepare('SELECT salt FROM local_key WHERE id=1').get().salt;
    this.site = this.hash(['guest', process.env.PAGEREFLEX_WORKSPACE || 'default', origin]);
    this.workspace = this.hash(['guest', process.env.PAGEREFLEX_WORKSPACE || 'default']);
    this.transfer = process.env.PAGEREFLEX_TRANSFER ?? 'shared';
    if (!['off', 'site', 'shared'].includes(this.transfer)) {
      this.close();
      throw new Failure('PAGEREFLEX_TRANSFER must be off, site or shared');
    }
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

  learn(trace, goal, {automated = false, linkInput} = {}) {
    if (!this.db || !goal || !trace.length || trace.length > limit) return false;
    const values = trace.filter(s => s.value !== undefined).map(s => s.value);
    if (values.length > 1) return false;
    const input = values[0] ?? linkInput;
    const steps = trace.map(step => this.encode(step, input));
    const site = this.site, start = this.hash(trace[0].from);
    const destination = this.hash([token(goal, input), Boolean(input)]);
    const recipe = this.hash(steps), sample = this.hash(input ?? null);
    const pattern = !automated && this.transfer !== 'off' && infer(trace, goal);
    this.db.exec('BEGIN IMMEDIATE');
    try {
      this.db.prepare('INSERT INTO journeys_v1 VALUES(?,?,?,?,?,?,1,0,?) ' +
        'ON CONFLICT(site,start,goal,recipe,sample) DO UPDATE SET active=1, updated=excluded.updated')
        .run(site, start, destination, recipe, sample, JSON.stringify(steps), Date.now());
      if (pattern || automated) {
        // NULL marks an automatic copy. It may match the same object again
        // but provides no independent evidence, even for site-local inputs.
        this.db.prepare('INSERT OR REPLACE INTO methods_v1 VALUES(?,?,?,?,?,?,?,?)')
          .run(this.workspace, site, start, destination, recipe, sample, pattern || null, this.hash(goal));
      } else {
        this.db.prepare('DELETE FROM methods_v1 WHERE site=? AND start=? AND goal=? AND recipe=? AND sample=?')
          .run(site, start, destination, recipe, sample);
      }
      this.db.prepare('DELETE FROM journeys_v1 WHERE rowid IN (SELECT rowid FROM journeys_v1 ' +
        'WHERE site=? ORDER BY updated DESC, rowid DESC LIMIT -1 OFFSET 256)').run(site);
      this.db.exec('COMMIT');
    } catch (error) {
      this.db.exec('ROLLBACK');
      throw error;
    }
    return true;
  }

  patterns(url, goal) {
    if (!this.db || this.transfer === 'off') return [];
    // A weaker match must never bypass a failed verification on this entry.
    if (url && this.db.prepare(`SELECT 1 FROM stopped_v1 WHERE site=? AND start=?
      UNION ALL SELECT 1 FROM journeys_v1 WHERE site=? AND start=? AND active=0 LIMIT 1`)
      .get(this.site, this.hash([url, goal]), this.site, this.hash(url))) return [];
    const aggregate = (layer, unit, predicate) => this.db.prepare(`
      SELECT pattern, count(DISTINCT ${unit}) AS support
      FROM methods_v1 JOIN journeys_v1 USING(site,start,goal,recipe,sample)
      WHERE workspace=? AND active=1 AND pattern IS NOT NULL AND ${predicate}
      GROUP BY pattern HAVING count(DISTINCT ${unit}) >= 2 AND count(DISTINCT object) >= 2
      ORDER BY pattern`).all(this.workspace, this.site).map(row => ({layer, ...row}));
    const local = aggregate('site', 'start', 'site=?');
    return this.transfer === 'site' ? local :
      local.concat(aggregate('shared', 'site', 'site<>?'));
  }

  stop(url, goal) {
    this.db.prepare('INSERT OR IGNORE INTO stopped_v1 VALUES(?,?)').run(this.site, this.hash([url, goal]));
  }

  rows(url) {
    if (!this.db) return [];
    return this.db.prepare('SELECT goal,recipe,steps,sample,m.site IS NOT NULL AND pattern IS NULL AS automated ' +
      'FROM journeys_v1 LEFT JOIN methods_v1 m USING(site,start,goal,recipe,sample) ' +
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
      if (!routes.has(row.recipe)) routes.set(row.recipe, {...row, exact:false, witnesses:0});
      const route = routes.get(row.recipe);
      if (row.sample === sample) route.exact = true;
      if (!row.automated) route.witnesses++;
    }
    const exact = [...routes.values()].filter(r => r.exact);
    // Two *different* inputs must have reached matching targets by the same
    // method before the live browser is allowed to try a third input.
    const candidates = exact.length ? exact : [...routes.values()].filter(r =>
      r.witnesses >= 2 && goal === input);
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
      this.db.prepare('DELETE FROM stopped_v1 WHERE site=?').run(this.site);
      const {changes} = this.db.prepare('DELETE FROM journeys_v1 WHERE site=?').run(this.site);
      return {origin: this.origin, forgottenSamples: changes};
    }
    const rows = this.db.prepare('SELECT recipe,steps,active,count(*) AS samples,max(hits) AS hits,' +
      'max(updated) AS updated FROM journeys_v1 WHERE site=? GROUP BY start,goal,recipe,active ORDER BY updated DESC')
      .all(this.site);
    return {origin: this.origin, transfer: this.transfer, methods: this.patterns(),
      stoppedEntries: this.db.prepare('SELECT count(*) AS n FROM stopped_v1 WHERE site=?').get(this.site).n,
      paths: rows.map(({recipe, steps, active, ...counts}) => ({
        id: recipe.slice(0, 12), actions: JSON.parse(steps).map(s => s.action),
        state: active ? 'available' : 'quarantined', ...counts,
      }))};
  }
}
