//! The four layers share the scope and write lease of the parent book.
//! A pointer only addresses the current, independently compiled edition.
use super::{Attempt, Book, Scope, Status, Step, Store, Trace, LIMIT};
use crate::{
    evidence::{Event, Evidence},
    Result,
};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::BTreeSet;

mod observed;
pub(super) use observed::relations;
pub use observed::Observation;

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields, default)]
pub struct Query {
    pub tag: Option<String>,
    pub limit: usize,
    pub budget_bytes: usize,
}

impl Default for Query {
    fn default() -> Self {
        Self {
            tag: None,
            limit: 3,
            budget_bytes: 512,
        }
    }
}

#[derive(Deserialize, Serialize, Default)]
pub(super) struct History {
    serial: u64,
    runs: Vec<Run>,
    edition: Option<Edition>,
}

#[derive(Deserialize, Serialize)]
struct Run {
    #[serde(default)]
    attempts: Vec<Attempt>,
    id: u64,
    time: u64,
    version: Option<u64>,
    evidence: Evidence,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    subject: Option<String>,
    injected: Option<Value>,
}

#[derive(Deserialize, Serialize)]
struct Edition {
    id: String,
    pages: Vec<Page>,
    effect_ready: bool,
}

#[derive(Deserialize, Serialize, PartialEq)]
struct Page {
    #[serde(default)]
    revision: String,
    group: String,
    role: String,
    purpose: String,
    tags: Vec<String>,
    edges: Vec<String>,
    checks: Vec<String>,
    sources: Vec<u64>,
}

impl Page {
    fn retain_sources(&mut self, keep: impl Fn(&u64) -> bool) {
        let previous = self.sources.len();
        self.sources.retain(keep);
        if previous != self.sources.len() {
            // Never let a pointer to withdrawn support resolve against a subset.
            // Chain from the original nonce so re-publication cannot reuse it.
            let seed = json!([self.revision, self.role, self.sources]).to_string();
            self.revision = format!("{:x}", Sha256::digest(seed));
        }
    }
}

impl History {
    pub(super) fn next_id(&self) -> u64 {
        self.serial + 1
    }
    pub(super) fn retire_legacy(&mut self) {
        self.withdraw();
        for run in &mut self.runs {
            run.subject = None;
        }
    }

    pub(super) fn options_revision(&self) -> Option<String> {
        self.edition
            .as_ref()?
            .pages
            .iter()
            .find(|p| p.role == "options")
            .map(|p| p.revision.clone())
    }

    fn append(
        &mut self,
        evidence: Evidence,
        version: Option<u64>,
        injected: Option<Value>,
        attempts: Vec<Attempt>,
    ) {
        self.serial += 1;
        self.runs.push(Run {
            id: self.serial,
            time: super::now(),
            version,
            evidence,
            subject: None,
            injected,
            attempts,
        });
        if self.runs.len() > LIMIT {
            let evicted = self.runs.remove(0);
            if let Some(edition) = &mut self.edition {
                for page in &mut edition.pages {
                    page.retain_sources(|id| *id != evicted.id);
                }
                edition.pages.retain(|p| !p.sources.is_empty());
            }
            self.prune_edges();
        }
    }

    // Remove dangling references on the same write that revoked the card.
    // Edges are resolved from the current edition, never from a cached pointer.
    fn prune_edges(&mut self) {
        if let Some(e) = self.edition.as_mut() {
            if e.pages.is_empty() {
                self.withdraw();
                return;
            }
            let roles: BTreeSet<_> = e.pages.iter().map(|p| p.role.clone()).collect();
            for page in &mut e.pages {
                page.edges.retain(|target| roles.contains(target));
            }
        }
    }

    pub(super) fn revoke_dependencies(&mut self, usable: &BTreeSet<u64>, traces: &[Trace]) {
        if let Some(e) = self.edition.as_mut() {
            let live: BTreeSet<_> = traces
                .iter()
                .filter(|t| !t.inferred && usable.contains(&t.version))
                .filter_map(|t| t.run)
                .collect();
            for page in &mut e.pages {
                if matches!(page.role.as_str(), "quote" | "options") {
                    page.retain_sources(|id| live.contains(id));
                }
            }
            e.pages.retain(|p| !p.sources.is_empty());
            if e.effect_ready {
                let current = e.pages.iter().find(|p| p.role == "options");
                let support = self
                    .runs
                    .iter()
                    .filter(|r| current.is_some_and(|p| p.sources.contains(&r.id)))
                    .collect::<Vec<_>>();
                e.effect_ready = independent_effect(&support, traces);
            }
            self.prune_edges();
        }
    }

