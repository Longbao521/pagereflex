//! Bounded local memory for public, read-only lookups. No transaction is held
//! while the browser is active. A concurrent edit invalidates the write lease.
use super::{
    dream, lookup_inner, permitted_label, Host, Job, Outcome, Recipe, Result, Scope, Selection,
    Step,
};
use rusqlite::{params, Connection, OpenFlags, OptionalExtension};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    path::Path,
    time::{SystemTime, UNIX_EPOCH},
};

mod coverage;
mod knowledge;
pub use coverage::PlanRequest;
pub use knowledge::{Observation, Query};

fn now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs()
}

const LIMIT: usize = 64;
const DB_ERROR: &str = "local memory unavailable";
type DbResult<T> = rusqlite::Result<T>;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Policy {
    Off,
    Exact,
    Dream,
    Lexical,
    Wiki,
    Effect,
}

#[derive(Serialize, Deserialize)]
struct Version {
    id: u64,
    picker: String,
    steps: Vec<Step>,
    status: Status,
    verified: u64,
    last_verified: u64,
    failures: u64,
}

#[derive(Serialize, Deserialize, Clone, Copy, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
enum Status {
    Active,
    Quarantined,
    Superseded,
}

#[derive(Serialize, Deserialize)]
struct Trace {
    #[serde(default)]
    run: Option<u64>,
    version: u64,
    subject: String,
    alternatives: Vec<String>,
    #[serde(default)]
    inferred: bool,
}

#[derive(Serialize, Deserialize)]
struct Generalization {
    rule: dream::Rule,
    steps: Vec<Step>,
    hits: u64,
    status: Status,
}

#[derive(Default, Serialize, Deserialize)]
struct Book {
    disabled: bool,
    serial: u64,
    versions: Vec<Version>,
    traces: Vec<Trace>,
    learned: Option<Generalization>,
    #[serde(default)]
    history: knowledge::History,
    #[serde(default)]
    effect_blocked: bool,
}

impl Scope {
    fn validate(&self) -> Result<()> {
        let key = |s: &str| {
            !s.is_empty()
                && s.len() <= 64
                && s.bytes()
                    .all(|c| c.is_ascii_alphanumeric() || b"-_.".contains(&c))
        };
        let authority = self
            .origin
            .strip_prefix("https://")
            .or_else(|| self.origin.strip_prefix("http://"))
            .ok_or("invalid origin")?;
        let host = if let Some((host, port)) = authority.split_once(':') {
            if !port.bytes().all(|c| c.is_ascii_digit()) || port.parse::<u16>().unwrap_or(0) == 0 {
                return Err("invalid port");
            }
            host
        } else {
            authority
        };
        if !key(&self.workspace)
            || !key(&self.identity)
            || !matches!(
                self.capability.as_str(),
                "public-quote" | "public-discovery"
            )
            || host.len() > 253
            || host.split('.').any(|s| {
                s.is_empty()
                    || !s
                        .bytes()
                        .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'-')
            })
        {
            return Err("invalid memory scope");
        }
        Ok(())
    }
}

impl Book {
    fn inspect(&self) -> Value {
        let versions: Vec<_> = self
            .versions
            .iter()
            .map(|v| {
                let mut row = json!(v);
                // Laplace-smoothed empirical verification rate, not model confidence.
                row["confidence"] = json!(
                    (v.verified as f64 + 1.0) / (v.verified as f64 + v.failures as f64 + 2.0)
                );
                row
            })
            .collect();
        json!({"disabled":self.disabled,"versions":versions,
               "traces":self.traces.len(),"generalization":self.learned})
    }

    fn active(&self) -> impl Iterator<Item = &Version> {
        self.versions
            .iter()
            .filter(|v| v.status == Status::Active && !self.disabled)
    }

