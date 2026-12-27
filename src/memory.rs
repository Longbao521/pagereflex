//! Bounded local memory for public, read-only lookups. No transaction is held
//! while the browser is active. A concurrent edit invalidates the write lease.
use super::{
    dream, lookup_inner, safe_label, Host, Job, Outcome, Recipe, Result, Scope, Selection, Step,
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
mod lifecycle;
#[cfg(test)]
mod tests;
pub use coverage::PlanRequest;
pub use knowledge::{Observation, Query};
use lifecycle::{Attempt, Binding, Counterexample};
use std::collections::BTreeSet;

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
    #[serde(default)]
    independent_subjects: usize,
    #[serde(default)]
    replaces: Option<u64>,
    #[serde(default)]
    reason: Option<String>,
}

#[derive(Serialize, Deserialize, Clone, Copy, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
enum Status {
    Candidate,
    Active,
    Suspect,
    Quarantined,
    Superseded,
}

impl Status {
    fn usable(self) -> bool {
        matches!(self, Self::Active | Self::Candidate)
    }
    fn live(self) -> bool {
        self.usable() || self == Self::Suspect
    }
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
    #[serde(default)]
    revision: u64,
    #[serde(default)]
    replaces: Option<u64>,
    #[serde(default)]
    dependencies: BTreeSet<u64>,
    #[serde(default)]
    sources: Vec<u64>,
    rule: dream::Rule,
    steps: Vec<Step>,
    hits: u64,
    status: Status,
}

#[derive(Default, Serialize, Deserialize)]
struct Book {
    #[serde(default)]
    schema: u8,
    #[serde(default)]
    generation: String,
    #[serde(default)]
    rule_serial: u64,
    #[serde(default)]
    relearn_after: u64,
    #[serde(default)]
    counterexamples: Vec<Counterexample>,
    #[serde(default)]
    block_overflow: bool,
    disabled: bool,
    serial: u64,
    versions: Vec<Version>,
    traces: Vec<Trace>,
    learned: Option<Generalization>,
    #[serde(default)]
    history: knowledge::History,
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
                row["sources"] = json!(self
                    .traces
                    .iter()
                    .filter(|t| t.version == v.id && !t.inferred)
                    .filter_map(|t| t.run)
                    .collect::<Vec<_>>());
                // Laplace-smoothed empirical verification rate, not model confidence.
                row["confidence"] = json!(
                    (v.verified as f64 + 1.0) / (v.verified as f64 + v.failures as f64 + 2.0)
                );
                row
            })
            .collect();
        json!({"schema":self.schema,"disabled":self.disabled,"versions":versions,
               "counterexamples":self.counterexamples,"block_overflow":self.block_overflow,
               "traces":self.traces.len(),"generalization":self.learned})
    }

    fn supported(&self) -> impl Iterator<Item = &Version> {
        self.versions.iter().filter(|v| {
            v.status.usable()
                && !self.disabled
                && self.traces.iter().any(|t| t.version == v.id && !t.inferred)
        })
    }
}

pub(crate) struct Session {
    scope: Scope,
    policy: Policy,
    book: Book,
    route: &'static str,
    version: Option<u64>,
    labels: Vec<String>,
    binding: Option<Binding>,
    attempts: Vec<Attempt>,
    replaced: Option<u64>,
}

impl Session {
    fn note(&mut self, source: &str, version: Option<u64>, reason: &str) {
        self.attempts.push(Attempt {
            source: source.to_owned(),
            version,
            multiple: self.labels.len() > 1,
            rule_revision: self
                .book
                .learned
                .as_ref()
                .filter(|_| source == "dream")
                .map(|g| g.revision),
            card_revision: self
                .book
                .history
                .options_revision()
                .filter(|_| source == "wiki"),
            expected: None,
            reason: reason.to_owned(),
        });
    }