    pub(super) fn withdraw(&mut self) {
        self.edition = None;
    }
    pub(super) fn ready(&self) -> bool {
        self.edition.as_ref().is_some_and(|e| e.effect_ready)
    }

    fn pointer(scope: &Scope, _edition: &Edition, page: &Page) -> String {
        let seed = json!([scope, page.revision, page.role]).to_string();
        let digest = format!("{:x}", Sha256::digest(seed));
        format!("pr:{}", &digest[..32])
    }

    /// Only published cards may satisfy a requirement. The caller checks the
    /// discovery scope and read policy before consulting this edition.
    pub(super) fn match_card(
        &self,
        scope: &Scope,
        role: &str,
        fields: &[String],
    ) -> Option<String> {
        let edition = self.edition.as_ref()?;
        let page = edition.pages.iter().find(|page| {
            page.role == role && fields.iter().all(|field| page.tags.contains(field))
        })?;
        Some(Self::pointer(scope, edition, page))
    }

    pub(super) fn index(&self, scope: &Scope, q: &Query) -> Result<Value> {
        if !(1..=8).contains(&q.limit)
            || !(16..=4096).contains(&q.budget_bytes)
            || q.tag.as_ref().is_some_and(|t| t.is_empty() || t.len() > 64)
        {
            return Err("invalid context budget or tag");
        }
        let mut groups = vec![];
        if let Some(edition) = &self.edition {
            for page in &edition.pages {
                if q.tag
                    .as_ref()
                    .is_some_and(|t| t != &page.group && t != &page.role && !page.tags.contains(t))
                {
                    continue;
                }
                let entry = json!({"group":page.group,"purpose":page.purpose,"pointer":Self::pointer(scope,edition,page)});
                groups.push(entry);
                if json!({"groups":groups}).to_string().len() > q.budget_bytes {
                    groups.pop();
                }
                if groups.len() == q.limit {
                    break;
                }
            }
        }
        Ok(json!({"groups":groups}))
    }

    fn page(&self, scope: &Scope, edition: &Edition, page: &Page) -> Value {
        let mut card = json!(page);
        card["pointer"] = json!(Self::pointer(scope, edition, page));
        card["dependencies"] = json!(edition
            .pages
            .iter()
            .filter(|other| page.edges.contains(&other.role))
            .map(|other| json!({"role":other.role, "pointer":Self::pointer(scope,edition,other)}))
            .collect::<Vec<_>>());
        card["versions"] = json!(self
            .runs
            .iter()
            .filter(|r| page.sources.contains(&r.id))
            .filter_map(|r| r.version)
            .collect::<BTreeSet<_>>());
        let examples: Vec<_> = self
            .runs
            .iter()
            .filter(|r| page.sources.contains(&r.id))
            .map(|r| &r.evidence)
            .collect();
        card["observations"] = json!(examples.len());
        if scope.capability == "public-discovery" {
            self.decorate(page, &mut card);
        } else {
            // Derive the observed variation from source runs, never a fixed number of clicks.
            let depth = |e: &&Evidence| e.steps.iter().filter(|s| **s == Step::NextPage).count();
            card["observed"] = match page.role.as_str() {
                "pagination" | "results" => json!({
                    "min_next":examples.iter().map(depth).min(),
                    "max_next":examples.iter().map(depth).max(),
                    "paged":examples.iter().filter(|e|e.paginated).count()
                }),
                "options" | "detail" => json!({
                    "linked_openings":examples.iter().filter(|e|e.linked_options).count(),
                    "via_capacity":examples.iter().filter(|e|e.steps.contains(&Step::ChooseCapacity)).count()
                }),
                "quote" => {
                    json!({"sku_or_version_changed":examples.iter().filter(|e|e.quote_changed).count()})
                }
                _ => {
                    json!({"reached_detail":examples.iter().filter(|e|e.steps.contains(&Step::OpenModel)).count()})
                }
            };
        }
        card["last_verified"] = json!(self
            .runs
            .iter()
            .rev()
            .find(|r| page.sources.contains(&r.id))
            .map(|r| r.time));
        card
    }

