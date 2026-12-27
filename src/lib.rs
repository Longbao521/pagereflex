//! A transport-neutral, read-only semantic path pilot. The host owns browser and
//! model access. Neither endpoint nor credentials are part of an action recipe.
use serde::{Deserialize, Serialize};

pub mod discovery;
mod dream;
mod evidence;
pub mod memory;

pub type Result<T> = std::result::Result<T, &'static str>;

#[derive(Clone, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Scope {
    workspace: String,
    identity: String,
    origin: String,
    capability: String,
}

/// Steps are deliberately closed. They cannot carry a product, observation,
/// executable script, old AX ref, or a URL supplied by the model.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Deserialize, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum Step {
    FillModel,
    Search,
    NextPage,
    OpenModel,
    OpenOptions,
    ChooseCapacity,
    SelectSpec,
}

#[derive(Debug, Clone, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Recipe {
    scope: Scope,
    steps: Vec<Step>,
    picker: String,
}

/// Auto accepts an unambiguous read-only disclosure before spending inference.
/// The other two modes are diagnostic controls, not separate learning stores.
#[derive(Clone, Copy, Default, Debug, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
enum Selection {
    #[default]
    Auto,
    Model,
    Structure,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Job {
    scope: Scope,
    model: String,
    spec: String,
    prior: Option<Recipe>,
    #[serde(default)]
    disable_reuse: bool,
    #[serde(default)]
    selection: Selection,
    #[serde(default)]
    inject: Option<memory::Query>,
}

#[derive(Debug, Deserialize)]
pub struct Control {
    #[serde(rename = "ref")]
    id: String,
    role: String,
    name: String,
}

#[derive(Debug, Deserialize, Serialize)]
pub struct Quote {
    price: u64,
    sku: String,
    version: String,
    spec: String,
}

/// Observed relationship between a disclosure control and its target region.
/// Text on the page is not an authorization decision.
#[derive(Debug, Deserialize)]
pub struct Target {
    pub name: String,
    pub effect: String,
}

/// Only visible information about the current detail view.
#[derive(Debug, Deserialize)]
pub struct View {
    pub url: String,
    pub model: String,
    pub expanders: Vec<String>,
    #[serde(default)]
    pub targets: Vec<Target>,
    pub options: Option<Vec<String>>,
    pub selected: Vec<String>,
    pub quote: Option<Quote>,
}

impl View {
    pub(crate) fn linked_picker(&self) -> Option<&str> {
        let mut matches = self.targets.iter().filter(|t| t.effect == "options");
        let first = matches.next()?;
        (matches.next().is_none()
            && self.consistent(&first.name)
            && permitted_label(&first.name, &self.expanders))
        .then_some(first.name.as_str())
    }

    fn consistent(&self, name: &str) -> bool {
        if self.targets.is_empty() {
            return true;
        }
        let mut matching = self.targets.iter().filter(|t| t.name == name);
        let Some(item) = matching.next() else {
            return false;
        };
        matching.next().is_none()
            && (item.effect == "options"
                || (item.effect == "unknown"
                    && !self.targets.iter().any(|t| t.effect == "options")))
    }
}

#[derive(Debug, Serialize)]
pub struct Outcome {
    pub url: String,
    pub model: String,
    pub spec: String,
    pub offer: Option<Quote>,
    pub mode: &'static str,
    pub hits: usize,
    pub drift_at: Option<usize>,
    pub candidate: Option<Recipe>,
}

pub trait Host {
    /// Explicitly requested by a trusted harness. This compact index confers no authority.
    fn context(&mut self, _index: &serde_json::Value) -> Result<()> {
        Ok(())
    }
    fn controls(&mut self) -> Result<Vec<Control>>;
    fn act(&mut self, id: &str, step: Step, text: Option<&str>) -> Result<()>;
    fn view(&mut self) -> Result<View>;
    fn choose(&mut self, goal: &str, choices: &[&str]) -> Result<usize>;
}

impl Step {
    fn locator<'a>(&self, job: &'a Job, picker: &'a str) -> (&'static str, &'a str) {
        use Step::*;
        match self {
            FillModel => ("searchbox", "搜索商品"),
            Search => ("button", "搜索"),
            NextPage => ("button", "下一页"),
            OpenModel => ("link", &job.model),
            OpenOptions => ("button", picker),
            ChooseCapacity => ("button", "选择容量"),
            SelectSpec => ("button", &job.spec),
        }
    }
}

