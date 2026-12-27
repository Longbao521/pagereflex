//! Select a minimum set of read-only sources. No navigation, automatic trust
//! decisions or task text is persisted by this module.
use super::{Scope, Store, DB_ERROR};
use crate::Result;
use serde::Deserialize;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};

/// The trusted host owns the scope and allowed origins. Only the inner task
/// carries information inferred from the user request.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PlanRequest {
    scope: Scope,
    allowed_origins: Vec<String>,
    task: Task,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Task {
    product: String,
    requirements: Vec<Requirement>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Requirement {
    #[serde(rename = "type")]
    role: String,
    #[serde(default = "one")]
    sources: usize,
    #[serde(default)]
    fields: Vec<String>,
}

fn one() -> usize {
    1
}

impl Task {
    fn validate(&mut self) -> Result<()> {
        if self.product.trim().is_empty()
            || self.product.len() > 256
            || !(1..=3).contains(&self.requirements.len())
        {
            return Err("invalid product or empty requirements");
        }
        let mut roles = BTreeSet::new();
        for req in &mut self.requirements {
            if !matches!(req.role.as_str(), "reviews" | "specs" | "quote")
                || !roles.insert(req.role.as_str())
                || !(1..=8).contains(&req.sources)
                || req.fields.len() > 8
            {
                return Err("invalid evidence requirements");
            }
            for field in &mut req.fields {
                if field.is_empty()
                    || field.len() > 32
                    || !field.bytes().all(|c| c.is_ascii_lowercase() || c == b'_')
                {
                    return Err("invalid evidence field");
                }
                if field == "weight" {
                    *field = "mass".into();
                }
            }
            req.fields.sort();
            req.fields.dedup();
        }
        Ok(())
    }
}

// Distinct browser origins, with one spelling for the default ports. This does
// not assert that different origins are independent publishers.
fn origin_key(origin: &str) -> Result<String> {
    let (protocol, authority) = origin.split_once("://").ok_or("invalid origin")?;
    let (host, port) = if let Some((host, port)) = authority.split_once(':') {
        (host, port.parse::<u16>().map_err(|_| "invalid port")?)
    } else {
        (authority, if protocol == "https" { 443 } else { 80 })
    };
    Ok(format!("{protocol}://{host}:{port}"))
}

// Each state holds the best prefix for capped counts of distinct sources.
// A site contributes at most once to each need. Snapshotting the states per
// iteration prevents counting the same origin twice. At most 9^3 states.
fn minimum(target: &[usize], sites: &[Vec<Option<String>>]) -> Option<Vec<usize>> {
    let mut best = BTreeMap::from([(vec![0; target.len()], Vec::<usize>::new())]);
    for (idx, capabilities) in sites.iter().enumerate() {
        for (mut counts, mut path) in best.clone() {
            for ((count, cap), limit) in counts.iter_mut().zip(capabilities).zip(target) {
                if cap.is_some() && *count < *limit {
                    *count += 1;
                }
            }
            path.push(idx);
            if best
                .get(&counts)
                .is_none_or(|old| (path.len(), &path) < (old.len(), old))
            {
                best.insert(counts, path);
            }
        }
    }
    best.remove(target)
}

impl Store {
    /// The returned bindings are suggestions, valid only while each scoped
    /// pointer still resolves. Recheck live values after the host approves.
    pub fn plan(&self, request: PlanRequest) -> Result<Value> {
        let PlanRequest {
            scope,
            allowed_origins,
            mut task,
        } = request;
        scope.validate()?;
        if scope.capability != "public-discovery" || allowed_origins.len() > 64 {
            return Err("invalid planning scope or origin limit");
        }
        task.validate()?;
        let needs = task.requirements;
        let target: Vec<_> = needs.iter().map(|r| r.sources).collect();
        let mut seen = BTreeSet::new();
        let mut sites = Vec::new();
        // One consistent read for all sites. No quadratic relationship list is needed.
        let tx = self.db.unchecked_transaction().map_err(|_| DB_ERROR)?;
        for origin in &allowed_origins {
            let site = Scope {
                origin: origin.clone(),
                ..scope.clone()
            };
            site.validate()?;
            if !seen.insert(origin_key(origin)?) {
                return Err("duplicate allowed origin");
            }
            let (book, _) = self.read(&site)?;
            let caps = needs
                .iter()
                .map(|r| {
                    if book.disabled {
                        return None;
                    }
                    book.history.match_card(&site, &r.role, &r.fields)
                })
                .collect::<Vec<_>>();
            sites.push(caps);
        }
        tx.commit().map_err(|_| DB_ERROR)?;

        let mut gaps = vec![];
        for (i, r) in needs.iter().enumerate() {
            let available = sites.iter().filter(|s| s[i].is_some()).count();
            if available < r.sources {
                gaps.push(json!({"type":r.role,"fields":r.fields,"required":r.sources,
                    "available":available,"missing":r.sources-available}));
            }
        }
        if !gaps.is_empty() {
            return Ok(json!({"status":"gap","selected":[],"gaps":gaps}));
        }
        let selected = minimum(&target, &sites).ok_or("inconsistent coverage")?;
        let mut remaining = target;
        let mut plan = vec![];
        for idx in selected {
            let mut bindings = vec![];
            for (i, req) in needs.iter().enumerate() {
                if let Some(pointer) = &sites[idx][i] {
                    if remaining[i] > 0 {
                        remaining[i] -= 1;
                        bindings
                            .push(json!({"type":req.role,"fields":req.fields,"pointer":pointer}));
                    }
                }
            }
            plan.push(json!({"origin":allowed_origins[idx],"bindings":bindings}));
        }
        Ok(json!({"status":"covered","selected":plan,"gaps":[]}))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn minimality_and_host_tie_break_match_exhaustive_search() {
        // All four-site, three-role boolean catalogs. Check both simple and
        // multi-source needs, including cases in which greedy picking loses.
        for mask in 0..4096 {
            let sites: Vec<Vec<_>> = (0..4)
                .map(|s| {
                    (0..3)
                        .map(|r| (mask & (1 << (s * 3 + r)) != 0).then(String::new))
                        .collect()
                })
                .collect();
            for target in [[1, 1, 1], [1, 2, 2]] {
                let oracle = (0..16)
                    .map(|selection| {
                        (0..4)
                            .filter(|i| selection & (1 << i) != 0)
                            .collect::<Vec<usize>>()
                    })
                    .filter(|subset| {
                        target.iter().enumerate().all(|(j, need)| {
                            subset.iter().filter(|i| sites[**i][j].is_some()).count() >= *need
                        })
                    })
                    .min_by(|a, b| (a.len(), a).cmp(&(b.len(), b)));
                assert_eq!(minimum(&target, &sites), oracle);
            }
        }
    }
}