    pub(super) fn render(&self, scope: &Scope) -> Value {
        match &self.edition {
            None => json!({"pages":[],"effect_ready":false}),
            Some(e) => json!({"origin":scope.origin,"capability":scope.capability,"edition":e.id,
                "effect_ready":e.effect_ready,"pages":e.pages.iter().map(|p|self.page(scope,e,p)).collect::<Vec<_>>()}),
        }
    }

    pub(super) fn injections(&self) -> Value {
        json!(self
            .runs
            .iter()
            .filter_map(|r| r
                .injected
                .as_ref()
                .map(|index| json!({"run":r.id,"index":index,
                    "acknowledged":matches!(r.evidence.events.first(), Some(Event::Context{acknowledged:true}))})))
            .collect::<Vec<_>>())
    }
}

impl Book {
    pub(super) fn merge_note(&mut self, mut history: History) -> Result<()> {
        let failed = history
            .runs
            .pop()
            .filter(|r| r.evidence.outcome == "failed" && r.version.is_none())
            .ok_or(super::DB_ERROR)?;
        self.record(failed.evidence, None, failed.injected, failed.attempts);
        Ok(())
    }

    pub(super) fn record(
        &mut self,
        evidence: Evidence,
        version: Option<u64>,
        injected: Option<Value>,
        attempts: Vec<Attempt>,
    ) {
        self.history.append(evidence, version, injected, attempts);
        let cutoff = self.history.serial.saturating_sub(LIMIT as u64);
        self.traces.retain(|t| t.run.is_some_and(|id| id > cutoff));
        self.refresh_support();
    }

    pub(super) fn notes(&self) -> Value {
        // Negative outcomes remain inspectable without being promoted to recipes.
        json!(self.history.runs.iter().map(|r|{
            if r.subject.is_some() {return r.observation_note();}
            let v=self.versions.iter().find(|v|Some(v.id)==r.version);
            json!({"run":r.id,"outcome":r.evidence.outcome,"route":r.evidence.route,
                "steps":r.evidence.steps,"version":r.version,"attempts":r.attempts,
                "path":v.map(|v|&v.steps),
                "reusable":v.is_some_and(|v|v.status==Status::Active) && r.evidence.outcome=="verified",
                "effects":{"options_opened":r.evidence.options_opened,"quote_changed":r.evidence.quote_changed,
                    "paginated":r.evidence.paginated,"linked_options":r.evidence.linked_options}})
        }).collect::<Vec<_>>())
    }

    pub(super) fn publish(&mut self, nonce: String) -> bool {
        use Step::*;
        if self.disabled {
            return false;
        }
        // The verified prefix is independent of a later disclosure rule.
        // A quarantined disclosure may still prove a successful search.
        let prefix: Vec<_> = self
            .history
            .runs
            .iter()
            .filter(|r| {
                r.evidence.outcome == "verified" && self.traces.iter().any(|t| t.run == Some(r.id))
            })
            .collect();
        let verified: Vec<_> = prefix
            .iter()
            .copied()
            .filter(|r| {
                self.traces
                    .iter()
                    .any(|t| t.run == Some(r.id) && !t.inferred)
                    && self
                        .versions
                        .iter()
                        .any(|v| v.status.usable() && Some(v.id) == r.version)
            })
            .collect();
        let mut pages = vec![];
        let mut add = |group: &str,
                       role: &str,
                       purpose: &str,
                       tags: &[&str],
                       edges: &[&str],
                       checks: &[&str],
                       supports: fn(&Evidence) -> bool| {
            let pool = if matches!(role, "options" | "quote") {
                &verified
            } else {
                &prefix
            };
            let sources: Vec<_> = pool
                .iter()
                .filter(|r| supports(&r.evidence))
                .map(|r| r.id)
                .collect();
            if sources.is_empty() {
                return;
            }
            let strings =
                |values: &[&str]| values.iter().map(|x| x.to_string()).collect::<Vec<_>>();
            pages.push(Page {
                revision: String::new(),
                group: group.into(),
                role: role.into(),
                purpose: purpose.into(),
                tags: strings(tags),
                edges: strings(edges),
                checks: strings(checks),
                sources,
            });
        };
        // These are controlled terms. Page text never becomes an instruction.
        add(
            "pricing",
            "quote",
            "读取当前规格的报价",
            &["price", "sku", "read"],
            &[],
            &["型号与规格一致", "读取当前页面的新报价和版本"],
            |e| e.steps.contains(&SelectSpec),
        );
        add(
            "product",
            "options",
            "在商品详情切换规格",
            &["spec", "variant"],
            &["quote"],
            &["同一商品", "操作后规格组从隐藏变为可见", "核验实际选中项"],
            |e| e.options_opened,
        );
        add(
            "catalog",
            "results",
            "在搜索结果中定位目标型号",
            &["search", "model"],
            &["detail"],
            &["型号链接唯一", "避免取列表第一项"],
            |e| e.steps.contains(&OpenModel),
        );
        add(
            "catalog",
            "search",
            "提交型号查询",
            &["search"],
            &["results"],
            &["绑定当前查询参数"],
            |e| e.steps.contains(&Search),
        );
        add(
            "product",
            "detail",
            "核对商品身份和可用规格入口",
            &["model", "spec"],
            &["options"],
            &["核对当前来源和型号"],
            |e| e.steps.contains(&OpenModel),
        );
        add(
            "catalog",
            "pagination",
            "保持查询条件并浏览下一页",
            &["search", "next_page"],
            &["results"],
            &[
                "当前页没有唯一目标",
                "查询保持不变",
                "重复结果或超过五次翻页时停止",
            ],
            |e| e.paginated,
        );
        if pages.iter().any(|p| p.role == "pagination") {
            if let Some(list) = pages.iter_mut().find(|p| p.role == "results") {
                list.edges.push("pagination".into());
            }
        }
        let roles: BTreeSet<_> = pages.iter().map(|p| p.role.clone()).collect();
        for p in &mut pages {
            p.edges.retain(|r| roles.contains(r));
        }
        self.history.install(
            pages,
            independent_effect(&verified, &self.traces),
            nonce,
            false,
        )
    }
}