fn unique<'a>(nodes: &'a [Control], target: (&str, &str)) -> Result<&'a str> {
    let mut hits = nodes
        .iter()
        .filter(|n| n.role == target.0 && n.name == target.1);
    let first = hits.next().ok_or("missing control")?;
    if hits.next().is_some() {
        return Err("ambiguous control");
    }
    Ok(&first.id)
}

fn picker<'a>(host: &mut impl Host, nodes: &'a [Control]) -> Result<&'a str> {
    let names: Vec<_> = nodes
        .iter()
        .filter(|n| n.role == "button" && !n.name.is_empty())
        .map(|n| n.name.as_str())
        .collect();
    // Even a bad model choice can never cause arbitrary navigation or a write.
    let label = match names.as_slice() {
        [] => return Err("no picker candidates"),
        [one] => *one,
        _ => {
            let index = host.choose("切换当前商品的规格或版本", &names)?;
            *names.get(index).ok_or("invalid choice")?
        }
    };
    Ok(label)
}

// A prediction is not permission. The host identifies the visible read-only
// disclosure buttons in the local product panel, separately from the AX list.
fn permitted_label(label: &str, expanders: &[String]) -> bool {
    !label.is_empty()
        && label.chars().count() <= 32
        && label.chars().all(|c| c.is_alphabetic() || c == ' ')
        && expanders.iter().filter(|name| *name == label).count() == 1
}

struct Walk<'a> {
    job: &'a Job,
    prior: Option<&'a Recipe>,
    picker: String,
    steps: Vec<Step>,
    drift: Option<usize>,
    hits: usize,
}

impl Walk<'_> {
    /// Match the current object's controls anew. Never retry a dispatched action.
    fn perform(&mut self, host: &mut impl Host, step: Step, detail: Option<&View>) -> Result<()> {
        let nodes = host.controls()?;
        self.dispatch(host, step, detail, &nodes)
    }

    fn open_result(&mut self, host: &mut impl Host) -> Result<()> {
        let mut visited = std::collections::BTreeSet::new();
        // The count is always derived from this live result set. Never replay a page number.
        for page in 0..=5 {
            let nodes = host.controls()?;
            if nodes
                .iter()
                .any(|n| n.role == "link" && n.name == self.job.model)
            {
                return self.dispatch(host, Step::OpenModel, None, &nodes);
            }
            let names: Vec<_> = nodes
                .iter()
                .filter(|n| n.role == "link")
                .map(|n| n.name.clone())
                .collect();
            if !visited.insert(names) {
                return Err("repeated results");
            }
            if page == 5 {
                return Err("pagination budget exhausted");
            }
            self.dispatch(host, Step::NextPage, None, &nodes)?;
        }
        Err("missing control")
    }

    fn dispatch(
        &mut self,
        host: &mut impl Host,
        step: Step,
        detail: Option<&View>,
        nodes: &[Control],
    ) -> Result<()> {
        let expanders = detail.map(|d| d.expanders.as_slice()).unwrap_or_default();
        let cache_hit = self.prior.is_some_and(|p| {
            p.steps.get(self.steps.len()) == Some(&step)
                && (step != Step::OpenOptions || permitted_label(&p.picker, expanders))
                && unique(nodes, step.locator(self.job, &p.picker)).is_ok()
        });
        if cache_hit {
            self.hits += 1;
        } else if self.prior.take().is_some() {
            // An invalid prefix also invalidates its remaining steps.
            self.drift = Some(self.steps.len());
        }
        if step == Step::OpenOptions {
            let label = match self.prior {
                Some(path) => &path.picker,
                None => match (self.job.selection, expanders) {
                    (Selection::Auto | Selection::Structure, [one]) => one,
                    (Selection::Structure, _) => return Err("no unique disclosure button"),
                    (_, []) => return Err("no permitted disclosure button"),
                    _ => picker(host, nodes)?,
                },
            };
            if !permitted_label(label, expanders) {
                return Err("choice outside read-only policy");
            }
            if !detail.is_some_and(|d| d.consistent(label)) {
                return Err("inconsistent disclosure");
            }
            self.picker = label.to_owned();
        }
        let id = unique(nodes, step.locator(self.job, &self.picker))?;
        let text = (step == Step::FillModel).then_some(self.job.model.as_str());
        host.act(id, step, text)?;
        self.steps.push(step);
        Ok(())
    }
}