    pub(crate) fn resolve(&mut self, view: &crate::View) -> Option<Recipe> {
        self.labels.clone_from(&view.expanders);
        self.route = "structure";
        let history = !self.book.disabled
            && matches!(self.policy, Policy::Exact | Policy::Dream | Policy::Wiki);
        let wiki = history && self.policy == Policy::Wiki && self.book.history.ready();
        let mut prior = None;
        let target = view.linked_target();
        if history {
            // Record rejected aliases too. A result produced after rediscovery
            // belongs to the new path, never to the contradicted one.
            let candidates: Vec<_> = self
                .book
                .versions
                .iter()
                .filter(|v| v.status.live() && self.labels.contains(&v.picker))
                .map(|v| v.id)
                .collect();
            for id in candidates {
                let v = self.book.versions.iter().find(|v| v.id == id)?;
                if target.is_some_and(|t| {
                    t.name == v.picker
                        && (t.effect == "capacity") == v.steps.contains(&Step::ChooseCapacity)
                }) {
                    self.version = Some(id);
                    if v.status == Status::Active {
                        prior = Some(v.steps.clone());
                    } else {
                        self.note("exact", Some(id), "needs_independent_verification");
                    }
                } else {
                    self.replaced = Some(id);
                    self.note(
                        "exact",
                        Some(id),
                        if target.is_some() {
                            "binding_changed"
                        } else {
                            "missing_binding"
                        },
                    );
                }
            }
        }
        let Some(target) = target else {
            if wiki {
                self.note("wiki", self.replaced, "missing_binding");
            }
            if history && self.policy == Policy::Dream && self.book.learned.is_some() {
                self.note("dream", None, "missing_binding");
            }
            self.route = "abstain";
            return None;
        };
        let name = &target.name;
        let capacity = target.effect == "capacity";
        self.route = if self.policy == Policy::Effect {
            "effect"
        } else if wiki && !capacity {
            "wiki"
        } else if self.policy == Policy::Lexical {
            let mut hits = self
                .labels
                .iter()
                .filter(|s| s.contains("规格") || s.contains("版本"));
            if hits.next() == Some(name) && hits.next().is_none() {
                "lexical"
            } else {
                "structure"
            }
        } else if prior.is_some() {
            "exact"
        } else if history && self.policy == Policy::Dream {
            if let Some(g) = self
                .book
                .learned
                .as_ref()
                .filter(|g| g.status == Status::Active)
            {
                let prediction = g.rule.resolve(&self.labels);
                if prediction == Some(name.as_str())
                    && g.steps.contains(&Step::ChooseCapacity) == capacity
                {
                    "dream"
                } else {
                    let contradiction = prediction.is_some();
                    self.note("dream", None, "rule_not_applicable");
                    if contradiction {
                        self.book.retire_rule();
                    }
                    "structure"
                }
            } else {
                "structure"
            }
        } else {
            "structure"
        };
        if self.route == "structure" {
            return None;
        }
        let mut steps = vec![
            Step::FillModel,
            Step::Search,
            Step::OpenModel,
            Step::OpenOptions,
        ];
        if capacity {
            steps.push(Step::ChooseCapacity);
        }
        steps.push(Step::SelectSpec);
        Some(Recipe {
            scope: self.scope.clone(),
            picker: name.clone(),
            steps: prior.unwrap_or(steps),
        })
    }

    /// Run unconditionally before model selection or dispatch, even for a
    /// disabled book or a diagnostic arm that does not use positive memory.
    pub(crate) fn guard(&mut self, _detail: &crate::View, target: &crate::Target) -> Result<()> {
        let binding = Binding::new(&target.name, target.effect == "capacity");
        let blocked = self.book.blocks(&binding);
        self.binding = Some(binding);
        self.note(
            self.route,
            self.version,
            if blocked { "blocked_binding" } else { "bound" },
        );
        if let Some(attempt) = self.attempts.last_mut() {
            attempt.expected = Some(target.effect.clone());
        }
        if blocked {
            return Err("blocked binding");
        }
        Ok(())
    }

    pub(crate) fn needs_choice(&self) -> bool {
        self.policy == Policy::Off && self.labels.len() > 1
    }

    pub(crate) fn missed(&mut self) {
        self.note(self.route, self.version, "path_miss");
        self.route = "structure";
    }

    fn accept(&mut self, recipe: &Recipe, subject: String) -> Option<u64> {
        if let Some(g) = &mut self.book.learned {
            if self.route == "dream" {
                g.hits += 1;
            } else if g.status == Status::Active
                && g.rule.resolve(&self.labels) != Some(recipe.picker.as_str())
            {
                self.book.retire_rule();
            }
        }
        if self.labels.len() > 9 || !self.labels.iter().all(|s| safe_label(s)) {
            return None;
        }
        let others = self
            .labels
            .iter()
            .filter(|l| **l != recipe.picker)
            .cloned()
            .collect();
        Some(self.book.remember(
            recipe,
            subject,
            others,
            matches!(self.route, "dream" | "wiki"),
            self.replaced,
        ))
    }