fn independent_effect(verified: &[&Run], traces: &[Trace]) -> bool {
    verified
        .iter()
        .filter(|r| {
            r.evidence.linked_options
                && r.evidence.options_opened
                && r.evidence.quote_changed
                && !r.evidence.steps.contains(&Step::ChooseCapacity)
        })
        .filter_map(|r| traces.iter().find(|t| t.run == Some(r.id) && !t.inferred))
        .map(|t| &t.subject)
        .collect::<BTreeSet<_>>()
        .len()
        >= 3
}

impl History {
    fn install(
        &mut self,
        mut pages: Vec<Page>,
        effect_ready: bool,
        nonce: String,
        discovery: bool,
    ) -> bool {
        if pages.is_empty() {
            return self.edition.take().is_some();
        }
        // A role pointer outlives unrelated changes. A withdrawn role always
        // gets a fresh nonce even if its evidence is byte-for-byte identical.
        for p in &mut pages {
            let same = self.edition.as_ref().and_then(|e| {
                e.pages.iter().find(|old| {
                    old.role == p.role
                        && old.group == p.group
                        && old.purpose == p.purpose
                        && old.tags == p.tags
                        && old.checks == p.checks
                        && (discovery || old.sources == p.sources)
                })
            });
            p.revision = same.map_or_else(|| nonce.clone(), |old| old.revision.clone());
        }
        if self
            .edition
            .as_ref()
            .is_some_and(|e| e.pages == pages && e.effect_ready == effect_ready)
        {
            return false;
        }
        self.edition = Some(Edition {
            id: nonce,
            pages,
            effect_ready,
        });
        true
    }
}

impl Store {
    /// Always re-read the current scope. A previously issued index is not a grant.
    pub fn inject(&self, scope: &Scope, q: &Query) -> Result<Value> {
        let (book, _) = self.read(scope)?;
        if book.disabled {
            return Err("memory disabled");
        }
        book.history.index(scope, q)
    }
    pub fn resolve(&self, scope: &Scope, pointer: &str) -> Result<Value> {
        let (book, _) = self.read(scope)?;
        let h = &book.history;
        if !book.disabled {
            if let Some(e) = &h.edition {
                if let Some(p) = e
                    .pages
                    .iter()
                    .find(|p| History::pointer(scope, e, p) == pointer)
                {
                    return Ok(h.page(scope, e, p));
                }
            }
        }
        Err("unknown or stale pointer")
    }
    pub fn evidence(&self, scope: &Scope, id: u64) -> Result<Value> {
        let (book, _) = self.read(scope)?;
        if !book.disabled {
            if let Some(r) = book.history.runs.iter().find(|r| r.id == id) {
                let mut result = json!(r);
                result.as_object_mut().unwrap().remove("subject");
                return Ok(result);
            }
        }
        Err("evidence unavailable")
    }
}
