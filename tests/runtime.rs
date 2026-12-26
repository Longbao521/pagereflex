//! In-memory host. Every snapshot assigns new, product-specific control IDs.
use pagereflex::{lookup, Control, Host, Job, Outcome, Result, Step, View};
use serde_json::{json, Value};

struct Shop {
    job: Value,
    detail: Value,
    picker: &'static str,
    choice: usize,
    calls: usize,
    actions: Vec<Step>,
    duplicate: bool,
    extra: bool,
}

impl Shop {
    fn new(model: &str, prior: Value) -> Self {
        let origin = "http://shop-a.test:7040";
        Self {
            job: json!({
                "scope": {"workspace":"demo", "identity":"guest", "origin":origin, "capability":"public-quote"},
                "model":model, "spec":"256 GB", "prior":prior, "selection":"model"
            }),
            detail: json!({
                "url":format!("{origin}/product/{model}"), "model":model,
                "options":["128 GB", "256 GB"], "selected":["256 GB"],
                "quote":{"price":2999, "sku":format!("{model}-256"), "version":"fresh", "spec":"256 GB"}
            }),
            picker: "选择规格",
            choice: 1,
            calls: 0,
            actions: vec![],
            duplicate: false,
            extra: false,
        }
    }

    fn run(&mut self) -> Result<Outcome> {
        lookup(serde_json::from_value(self.job.clone()).unwrap(), self)
    }

    fn current_ref(&self) -> String {
        format!("ax-{}-{}", self.job["model"], self.actions.len())
    }
}

impl Host for Shop {
    fn controls(&mut self) -> Result<Vec<Control>> {
        let model = self.job["model"].as_str().unwrap();
        let (role, name) = match self.actions.len() {
            0 => ("searchbox", "搜索商品"),
            1 => ("button", "搜索"),
            2 => ("link", model),
            3 => ("button", self.picker),
            4 if self.extra => ("button", "选择容量"),
            _ => ("button", "256 GB"),
        };
        let mut nodes = vec![];
        if self.actions.len() == 3 {
            nodes.push(json!({"ref":"unsafe","role":"button","name":"立即付款"}));
            if self.detail.get("expanders").is_some() {
                nodes.push(json!({"ref":"delivery","role":"button","name":"查看配送"}));
            }
        }
        nodes.push(json!({"ref":self.current_ref(),"role":role,"name":name}));
        if self.duplicate && self.actions.len() == 2 {
            nodes.push(json!({"ref":"duplicate","role":role,"name":name}));
        }
        Ok(serde_json::from_value(json!(nodes)).unwrap())
    }

    fn act(&mut self, id: &str, step: Step, text: Option<&str>) -> Result<()> {
        assert_eq!(id, self.current_ref());
        assert_eq!(
            text,
            (step == Step::FillModel).then(|| self.job["model"].as_str().unwrap())
        );
        self.actions.push(step);
        Ok(())
    }

    fn choose(&mut self, _goal: &str, choices: &[&str]) -> Result<usize> {
        if self.detail.get("expanders").is_some() {
            assert_eq!(choices, ["立即付款", "查看配送", self.picker]);
        } else {
            assert_eq!(choices, ["立即付款", self.picker]);
        }
        self.calls += 1;
        Ok(self.choice)
    }

    fn view(&mut self) -> Result<View> {
        let mut view = self.detail.clone();
        view["expanders"] = self
            .detail
            .get("expanders")
            .cloned()
            .unwrap_or_else(|| json!([self.picker]));
        if self.actions.len() < 4 + usize::from(self.extra) {
            view["options"] = Value::Null;
        }
        if self.actions.last() != Some(&Step::SelectSpec) {
            view["quote"] = Value::Null;
        }
        Ok(serde_json::from_value(view).unwrap())
    }
}

fn warm() -> Value {
    let mut host = Shop::new("R1", Value::Null);
    let result = host.run().unwrap();
    assert_eq!((result.mode, result.hits, host.calls), ("explored", 0, 1));
    json!(result.candidate.unwrap())
}

#[test]
fn rebinds_current_refs_and_reads_a_fresh_quote() {
    let prior = warm();
    for forbidden in ["R1", "ax-", "256 GB", "2999", "fresh", "/product/"] {
        assert!(!prior.to_string().contains(forbidden));
    }
    let mut host = Shop::new("R2", prior);
    host.detail["quote"]["price"] = json!(3120);
    let result = host.run().unwrap();
    assert_eq!((result.mode, result.hits, host.calls), ("reused", 5, 0));
    assert_eq!(json!(result.offer.unwrap()), host.detail["quote"]);
}

#[test]
fn recheck_isolates_old_and_repaired_paths_on_another_object() {
    let k1 = warm();
    let mut changed = Shop::new("R2", k1.clone());
    changed.picker = "切换版本";
    let repaired = changed.run().unwrap();
    assert_eq!(
        (repaired.mode, repaired.drift_at, changed.calls),
        ("recovered", Some(3), 1)
    );
    let k2 = json!(repaired.candidate.unwrap());
    for (prior, mode, hits, calls) in [(k1, "recovered", 3, 1), (k2, "reused", 5, 0)] {
        let mut host = Shop::new("R3", prior);
        host.picker = "切换版本";
        let result = host.run().unwrap();
        assert_eq!((result.mode, result.hits, host.calls), (mode, hits, calls));
        assert_eq!(host.actions[3], Step::OpenOptions);
    }
}

