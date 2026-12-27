//! Read-only host observations share the same lease, evidence retention,
//! publication, pointer checks and controls as executable recipes.
use super::{Event, Evidence, History, Page, Run, Scope, Step, Store};
use crate::{
    discovery::{infer, Fingerprint, Node, Role},
    evidence::{Reason, Verification},
    memory::DB_ERROR,
    Result,
};
use serde::Deserialize;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::collections::BTreeSet;

/// The trusted host supplies ephemeral visible nodes and an independent verdict.
/// No input field can provide a predicted page role, relation or executable path.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Observation {
    scope: Scope,
    subject: String,
    verified: bool,
    snapshots: Vec<Vec<Node>>,
    actions: Vec<Step>,
}

impl Store {
    pub fn observe(&self, input: Observation) -> Result<Value> {
        let Observation {
            scope,
            subject,
            verified,
            snapshots,
            actions,
        } = input;
        let subject = subject.trim();
        if scope.capability != "public-discovery"
            || subject.is_empty()
            || subject.len() > 256
            || !(1..=12).contains(&snapshots.len())
            || actions.len() > 32
        {
            return Err("invalid observation");
        }
        let (mut book, lease) = self.read(&scope)?;
        if book.disabled {
            return Err("memory disabled");
        }
        let salt: String = self
            .db
            .query_row("SELECT salt FROM config_v1 WHERE id=1", [], |r| r.get(0))
            .map_err(|_| DB_ERROR)?;
        let key = format!(
            "{:x}",
            Sha256::digest(serde_json::to_vec(&(salt, &scope, subject)).map_err(|_| DB_ERROR)?)
        );
        let mut events = Vec::new();
        for (position, nodes) in snapshots.iter().enumerate() {
            let mut fingerprint = infer(nodes)?;
            // A rating or offer in a recommendation on an earlier search page
            // cannot substantiate a claim about the selected object.
            if position + 1 < snapshots.len() {
                fingerprint
                    .roles
                    .retain(|r| matches!(r, Role::Search | Role::Results));
            }
            events.push(Event::Surface { fingerprint });
        }
        // Bind the last page to a unique visible target even if the caller accepted a decoy.
        let verified = verified
            && snapshots.last().is_some_and(|nodes| {
                nodes
                    .iter()
                    .filter(|n| n.role == "heading" && n.name.trim() == subject)
                    .count()
                    == 1
            });
        let (outcome, reason, verification) = if verified {
            (
                "verified",
                Reason::ObservationVerified,
                Verification::Accepted,
            )
        } else {
            ("failed", Reason::VerifierRejected, Verification::Rejected)
        };
        events.push(Event::Terminal {
            reason,
            verification,
        });
        let evidence = Evidence {
            events,
            steps: actions,
            route: "observation".into(),
            outcome: outcome.into(),
            ..Default::default()
        };
        let history = &mut book.history;
        history.append(evidence, None, None, vec![]);
        let run = history.runs.last_mut().ok_or(DB_ERROR)?;
        run.subject = Some(key);
        let note = run.observation_note();
        let observed = run.roles();
        // Loss of a role, or expiry of its last independent support,
        // withdraws that role only. Never publish a new role during a visit.
        if let Some(edition) = history.edition.as_mut() {
            edition.pages.retain(|p| {
                let still_present = !verified || observed.iter().any(|role| label(*role) == p.role);
                let subjects = history
                    .runs
                    .iter()
                    .filter(|r| p.sources.contains(&r.id))
                    .filter_map(|r| r.subject.as_ref())
                    .collect::<BTreeSet<_>>();
                still_present && subjects.len() >= 2
            });
        }
        history.prune_edges();
        // A transition can lose support before either endpoint does. A
        // rejected observation may also evict the last independent witness.
        if let Some(edition) = history.edition.as_mut() {
            let endpoints: Vec<_> = edition
                .pages
                .iter()
                .map(|p| (p.role.clone(), p.sources.clone()))
                .collect();
            for page in &mut edition.pages {
                page.edges.retain(|to| {
                    let Some((_, sources)) = endpoints.iter().find(|(role, _)| role == to) else {
                        return false;
                    };
                    independent_transition(
                        history.runs.iter().filter(|run| {
                            page.sources.contains(&run.id) && sources.contains(&run.id)
                        }),
                        &page.role,
                        to,
                    )
                });
            }
        }
        self.save(&scope, &book, &lease)?;
        Ok(note)
    }
}