impl Job {
    fn check(&self, view: &View, expected_url: Option<&str>) -> Result<()> {
        let local = view
            .url
            .strip_prefix(&self.scope.origin)
            .is_some_and(|rest| rest.starts_with('/'));
        if view.model != self.model || !local || expected_url.is_some_and(|u| view.url != u) {
            return Err("unexpected product or origin");
        }
        Ok(())
    }
}

/// The host can persist a returned candidate only after independently validating
/// the current observation. A correct stock-out never promotes a partial path.
pub fn lookup(job: Job, host: &mut impl Host) -> Result<Outcome> {
    lookup_inner(job, host, None)
}

fn lookup_inner(
    job: Job,
    host: &mut impl Host,
    session: Option<&mut memory::Session>,
) -> Result<Outcome> {
    use Step::*;
    if job.scope.workspace.is_empty()
        || job.scope.identity.is_empty()
        || job.scope.capability != "public-quote"
        || job.model.trim().is_empty()
        || job.spec.trim().is_empty()
        || job.scope.origin.is_empty()
    {
        return Err("invalid scope or target");
    }
    let prior = job.prior.as_ref().filter(|p| {
        !job.disable_reuse && job.selection != Selection::Structure && p.scope == job.scope
    });
    let mut walk = Walk {
        job: &job,
        prior,
        picker: String::new(),
        steps: vec![],
        hits: 0,
        drift: None,
    };
    for step in [FillModel, Search] {
        walk.perform(host, step, None)?;
    }
    walk.open_result(host)?;
    let detail = host.view()?;
    job.check(&detail, None)?;
    let url = detail.url.clone();
    // Resolve persisted paths only after checking the current product and origin.
    let mut session = session;
    let recalled = session.as_deref_mut().and_then(|s| s.resolve(&detail));
    let mut recalled = recalled;
    if let Some(path) = recalled.as_mut() {
        path.steps.retain(|s| *s != Step::NextPage);
        path.steps.splice(
            2..2,
            walk.steps.iter().filter(|s| **s == Step::NextPage).copied(),
        );
        walk.prior = Some(path);
    }
    let at = walk.steps.len();
    let opening = walk.perform(host, OpenOptions, Some(&detail));
    if walk.drift == Some(at) {
        if let Some(s) = session {
            s.missed();
        }
    }
    opening?;
    let mut view = host.view()?;
    job.check(&view, Some(&url))?;
    if view.options.is_none() {
        walk.perform(host, ChooseCapacity, None)?;
        view = host.view()?;
        job.check(&view, Some(&url))?;
    }
    let options = view.options.ok_or("hidden options")?;
    if options.is_empty()
        || options
            .iter()
            .enumerate()
            .any(|(i, x)| x.is_empty() || options[..i].contains(x))
    {
        return Err("missing or ambiguous options");
    }
    let offer = if options.contains(&job.spec) {
        walk.perform(host, SelectSpec, None)?;
        let final_view = host.view()?;
        job.check(&final_view, Some(&url))?;
        let q = final_view.quote.ok_or("quote not ready")?;
        if final_view.selected != [job.spec.as_str()]
            || q.spec != job.spec
            || q.price == 0
            || q.sku.is_empty()
            || q.version.is_empty()
            || !final_view.options.is_some_and(|o| o == options)
        {
            return Err("unverified quote");
        }
        Some(q)
    } else {
        None
    };
    let mode = if offer.is_none() {
        "stopped"
    } else if walk.drift.is_some() {
        "recovered"
    } else if walk.hits > 0 {
        "reused"
    } else {
        "explored"
    };
    let candidate = offer.as_ref().map(|_| Recipe {
        scope: job.scope.clone(),
        steps: walk.steps,
        picker: walk.picker,
    });
    Ok(Outcome {
        url,
        model: job.model.clone(),
        spec: job.spec.clone(),
        offer,
        mode,
        hits: walk.hits,
        drift_at: walk.drift,
        candidate,
    })
}