    fn fail(&mut self, reason: &str, contradiction: Option<Step>) {
        if let (Some(binding), Some(step)) = (&self.binding, contradiction) {
            self.book
                .contradict(binding.clone(), self.version, self.route == "dream", step);
            if let Some(attempt) = self.attempts.last_mut() {
                attempt.reason = if reason == "wrong disclosure effect" {
                    "wrong_effect"
                } else {
                    "wrong_product_or_origin"
                }
                .into();
            }
            return;
        }
        match reason {
            "missing disclosure capability" => {
                for version in self.book.versions.iter_mut().filter(|v| v.status.live()) {
                    version.status = Status::Superseded;
                    version.reason = Some("capability_removed".into());
                }
                self.book.retire_rule();
                self.book.refresh_support();
                self.note("structure", None, "capability_removed");
            }
            "unverified quote" | "host rejected evidence" => {
                // Without a proven wrong effect, require revalidation and
                // never train a cross-object ban from an opaque verifier.
                if let Some(v) = self
                    .book
                    .versions
                    .iter_mut()
                    .find(|v| Some(v.id) == self.version)
                {
                    v.status = Status::Suspect;
                    v.reason = Some("needs_revalidation".into());
                    v.failures += 1;
                }
                if self.route == "dream" {
                    self.book.retire_rule();
                }
                self.book.refresh_support();
                self.note(self.route, self.version, "needs_revalidation");
            }
            _ => {}
        }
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
        let mut db = Connection::open_with_flags(
            path,
            OpenFlags::SQLITE_OPEN_READ_WRITE
                | OpenFlags::SQLITE_OPEN_CREATE
                | OpenFlags::SQLITE_OPEN_NOFOLLOW,
        )
        .map_err(|_| DB_ERROR)?;
        db.busy_timeout(std::time::Duration::from_secs(5))
            .map_err(|_| DB_ERROR)?;
        db.execute_batch("PRAGMA trusted_schema=OFF; PRAGMA secure_delete=ON;")
            .map_err(|_| DB_ERROR)?;
        // Preserve every v1 row and keep old binaries from executing v2 data.
        // Values are upgraded lazily under the same per-scope write lease.
        let tx = db
            .transaction_with_behavior(rusqlite::TransactionBehavior::Immediate)
            .map_err(|_| DB_ERROR)?;
        let exists = |name: &str| {
            tx.query_row(
                "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name=?)",
                [name],
                |r| r.get::<_, bool>(0),
            )
            .map_err(|_| DB_ERROR)
        };
        if !exists("books_v2")? && exists("books_v1")? {
            tx.execute_batch("ALTER TABLE books_v1 RENAME TO books_v2;")
                .map_err(|_| DB_ERROR)?;
        }
        tx.execute_batch(
            "CREATE TABLE IF NOT EXISTS books_v2 (
              workspace TEXT NOT NULL, identity TEXT NOT NULL, origin TEXT NOT NULL,
              capability TEXT NOT NULL, book TEXT NOT NULL, lease TEXT NOT NULL,
              PRIMARY KEY(workspace,identity,origin,capability));
            CREATE TABLE IF NOT EXISTS config_v1 (id INTEGER PRIMARY KEY, salt TEXT NOT NULL);
            INSERT OR IGNORE INTO config_v1 VALUES(1,hex(randomblob(16)));",
        )
        .map_err(|_| DB_ERROR)?;
        tx.commit().map_err(|_| DB_ERROR)?;
        Ok(Self { db, route: "none" })
    }

    fn read(&self, s: &Scope) -> Result<(Book, Option<String>)> {
        s.validate()?;
        let row: Option<(String,String)>=self.db.query_row(
            "SELECT book,lease FROM books_v2 WHERE workspace=? AND identity=? AND origin=? AND capability=?",
            params![s.workspace,s.identity,s.origin,s.capability],|r|Ok((r.get(0)?,r.get(1)?)))
            .optional().map_err(|_| DB_ERROR)?;
        match row {
            None => Ok((
                Book {
                    schema: 2,
                    generation: self.nonce()?,
                    ..Book::default()
                },
                None,
            )),
            Some((raw, lease)) => {
                let mut book = Book::decode(&raw)?;
                if book.generation.is_empty() {
                    book.generation.clone_from(&lease);
                }
                Ok((book, Some(lease)))
            }
        }
    }

    fn nonce(&self) -> Result<String> {
        self.db
            .query_row("SELECT lower(hex(randomblob(16)))", [], |r| r.get(0))
            .map_err(|_| DB_ERROR)
    }

    fn save(&self, s: &Scope, book: &Book, lease: &Option<String>) -> Result<()> {
        let raw = serde_json::to_string(book).map_err(|_| DB_ERROR)?;
        let updated = if let Some(token) = lease {
            self.db.execute(
                "UPDATE books_v2 SET book=?,lease=hex(randomblob(16))
             WHERE workspace=? AND identity=? AND origin=? AND capability=? AND lease=?",
                params![raw, s.workspace, s.identity, s.origin, s.capability, token],
            )
        } else {
            self.db.execute(
                "INSERT OR IGNORE INTO books_v2 VALUES(?,?,?,?,?,hex(randomblob(16)))",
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
        let (mut book, mut lease) = self.read(&job.scope)?;
        if lease.is_none() {
            // Reserve the generation before browsing, so forgetting a previously
            // empty book also invalidates an outstanding first observation.
            self.save(&job.scope, &book, &lease)?;
            (book, lease) = self.read(&job.scope)?;
            if lease.is_none() {
                return Err("memory changed, stale write discarded");
            }
        }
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
            attempts: vec![],
            binding: None,
            replaced: None,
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
        let evidence = recorder.finish(self.route, &result);
        // Only an acknowledged action followed by a contradictory observation
        // can justify a veto. A wrong landing page before disclosure cannot.
        let contradiction = match evidence.events.as_slice() {
            [.., crate::evidence::Event::View {
                after: Some(step), ..
            }, crate::evidence::Event::Terminal {
                reason: crate::evidence::Reason::WrongPage | crate::evidence::Reason::WrongEffect,
                ..
            }] if session.binding.is_some() => Some(*step),
            _ => None,
        };
        if learn || (contradiction.is_some() && !session.book.disabled) {
            let version = match &result {
                Ok(out) => out
                    .candidate
                    .as_ref()
                    .and_then(|recipe| session.accept(recipe, subject)),
                Err(reason) => {
                    session.fail(reason, contradiction);
                    None
                }
            };
            session.book.record(
                evidence,
                version,
                injected,
                std::mem::take(&mut session.attempts),
            );
            match self.save(&session.scope, &session.book, &lease) {
                Err("memory changed, stale write discarded") if contradiction.is_some() => {
                    self.merge_failure(session, contradiction.ok_or(DB_ERROR)?)?;
                }
                res => res?,
            }
        }
        result
    }

    /// Hold the write lock only while merging the veto and its redacted
    /// negative note. No stale positive, browser action or verifier is replayed.
    fn merge_failure(&self, session: Session, step: Step) -> Result<()> {
        let tx = rusqlite::Transaction::new_unchecked(
            &self.db,
            rusqlite::TransactionBehavior::Immediate,
        )
        .map_err(|_| DB_ERROR)?;
        let (mut current, lease) = self.read(&session.scope)?;
        if current.disabled || current.generation != session.book.generation || lease.is_none() {
            return Err("memory changed, stale write discarded");
        }
        let old_rule = session.book.learned.as_ref().map(|g| g.revision);
        let same_rule = old_rule == current.learned.as_ref().map(|g| g.revision);
        current.contradict(
            session.binding.ok_or(DB_ERROR)?,
            session.version,
            session.route == "dream" && same_rule,
            step,
        );
        current.merge_note(session.book.history)?;
        self.save(&session.scope, &current, &lease)?;
        tx.commit().map_err(|_| DB_ERROR)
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
                self.db.execute("DELETE FROM books_v2 WHERE workspace=? AND identity=? AND origin=? AND capability=?",
                       params![scope.workspace,scope.identity,scope.origin,scope.capability]).map_err(|_|DB_ERROR)?;
                return Ok(json!({"status":"forgotten"}));
            }
            "disable" => {
                book.disabled = true;
                book.generation = self.nonce()?;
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
                let nonce = self.nonce()?;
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
        let mut stm=self.db.prepare("SELECT origin,book FROM books_v2 WHERE workspace=? AND identity=? AND capability=? ORDER BY origin").map_err(|_|DB_ERROR)?;
        let rows = stm
            .query_map(
                params![scope.workspace, scope.identity, scope.capability],
                |r| -> DbResult<(String, String)> { Ok((r.get(0)?, r.get(1)?)) },
            )
            .map_err(|_| DB_ERROR)?;
        let mut sites = vec![];
        for row in rows {
            let (origin, raw) = row.map_err(|_| DB_ERROR)?;
            let book = Book::decode(&raw)?;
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
            if let Some(last) = book.supported().map(|v| v.last_verified).max() {
                sites.push(
                    json!({"origin":origin,"role":"public-quote","last_verified":last,
                    "verified_paths":book.supported().filter(|v|v.status==Status::Active).count(),
                    "candidate_paths":book.supported().filter(|v|v.status==Status::Candidate).count(),"inputs":["model","spec"],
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