fn independent_transition<'a>(runs: impl Iterator<Item = &'a Run>, from: &str, to: &str) -> bool {
    let seen = |screen: &Fingerprint, role: &str| screen.roles.iter().any(|r| label(*r) == role);
    runs.filter(|run| {
        run.screens()
            .zip(run.screens().skip(1))
            .any(|(before, after)| seen(before, from) && !seen(before, to) && seen(after, to))
    })
    .filter_map(|r| r.subject.as_ref())
    .collect::<BTreeSet<_>>()
    .len()
        >= 2
}

impl Run {
    fn screens(&self) -> impl Iterator<Item = &Fingerprint> {
        self.evidence.events.iter().filter_map(|e| match e {
            Event::Surface { fingerprint } => Some(fingerprint),
            _ => None,
        })
    }
    fn roles(&self) -> BTreeSet<Role> {
        self.screens()
            .flat_map(|s| s.roles.iter().copied())
            .collect()
    }
    pub(super) fn observation_note(&self) -> Value {
        json!({"run":self.id,"route":"observation","outcome":self.evidence.outcome,
            "steps":self.evidence.steps,"screens":self.screens().map(|s|&s.roles).collect::<Vec<_>>(),
            "reusable":false})
    }
}

// This vocabulary specifies how a detected role may be used. It never maps
// a hostname to a capability, nor does a page's own prose become a command.
fn label(role: Role) -> &'static str {
    match role {
        Role::Search => "search",
        Role::Results => "results",
        Role::Detail => "detail",
        Role::Reviews => "reviews",
        Role::Specs => "specs",
        Role::Quote => "quote",
    }
}
fn semantics(role: Role) -> (&'static str, &'static str, &'static str) {
    match role {
        Role::Search => ("catalog", "提交商品查询", "核对查询条件"),
        Role::Results => ("catalog", "查找对应型号", "目标链接唯一"),
        Role::Detail => ("product", "核对商品型号", "核对当前商品标题"),
        Role::Reviews => ("reviews", "读取用户评价和评分", "核对商品和独立评论条目"),
        Role::Specs => ("specs", "读取技术参数和净重", "核对商品、属性名和计量单位"),
        Role::Quote => (
            "quote",
            "读取当前商品报价",
            "核对商品、规格、币种和含税口径",
        ),
    }
}
fn outputs(role: &str) -> &'static [&'static str] {
    match role {
        "reviews" => &["ratings", "comments"],
        "specs" => &["model", "mass", "attributes"],
        "quote" => &["price", "currency"],
        _ => &[],
    }
}

impl History {
    // Each role has its own contiguous evidence window. Losing reviews does
    // not reset independently observed pricing, but old reviews cannot vote a
    // missing section back in when it next appears.
    pub(in crate::memory) fn publish_observed(&mut self, nonce: String) -> bool {
        let accepted: Vec<_> = self
            .runs
            .iter()
            .rev()
            .filter(|r| r.evidence.outcome == "verified" && r.subject.is_some())
            .map(|r| (r, r.roles()))
            .collect();
        let roles = accepted
            .first()
            .map(|(_, roles)| roles.clone())
            .unwrap_or_default();
        let mut pages = vec![];
        for role in roles {
            let window: Vec<_> = accepted
                .iter()
                .take_while(|(_, roles)| roles.contains(&role))
                .map(|(r, _)| *r)
                .collect();
            let subjects: BTreeSet<_> = window.iter().filter_map(|r| r.subject.as_ref()).collect();
            if subjects.len() < 2 {
                continue;
            }
            let (group, purpose, check) = semantics(role);
            let mut edges = vec![];
            for to in accepted.first().into_iter().flat_map(|(_, roles)| roles) {
                let overlap = window
                    .iter()
                    .copied()
                    .take_while(|r| r.roles().contains(to));
                if independent_transition(overlap, label(role), label(*to)) {
                    edges.push(label(*to).to_owned());
                }
            }
            pages.push(Page {
                revision: String::new(),
                group: group.into(),
                purpose: purpose.into(),
                role: label(role).into(),
                tags: outputs(label(role)).iter().map(|v| v.to_string()).collect(),
                checks: vec![check.into()],
                edges,
                sources: window.iter().rev().map(|r| r.id).collect(),
            });
        }
        self.install(pages, false, nonce, true)
    }