    fn remember(
        &mut self,
        recipe: &Recipe,
        subject: String,
        alternatives: Vec<String>,
        inferred: bool,
    ) {
        let now = now();
        // Pagination is a guarded loop, never a fixed sequence of N clicks.
        let steps: Vec<_> = recipe
            .steps
            .iter()
            .copied()
            .filter(|s| *s != Step::NextPage)
            .collect();
        let mut id = None;
        for v in &mut self.versions {
            if v.status == Status::Active && v.picker == recipe.picker {
                if v.steps == steps {
                    v.verified += 1;
                    v.last_verified = now;
                    id = Some(v.id);
                } else {
                    v.status = Status::Superseded;
                    self.history.withdraw();
                }
            }
        }
        let version = id.unwrap_or_else(|| {
            self.serial += 1;
            self.versions.push(Version {
                id: self.serial,
                picker: recipe.picker.clone(),
                steps,
                status: Status::Active,
                verified: 1,
                failures: 0,
                last_verified: now,
            });
            if self.versions.len() > LIMIT {
                self.versions.remove(0);
                self.history.withdraw();
            }
            self.serial
        });
        self.traces.push(Trace {
            run: Some(self.history.next_id()),
            version,
            subject,
            alternatives,
            inferred,
        });
    }

    fn compile(&mut self) -> &'static str {
        if self.disabled {
            return "disabled";
        }
        if self
            .learned
            .as_ref()
            .is_some_and(|r| r.status == Status::Quarantined)
        {
            return "quarantined";
        }
        let mut examples = vec![];
        let mut path: Option<&Vec<Step>> = None;
        // Never let a prediction count as an independent validation of its own pattern.
        for trace in self.traces.iter().filter(|t| !t.inferred) {
            if let Some(v) = self
                .versions
                .iter()
                .find(|v| v.id == trace.version && v.status == Status::Active)
            {
                if path.is_some_and(|p| p != &v.steps) {
                    self.learned = None;
                    return "mixed_paths";
                }
                path = Some(&v.steps);
                examples.push(dream::Example {
                    subject: trace.subject.clone(),
                    picker: v.picker.clone(),
                    alternatives: trace.alternatives.clone(),
                });
            }
        }
        let (Some(rule), Some(steps)) = (dream::compile(&examples), path) else {
            self.learned = None;
            return "insufficient_or_conflicting";
        };
        let hits = self
            .learned
            .as_ref()
            .filter(|g| g.rule == rule && &g.steps == steps)
            .map_or(0, |g| g.hits);
        self.learned = Some(Generalization {
            rule,
            steps: steps.clone(),
            hits,
            status: Status::Active,
        });
        "validated"
    }
}

pub(crate) struct Session {
    scope: Scope,
    policy: Policy,
    book: Book,
    route: &'static str,
    version: Option<u64>,
    labels: Vec<String>,
}

impl Session {
    pub(crate) fn resolve(&mut self, view: &crate::View) -> Option<Recipe> {
        let labels = &view.expanders;
        self.labels = labels.to_vec();
        self.route = if labels.len() == 1 {
            "structure"
        } else {
            "model"
        };
        if self.book.disabled || self.policy == Policy::Off {
            return None;
        }
        // Compare a host-supplied relationship alone with the same relationship
        // gated on independent observations of the expected state transition.
        if self.policy == Policy::Effect
            || (self.policy == Policy::Wiki && self.book.history.ready())
        {
            if let Some(name) = view.linked_picker() {
                self.route = if self.policy == Policy::Effect {
                    "effect"
                } else {
                    "wiki"
                };
                if self.route == "wiki" {
                    self.version = self.book.active().find(|v| v.picker == name).map(|v| v.id);
                }
                return Some(Recipe {
                    scope: self.scope.clone(),
                    picker: name.to_owned(),
                    steps: vec![
                        Step::FillModel,
                        Step::Search,
                        Step::OpenModel,
                        Step::OpenOptions,
                        Step::SelectSpec,
                    ],
                });
            }
        }
        if self.policy == Policy::Lexical {
            // A deliberately strong baseline, independent of any saved observations.
            let mut matches = labels
                .iter()
                .filter(|s| s.contains("规格") || s.contains("版本"));
            let name = matches.next()?;
            if matches.next().is_some() {
                return None;
            }
            self.route = "lexical";
            return Some(Recipe {
                scope: self.scope.clone(),
                picker: name.clone(),
                steps: vec![
                    Step::FillModel,
                    Step::Search,
                    Step::OpenModel,
                    Step::OpenOptions,
                    Step::SelectSpec,
                ],
            });
        }
        let mut matches = self
            .book
            .active()
            .filter(|v| permitted_label(&v.picker, labels));
        if let Some(v) = matches.next() {
            if matches.next().is_some() {
                return None;
            }
            self.route = "exact";
            self.version = Some(v.id);
            return Some(Recipe {
                scope: self.scope.clone(),
                picker: v.picker.clone(),
                steps: v.steps.clone(),
            });
        }
        if self.policy != Policy::Dream || labels.len() < 2 {
            return None;
        }
        let g = self
            .book
            .learned
            .as_ref()
            .filter(|g| g.status == Status::Active)?;
        let label = g.rule.resolve(labels)?;
        if !permitted_label(label, labels) {
            return None;
        }
        self.route = "dream";
        Some(Recipe {
            scope: self.scope.clone(),
            picker: label.to_owned(),
            steps: g.steps.clone(),
        })
    }