#[test]
fn disabled_or_foreign_paths_require_fresh_exploration() {
    let prior = warm();
    for key in [
        "workspace",
        "identity",
        "capability",
        "origin",
        "disable_reuse",
    ] {
        let mut host = Shop::new("R2", prior.clone());
        if key == "disable_reuse" {
            host.job[key] = json!(true);
        } else {
            host.job["prior"]["scope"][key] = json!("other");
        }
        let result = host.run().unwrap();
        assert_eq!((result.mode, result.hits, host.calls), ("explored", 0, 1));
    }
}

#[test]
fn unavailable_capacity_never_promotes_a_partial_path() {
    let mut host = Shop::new("R2", warm());
    host.extra = true;
    host.detail["options"] = json!(["128 GB"]);
    let result = host.run().unwrap();
    assert_eq!(result.mode, "stopped");
    assert!(result.offer.is_none() && result.candidate.is_none());
    assert_eq!(host.actions.last(), Some(&Step::ChooseCapacity));
}

#[test]
fn ambiguous_target_or_mismatched_page_stops_before_selection() {
    let mut host = Shop::new("R2", warm());
    host.duplicate = true;
    assert!(host.run().is_err());
    assert_eq!(host.actions.len(), 2);
    for (field, value) in [
        ("model", "R1"),
        ("url", "http://shop-a.test:7040.evil.test/product/R2"),
    ] {
        let mut host = Shop::new("R2", warm());
        host.detail[field] = json!(value);
        assert!(host.run().is_err());
        assert_eq!(host.actions.len(), 3);
    }
}

#[test]
fn stale_or_unverified_quote_never_succeeds_on_a_cache_hit() {
    for (field, value) in [
        ("spec", json!("128 GB")),
        ("price", json!(0)),
        ("sku", json!("")),
        ("version", json!("")),
    ] {
        let mut host = Shop::new("R2", warm());
        host.detail["quote"][field] = value;
        assert!(host.run().is_err());
        assert_eq!(host.calls, 0);
    }
}

#[test]
fn untrusted_choices_and_injected_steps_cannot_dispatch_writes() {
    for choice in [0, 2] {
        let mut host = Shop::new("R2", Value::Null);
        host.choice = choice;
        assert!(host.run().is_err());
        assert_eq!(host.actions.len(), 3);
    }
    let mut host = Shop::new("R2", warm());
    host.job["prior"]["steps"][3] = json!("pay");
    assert!(serde_json::from_value::<Job>(host.job).is_err());
}

#[test]
fn unseen_labels_are_learned_and_are_not_permissions() {
    let mut host = Shop::new("R1", Value::Null);
    host.picker = "查看款型";
    let mut path = json!(host.run().unwrap().candidate);
    assert_eq!(path["picker"], host.picker);
    let mut next = Shop::new("R2", path.clone());
    next.picker = host.picker;
    assert_eq!(next.run().unwrap().mode, "reused");
    assert_eq!(next.calls, 0);
    path["picker"] = json!("立即付款");
    let mut poisoned = Shop::new("R3", path);
    poisoned.choice = 0;
    assert!(poisoned.run().is_err());
    assert_eq!(poisoned.actions.len(), 3);
}

#[test]
fn structural_control_skips_the_model_without_using_any_history() {
    let mut shop = Shop::new("R2", warm());
    shop.job["selection"] = json!("structure");
    let out = shop.run().unwrap();
    assert_eq!((shop.calls, out.hits), (0, 0));
    assert!(out.offer.is_some());
}

#[test]
fn default_uses_structure_then_reuses_a_verified_label_among_siblings() {
    let mut one = Shop::new("R1", Value::Null);
    one.job.as_object_mut().unwrap().remove("selection");
    let path = json!(one.run().unwrap().candidate);
    assert_eq!(one.calls, 0);
    let mut two = Shop::new("R2", path);
    two.job["selection"] = json!("auto");
    two.detail["expanders"] = json!(["查看配送", two.picker]);
    assert_eq!(two.run().unwrap().mode, "reused");
    assert_eq!(two.calls, 0);
    two.actions.clear();
    two.job["selection"] = json!("structure");
    assert_eq!(two.run().unwrap_err(), "no unique disclosure button");
    assert_eq!(two.calls, 0);
    two.actions.clear();
    two.job["selection"] = json!("auto");
    two.job["prior"] = Value::Null;
    two.choice = 2;
    assert_eq!(two.run().unwrap().mode, "explored");
    assert_eq!(two.calls, 1);
}

#[test]
fn absent_permitted_actions_do_not_prompt_the_model() {
    let mut shop = Shop::new("R2", warm());
    shop.detail["expanders"] = json!([]);
    assert!(shop.run().is_err());
    assert_eq!((shop.actions.len(), shop.calls), (3, 0));
}