    pub(super) fn decorate(&self, page: &Page, card: &mut Value) {
        let mut subjects = BTreeSet::new();
        let mut together = BTreeSet::new();
        for r in self.runs.iter().filter(|r| page.sources.contains(&r.id)) {
            subjects.insert(&r.subject);
            for s in r
                .screens()
                .filter(|s| s.roles.iter().any(|r| label(*r) == page.role))
            {
                together.extend(s.roles.iter().map(|r| label(*r)).filter(|name| {
                    *name != page.role
                        && self.edition.as_ref().is_some_and(|e| {
                            e.pages
                                .iter()
                                .any(|p| p.role == *name && p.sources.contains(&r.id))
                        })
                }));
            }
        }
        card["observed"] = json!({"distinct_subjects":subjects.len(),"same_screen":together});
        card["effect"] = json!("read");
    }

    pub(in crate::memory) fn site(&self, scope: &Scope) -> Option<Value> {
        let edition = self.edition.as_ref()?;
        let cards: Vec<_> = edition.pages.iter()
            .filter(|p| !outputs(&p.role).is_empty())
            .map(|p| {
                json!({
                    "role":p.role, "purpose":p.purpose, "pointer":History::pointer(scope,edition,p),
                    "inputs":["model"],"outputs":outputs(&p.role),"effect":"read",
                    "observations":p.sources.len(),
                    "last_verified":self.runs.iter().rev().find(|r|p.sources.contains(&r.id)).map(|r|r.time)
                })
            }).collect();
        (!cards.is_empty()).then(|| json!({"origin":scope.origin,"capabilities":cards}))
    }
}

/// A relation is a conditional suggestion. This path never copies data to
/// another host or makes a statement about the authority of its content.
pub(in crate::memory) fn relations(sites: Vec<Value>) -> Value {
    let mut links = vec![];
    for (i, a) in sites.iter().enumerate() {
        for b in &sites[i + 1..] {
            for x in a["capabilities"].as_array().into_iter().flatten() {
                for y in b["capabilities"].as_array().into_iter().flatten() {
                    let left =
                        json!({"origin":a["origin"],"role":x["role"],"pointer":x["pointer"]});
                    let right =
                        json!({"origin":b["origin"],"role":y["role"],"pointer":y["pointer"]});
                    let kind = if x["role"] == y["role"] {
                        "alternative"
                    } else {
                        "complementary"
                    };
                    let checks = if kind == "alternative" && x["role"] == "quote" {
                        vec![
                            "same_model",
                            "same_spec",
                            "same_price_basis",
                            "fresh_evidence",
                        ]
                    } else {
                        vec!["same_model", "fresh_evidence"]
                    };
                    links.push(json!({"type":kind,"from":left,"to":right,"requires":checks}));
                    for (src, dst, from, to) in [(x, y, &left, &right), (y, x, &right, &left)] {
                        if src["outputs"]
                            .as_array()
                            .is_some_and(|v| v.iter().any(|field| field == "model"))
                            && dst["inputs"]
                                .as_array()
                                .is_some_and(|v| v.iter().any(|field| field == "model"))
                        {
                            links.push(json!({"type":"handoff","from":from,"to":to,"field":"model",
                                "requires":["verified_model","allowed_transfer","recheck_target"]}));
                        }
                    }
                }
            }
        }
    }
    // Relationship revisions depend on both current card pointers. A role
    // which returns under a new pointer cannot restore the prior relationship.
    for link in &mut links {
        let revision = format!("{:x}", Sha256::digest(link.to_string()));
        link["revision"] = json!(&revision[..32]);
    }
    json!({"sites":sites,"relations":links})
}