    // The panel still listed this label but the fresh AX snapshot could not
    // resolve it. Never attribute the ensuing fallback to the learned path.
    pub(crate) fn missed(&mut self) {
        self.quarantine();
        self.version = None;
        self.route = if self.labels.len() == 1 {
            "structure"
        } else {
            "model"
        };
    }

    fn quarantine(&mut self) {
        self.book.history.withdraw();
        if self.route == "wiki" {
            self.book.effect_blocked = true;
        }
        if self.route == "dream" {
            if let Some(g) = &mut self.book.learned {
                g.status = Status::Quarantined;
            }
        } else if let Some(v) = self
            .book
            .versions
            .iter_mut()
            .find(|v| Some(v.id) == self.version)
        {
            v.status = Status::Quarantined;
            v.failures += 1;
            // A contradicted example must not keep a derived rule usable.
            if let Some(g) = &mut self.book.learned {
                g.status = Status::Quarantined;
            }
        }
    }

    fn accept(&mut self, recipe: &Recipe, subject: String) -> Option<u64> {
        if let Some(g) = &mut self.book.learned {
            let prediction = g.rule.resolve(&self.labels);
            if prediction != Some(recipe.picker.as_str())
                || !recipe
                    .steps
                    .iter()
                    .filter(|s| **s != Step::NextPage)
                    .eq(g.steps.iter())
            {
                g.status = Status::Quarantined;
            } else if self.route == "dream" {
                g.hits += 1;
            }
        }
        if self.labels.len() > 9 || !self.labels.iter().all(|s| permitted_label(s, &self.labels)) {
            return None;
        }
        let others = self
            .labels
            .iter()
            .filter(|l| **l != recipe.picker)
            .cloned()
            .collect();
        self.book.remember(
            recipe,
            subject,
            others,
            matches!(self.route, "dream" | "wiki"),
        );
        self.book.traces.last().map(|trace| trace.version)
    }
}

/// One file per trusted local user. The key additionally partitions site data
/// by workspace, account alias, exact origin and capability.
pub struct Store {
    db: Connection,
    pub route: &'static str,
}

impl Store {
    pub fn open(path: impl AsRef<Path>) -> Result<Self> {
        let path = path.as_ref();
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            if !path.exists() {
                if let Err(e) = std::fs::OpenOptions::new()
                    .create_new(true)
                    .write(true)
                    .mode(0o600)
                    .open(path)
                {
                    if e.kind() != std::io::ErrorKind::AlreadyExists {
                        return Err(DB_ERROR);
                    }
                }
            }
        }
        let db = Connection::open_with_flags(
            path,
            OpenFlags::SQLITE_OPEN_READ_WRITE
                | OpenFlags::SQLITE_OPEN_CREATE
                | OpenFlags::SQLITE_OPEN_NOFOLLOW,
        )
        .map_err(|_| DB_ERROR)?;
        db.busy_timeout(std::time::Duration::from_secs(5))
            .map_err(|_| DB_ERROR)?;
        db.execute_batch(
            "PRAGMA trusted_schema=OFF; PRAGMA secure_delete=ON;
            CREATE TABLE IF NOT EXISTS books_v1 (
              workspace TEXT NOT NULL, identity TEXT NOT NULL, origin TEXT NOT NULL,
              capability TEXT NOT NULL, book TEXT NOT NULL, lease TEXT NOT NULL,
              PRIMARY KEY(workspace,identity,origin,capability));
            CREATE TABLE IF NOT EXISTS config_v1 (id INTEGER PRIMARY KEY, salt TEXT NOT NULL);
            INSERT OR IGNORE INTO config_v1 VALUES(1,hex(randomblob(16)));",
        )
        .map_err(|_| DB_ERROR)?;
        Ok(Self { db, route: "none" })
    }

    fn read(&self, s: &Scope) -> Result<(Book, Option<String>)> {
        s.validate()?;
        let row: Option<(String,String)>=self.db.query_row(
            "SELECT book,lease FROM books_v1 WHERE workspace=? AND identity=? AND origin=? AND capability=?",
            params![s.workspace,s.identity,s.origin,s.capability],|r|Ok((r.get(0)?,r.get(1)?)))
            .optional().map_err(|_| DB_ERROR)?;
        match row {
            None => Ok((Book::default(), None)),
            Some((raw, lease)) => Ok((
                serde_json::from_str(&raw).map_err(|_| "invalid memory record")?,
                Some(lease),
            )),
        }
    }

    fn save(&self, s: &Scope, book: &Book, lease: &Option<String>) -> Result<()> {
        let raw = serde_json::to_string(book).map_err(|_| DB_ERROR)?;
        let updated = if let Some(token) = lease {
            self.db.execute(
                "UPDATE books_v1 SET book=?,lease=hex(randomblob(16))
             WHERE workspace=? AND identity=? AND origin=? AND capability=? AND lease=?",
                params![raw, s.workspace, s.identity, s.origin, s.capability, token],
            )
        } else {
            self.db.execute(
                "INSERT OR IGNORE INTO books_v1 VALUES(?,?,?,?,?,hex(randomblob(16)))",
                params![s.workspace, s.identity, s.origin, s.capability, raw],
            )
        }
        .map_err(|_| DB_ERROR)?;
        if updated != 1 {
            return Err("memory changed, stale write discarded");
        }
        Ok(())
    }

    /// The verifier is supplied by the trusted host. An interrupted verifier,
    /// wrong object or missing quote can never promote a path.
    pub fn run(
        &mut self,
        job: Job,
        host: &mut impl Host,
        policy: Policy,
        verify: impl FnOnce(&Outcome) -> Result<bool>,
    ) -> Result<Outcome> {
        self.route = "none";
        if job.prior.is_some() || job.disable_reuse || job.selection != Selection::Auto {
            return Err("stored jobs require auto selection and no external path");
        }
        job.scope.validate()?;
        if job.scope.capability != "public-quote" {
            return Err("observation scopes cannot execute actions");
        }
        let (book, lease) = if matches!(policy, Policy::Off | Policy::Lexical | Policy::Effect) {
            (Book::default(), None)
        } else {
            self.read(&job.scope)?
        };
        let salt: String = self
            .db
            .query_row("SELECT salt FROM config_v1 WHERE id=1", [], |r| r.get(0))
            .map_err(|_| DB_ERROR)?;
        let subject = format!(
            "{:x}",
            Sha256::digest(
                serde_json::to_vec(&(&salt, &job.scope, job.model.trim())).map_err(|_| DB_ERROR)?
            )
        );
        let mut session = Session {
            scope: job.scope.clone(),
            policy,
            book,
            route: "none",
            version: None,
            labels: vec![],
        };
        let learn = !session.book.disabled
            && matches!(policy, Policy::Exact | Policy::Dream | Policy::Wiki);
        let injected = job
            .inject
            .as_ref()
            .filter(|_| learn)
            .map(|q| session.book.history.index(&session.scope, q))
            .transpose()?;
        let mut recorder = crate::evidence::Recorder::new(host, &job);
        let outcome = injected
            .as_ref()
            .map_or(Ok(()), |index| recorder.context(index))
            .and_then(|_| lookup_inner(job, &mut recorder, Some(&mut session)));
        self.route = session.route;
        let result = outcome.and_then(|out| match verify(&out) {
            Ok(true) => Ok(out),
            Ok(false) => Err("host rejected evidence"),
            Err(_) => Err("verifier interrupted"),
        });
        if learn {
            let evidence = recorder.finish(self.route, &result);
            let version = match &result {
                Ok(out) => out
                    .candidate
                    .as_ref()
                    .and_then(|recipe| session.accept(recipe, subject)),
                Err(
                    "missing control"
                    | "ambiguous control"
                    | "inconsistent disclosure"
                    | "hidden options"
                    | "missing or ambiguous options"
                    | "unverified quote"
                    | "host rejected evidence"
                    | "unexpected product or origin",
                ) if matches!(session.route, "exact" | "dream" | "wiki") => {
                    session.quarantine();
                    None
                }
                _ => None,
            };
            session.book.record(evidence, version, injected);
            self.save(&session.scope, &session.book, &lease)?;
        }
        result
    }

    pub fn manage(&self, command: &str, scope: &Scope) -> Result<Value> {
        scope.validate()?;
        if command == "catalog" {
            return self.catalog(scope);
        }
        let (mut book, lease) = self.read(scope)?;
        let mut status = "updated";
        match command {
            "inspect" => return Ok(book.inspect()),
            "notes" | "injections" | "wiki" if book.disabled => return Err("memory disabled"),
            "notes" => return Ok(book.notes()),
            "injections" => return Ok(book.history.injections()),
            "wiki" => return Ok(book.history.render(scope)),
            "forget" => {
                self.db.execute("DELETE FROM books_v1 WHERE workspace=? AND identity=? AND origin=? AND capability=?",
                       params![scope.workspace,scope.identity,scope.origin,scope.capability]).map_err(|_|DB_ERROR)?;
                return Ok(json!({"status":"forgotten"}));
            }
            "disable" => {
                book.disabled = true;
                book.history.withdraw();
            }
            "enable" => book.disabled = false,
            "dream" => {
                let before = book.inspect();
                status = if scope.capability == "public-discovery" {
                    "observations"
                } else {
                    book.compile()
                };
                let nonce: String = self
                    .db
                    .query_row("SELECT lower(hex(randomblob(16)))", [], |r| r.get(0))
                    .map_err(|_| DB_ERROR)?;
                let published = if scope.capability == "public-discovery" && !book.disabled {
                    book.history.publish_observed(nonce)
                } else {
                    book.publish(nonce)
                };
                if !published && before == book.inspect() {
                    return Ok(json!({"status":status,"changed":false,"book":before}));
                }
            }
            _ => return Err("unknown memory command"),
        }
        self.save(scope, &book, &lease)?;
        Ok(json!({"status":status,"changed":true,"book":book.inspect()}))
    }

    fn catalog(&self, scope: &Scope) -> Result<Value> {
        let mut stm=self.db.prepare("SELECT origin,book FROM books_v1 WHERE workspace=? AND identity=? AND capability=? ORDER BY origin").map_err(|_|DB_ERROR)?;
        let rows = stm
            .query_map(
                params![scope.workspace, scope.identity, scope.capability],
                |r| -> DbResult<(String, String)> { Ok((r.get(0)?, r.get(1)?)) },
            )
            .map_err(|_| DB_ERROR)?;
        let mut sites = vec![];
        for row in rows {
            let (origin, raw) = row.map_err(|_| DB_ERROR)?;
            let book: Book = serde_json::from_str(&raw).map_err(|_| "invalid memory record")?;
            if scope.capability == "public-discovery" {
                if !book.disabled {
                    let scoped = Scope {
                        origin,
                        ..scope.clone()
                    };
                    if let Some(site) = book.history.site(&scoped) {
                        sites.push(site);
                    }
                }
                continue;
            }
            if let Some(last) = book.active().map(|v| v.last_verified).max() {
                sites.push(
                    json!({"origin":origin,"role":"public-quote","last_verified":last,
                    "verified_paths":book.active().count(),"inputs":["model","spec"],
                    "outputs":["sku","price","version"],"effect":"read"}),
                );
            }
        }
        if scope.capability == "public-discovery" {
            return Ok(knowledge::relations(sites));
        }
        // The harness must still establish that two fresh offers are comparable.
        let relations = if sites.len() < 2 {
            vec![]
        } else {
            vec![json!({
            "type":"alternative_sources","origins":sites.iter().map(|s|&s["origin"]).collect::<Vec<_>>(),
            "requires":["same_model","same_spec","same_price_basis","fresh_evidence"]})]
        };
        Ok(json!({"sites":sites,"relations":relations}))
    }
}
