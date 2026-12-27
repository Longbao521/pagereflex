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
            choice: 0,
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
    fn context(&mut self, index: &Value) -> Result<()> {
        assert!(self.actions.is_empty());
        self.detail["received"] = index.clone();
        if self.detail["reject"] == true {
            Err("private error")
        } else {
            Ok(())
        }
    }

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
        let step = match self.actions.len() {
            0 => Step::FillModel,
            1 => Step::Search,
            2 => Step::OpenModel,
            3 => Step::OpenOptions,
            4 if self.extra => Step::ChooseCapacity,
            _ => Step::SelectSpec,
        };
        nodes.push(json!({"ref":self.current_ref(),"role":role,"name":name,"step":step}));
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
        assert_eq!(choices, [self.picker]);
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
        if self.actions.len() == 3 {
            if view.get("targets").is_none() {
                view["targets"] = Value::Array(
                    view["expanders"]
                        .as_array()
                        .unwrap()
                        .iter()
                        .map(|n| {
                            let effect = if n == self.picker {
                                if self.extra {
                                    "capacity"
                                } else {
                                    "options"
                                }
                            } else {
                                "other"
                            };
                            json!({"name":n,"effect":effect})
                        })
                        .collect(),
                );
            }
            for target in view["targets"].as_array_mut().unwrap() {
                if target.get("handle").is_none() {
                    target["handle"] = json!(if target["name"] == self.picker {
                        self.current_ref()
                    } else {
                        "delivery".into()
                    });
                }
            }
        }
        view["capacity"] = json!(self.extra && self.actions.len() == 4);
        if self.actions.len() < 4 + usize::from(self.extra) {
            view["options"] = Value::Null;
        }
        if self.actions.last() != Some(&Step::SelectSpec) {
            view["quote"] = self.detail["previous"].clone();
        }
        if self.actions.len() >= 4 && self.detail["wrong_effect"] == true {
            view["shipping"] = json!(true);
            view["options"] = Value::Null;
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
    for choice in [1, 2] {
        let mut host = Shop::new("R2", Value::Null);
        host.choice = choice;
        assert!(host.run().is_err());
        assert_eq!(host.actions.len(), 3);
    }
    for label in ["立即付款", "确认订单", "删除全部"] {
        let mut unsafe_button = Shop::new("R2", Value::Null);
        unsafe_button.picker = label;
        assert_eq!(
            unsafe_button.run().unwrap_err(),
            "choice outside read-only policy"
        );
        assert_eq!((unsafe_button.actions.len(), unsafe_button.calls), (3, 0));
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
    poisoned.choice = 1;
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
    two.choice = 0;
    assert_eq!(two.run().unwrap().mode, "explored");
    assert_eq!(two.calls, 0);
}

#[test]
fn absent_permitted_actions_do_not_prompt_the_model() {
    let mut shop = Shop::new("R2", warm());
    shop.detail["expanders"] = json!([]);
    assert!(shop.run().is_err());
    assert_eq!((shop.actions.len(), shop.calls), (3, 0));
}

mod persistent {
    use super::*;
    use pagereflex::memory::{Policy, Store};
    use pagereflex::Scope;
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::{fs, path::PathBuf};

    struct Db(PathBuf);
    impl Db {
        fn new() -> Self {
            static SERIAL: AtomicUsize = AtomicUsize::new(0);
            let dir = std::env::temp_dir().join(format!(
                "pr-test-{}-{}",
                std::process::id(),
                SERIAL.fetch_add(1, Ordering::Relaxed)
            ));
            fs::create_dir(&dir).unwrap();
            Self(dir.join("pilot.sqlite"))
        }
        fn open(&self) -> Store {
            Store::open(&self.0).unwrap()
        }
        fn manage(&self, command: &str, shop: &Shop) -> Value {
            let scope: Scope = serde_json::from_value(shop.job["scope"].clone()).unwrap();
            self.open().manage(command, &scope).unwrap()
        }
        fn visit(&self, shop: &mut Shop, policy: Policy, valid: bool) -> Result<&'static str> {
            let mut store = self.open();
            let job = serde_json::from_value(shop.job.clone()).unwrap();
            store.run(job, shop, policy, |_| Ok(valid))?;
            Ok(store.route)
        }
    }
    impl Drop for Db {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(self.0.parent().unwrap());
        }
    }

    fn shop(model: &str, picker: &'static str, ambiguous: bool) -> Shop {
        let mut s = Shop::new(model, Value::Null);
        s.job["selection"] = json!("auto");
        s.picker = picker;
        if ambiguous {
            s.detail["expanders"] = json!(["查看配送", picker]);
            s.choice = 0;
        }
        s
    }

    fn train(db: &Db) {
        for (model, picker) in [("R1", "选择规格"), ("R2", "切换规格"), ("R3", "调整规格")]
        {
            let mut s = shop(model, picker, false);
            assert_eq!(db.visit(&mut s, Policy::Exact, true), Ok("structure"));
        }
    }

    #[test]
    fn independent_holdout_replay_and_quarantine() {
        let db = Db::new();
        train(&db);
        let mut fresh = shop("R4", "更换规格", true);
        let compiled = db.manage("dream", &fresh);
        assert_eq!(
            compiled["book"]["generalization"]["rule"]["pattern"],
            "规格"
        );
        assert_eq!(db.manage("dream", &fresh)["changed"], false);
        assert_eq!(db.visit(&mut fresh, Policy::Dream, true), Ok("dream"));
        assert_eq!(fresh.calls, 0);
        // A dream-assisted success cannot count as another independent holdout.
        assert_eq!(
            db.manage("dream", &fresh)["book"]["generalization"]["rule"]["held_out"],
            1
        );
        let mut newer = shop("R5", "更换规格", true);
        assert_eq!(db.visit(&mut newer, Policy::Exact, true), Ok("structure"));
        assert_eq!(newer.calls, 0);
        let mut wrong = shop("R6", "修改规格", true);
        wrong.detail["wrong_effect"] = json!(true);
        let before = db.manage("inspect", &wrong);
        assert_eq!(
            db.visit(&mut wrong, Policy::Dream, true),
            Err("wrong disclosure effect")
        );
        let after = db.manage("dream", &wrong);
        assert_eq!(after["status"], "quarantined");
        assert_eq!(after["book"]["versions"], before["versions"]);
        assert_eq!(after["book"]["traces"], before["traces"]);
        let mut next = shop("R7", "改选规格", true);
        assert_eq!(db.visit(&mut next, Policy::Dream, true), Ok("structure"));
        assert_eq!(next.calls, 0);
    }

    #[test]
    fn unverified_or_partial_outcomes_do_not_write() {
        let db = Db::new();
        let mut first = shop("R1", "选择规格", false);
        assert!(db.visit(&mut first, Policy::Exact, false).is_err());
        let mut second = shop("R2", "选择规格", false);
        second.detail["options"] = json!(["128 GB"]);
        db.visit(&mut second, Policy::Exact, true).unwrap();
        assert_eq!(db.manage("inspect", &first)["traces"], 0);
        for policy in [Policy::Off, Policy::Lexical] {
            db.visit(&mut shop("R3", "选择规格", true), policy, true)
                .unwrap();
        }
        assert_eq!(db.manage("catalog", &first)["sites"], json!([]));
        assert_eq!(db.manage("inspect", &first)["versions"], json!([]));
    }

    #[test]
    fn version_drift_confidence_and_retirement() {
        let db = Db::new();
        for m in ["R1", "R2"] {
            db.visit(&mut shop(m, "选择规格", false), Policy::Exact, true)
                .unwrap();
        }
        let mut changed = shop("R3", "选择规格", false);
        changed.extra = true;
        db.visit(&mut changed, Policy::Exact, true).unwrap();
        let before = db.manage("inspect", &changed);
        assert_eq!(before["versions"][0]["status"], "superseded");
        assert_eq!(before["versions"][0]["verified"], 2);
        assert_eq!(before["versions"][0]["confidence"], 0.75);
        assert_eq!(before["versions"][1]["steps"][4], "choose_capacity");
        let mut bad = shop("R4", "选择规格", true);
        bad.extra = true;
        bad.detail["quote"]["price"] = json!(0);
        assert_eq!(
            db.visit(&mut bad, Policy::Exact, true),
            Err("unverified quote")
        );
        let after = db.manage("inspect", &bad);
        assert_eq!(after["versions"][1]["status"], "suspect");
        assert_eq!(after["versions"][1]["confidence"], 0.5);
        assert_eq!(db.manage("catalog", &bad)["sites"], json!([]));
        let mut next = shop("R5", "选择规格", true);
        assert_eq!(db.visit(&mut next, Policy::Exact, true), Ok("structure"));
        assert_eq!(db.manage("inspect", &bad)["versions"][2]["id"], 3);
    }

    #[test]
    fn identity_bound_catalog_and_local_controls() {
        let db = Db::new();
        let mut a = shop("private-product-one", "选择规格", false);
        db.visit(&mut a, Policy::Exact, true).unwrap();
        for key in ["workspace", "identity"] {
            let mut other = shop("R2", "选择规格", true);
            other.job["scope"][key] = json!("different");
            assert_eq!(db.manage("catalog", &other)["sites"], json!([]));
            assert_eq!(db.visit(&mut other, Policy::Exact, true), Ok("structure"));
        }
        let mut b = shop("R2", "选择规格", true);
        b.job["scope"]["origin"] = json!("https://shop-b.test");
        b.detail["url"] = json!("https://shop-b.test/product/R2");
        assert_eq!(db.visit(&mut b, Policy::Exact, true), Ok("structure"));
        let catalog = db.manage("catalog", &a);
        assert_eq!(catalog["sites"].as_array().unwrap().len(), 2);
        assert_eq!(catalog["relations"][0]["type"], "alternative_sources");
        db.manage("disable", &a);
        assert_eq!(db.manage("catalog", &b)["relations"], json!([]));
        assert_eq!(
            db.visit(&mut shop("R2", "选择规格", true), Policy::Dream, true),
            Ok("structure")
        );
        assert_eq!(db.manage("inspect", &a)["traces"], 1);
        db.manage("enable", &a);
        assert_eq!(
            db.visit(&mut shop("R3", "选择规格", true), Policy::Exact, true),
            Ok("structure")
        );
        assert_eq!(
            db.visit(&mut shop("R4", "选择规格", true), Policy::Exact, true),
            Ok("exact")
        );
        let bytes = fs::read(&db.0).unwrap();
        for token in [
            "private-product-one",
            "ax-private",
            "256 GB",
            "/product/",
            "fresh",
        ] {
            assert!(!String::from_utf8_lossy(&bytes).contains(token));
        }
        db.manage("forget", &a);
        assert_eq!(db.manage("inspect", &a)["traces"], 0);
        assert_eq!(db.manage("inspect", &b)["traces"], 1);
    }

    #[test]
    fn stale_writer_cannot_resurrect_a_deleted_path() {
        let db = Db::new();
        let mut fresh = shop("R1", "选择规格", false);
        db.visit(&mut fresh, Policy::Exact, true).unwrap();
        let mut active = shop("R2", "选择规格", false);
        let job = serde_json::from_value(active.job.clone()).unwrap();
        let attempted = db.open().run(job, &mut active, Policy::Exact, |_| {
            db.manage("forget", &fresh);
            Ok(true)
        });
        assert_eq!(
            attempted.unwrap_err(),
            "memory changed, stale write discarded"
        );
        assert_eq!(db.manage("inspect", &fresh)["traces"], 0);
    }

    #[test]
    fn reject_unsafe_scopes_and_external_recipes_before_browser_access() {
        let db = Db::new();
        for origin in [
            "https://me:password@shop.test",
            "https://shop.test/?secret",
            "https://bad.test:0",
        ] {
            let mut s = shop("R1", "选择规格", false);
            s.job["scope"]["origin"] = json!(origin);
            assert!(db.visit(&mut s, Policy::Exact, true).is_err());
            assert!(s.actions.is_empty());
        }
        let mut injected = shop("R1", "选择规格", true);
        injected.job["prior"] = warm();
        assert!(db.visit(&mut injected, Policy::Exact, true).is_err());
        assert!(injected.actions.is_empty());
    }

    #[test]
    fn negative_observations_require_verification_even_with_a_prior() {
        let db = Db::new();
        train(&db);
        let mut unavailable = shop("R4", "选择规格", true);
        unavailable.detail["options"] = json!(["128 GB"]);
        assert_eq!(
            db.visit(&mut unavailable, Policy::Exact, false),
            Err("host rejected evidence")
        );
        assert_eq!(
            db.manage("inspect", &unavailable)["versions"][0]["status"],
            "suspect"
        );
    }

    #[test]
    fn missing_ax_label_does_not_count_as_a_rule_hit() {
        let db = Db::new();
        train(&db);
        let mut alternative = shop("R4", "切换版本", true);
        db.manage("dream", &alternative);
        // The visible panel still reports the old alias but the AX action list has changed.
        alternative.detail["expanders"] = json!(["查看规格", "切换版本"]);
        assert_eq!(
            db.visit(&mut alternative, Policy::Dream, true),
            Ok("structure")
        );
        let after = db.manage("inspect", &alternative);
        assert_eq!(after["generalization"]["status"], "quarantined");
        assert_eq!(after["generalization"]["hits"], 0);
    }

    #[test]
    fn two_matching_endings_force_fallback_and_retire_the_generalization() {
        let db = Db::new();
        train(&db);
        let mut ambiguous = shop("R4", "更换规格", true);
        db.manage("dream", &ambiguous);
        ambiguous.detail["expanders"] = json!(["配送规格", "更换规格"]);
        assert_eq!(
            db.visit(&mut ambiguous, Policy::Dream, true),
            Ok("structure")
        );
        assert_eq!(db.manage("dream", &ambiguous)["status"], "quarantined");
    }

    #[test]
    fn from_context_to_page_to_verified_note_to_redacted_evidence() {
        use pagereflex::memory::Query;
        let db = Db::new();
        train(&db);
        let mut s = shop("private-model", "选择规格", true);
        let scope: Scope = serde_json::from_value(s.job["scope"].clone()).unwrap();
        s.job["inject"] = json!({"tag":"price","limit":1,"budget_bytes":200});
        let query: Query = serde_json::from_value(s.job["inject"].clone()).unwrap();
        let store = db.open();
        assert_eq!(store.inject(&scope, &query).unwrap(), json!({"groups":[]}));
        db.manage("dream", &s);
        let index = store.inject(&scope, &query).unwrap();
        assert_eq!(index["groups"].as_array().unwrap().len(), 1);
        assert!(index.to_string().len() <= 200);
        let pointer = index["groups"][0]["pointer"].as_str().unwrap();
        let card = store.resolve(&scope, pointer).unwrap();
        assert_eq!(card["role"], "quote");
        assert_eq!(card["sources"], json!([1, 2, 3]));
        assert_eq!(db.manage("dream", &s)["changed"], false);
        assert_eq!(store.inject(&scope, &query).unwrap(), index);
        for field in ["workspace", "identity", "origin"] {
            let mut foreign = s.job["scope"].clone();
            foreign[field] = json!(if field == "origin" {
                "https://other.test"
            } else {
                "other"
            });
            assert!(store
                .resolve(&serde_json::from_value(foreign).unwrap(), pointer)
                .is_err());
        }
        let mut small = Query {
            budget_bytes: 16,
            ..Query::default()
        };
        assert_eq!(store.inject(&scope, &small).unwrap(), json!({"groups":[]}));
        small.limit = 0;
        assert!(store.inject(&scope, &small).is_err());
        let missing = Query {
            tag: Some("next_page".into()),
            ..Query::default()
        };
        assert_eq!(
            store.inject(&scope, &missing).unwrap(),
            json!({"groups":[]})
        );
        assert_eq!(db.visit(&mut s, Policy::Exact, true), Ok("structure"));
        assert_eq!(s.detail["received"], index);
        let receipt = db.manage("injections", &s);
        assert_eq!(
            receipt,
            json!([{"index":index,"run":4,"acknowledged":true}])
        );
        let note = &db.manage("notes", &s)[3];
        let raw = store.evidence(&scope, 4).unwrap();
        assert_eq!(note["steps"], raw["evidence"]["steps"]);
        assert_eq!(note["version"], raw["version"]);
        let events = raw["evidence"]["events"].as_array().unwrap();
        assert_eq!(events.first().unwrap()["kind"], "context");
        assert_eq!(events.last().unwrap()["verification"], "accepted");
        for forbidden in [
            "private-model",
            "ax-",
            "256 GB",
            "2999",
            "fresh",
            "/product/",
            "选择规格",
            "guest",
        ] {
            assert!(!raw.to_string().contains(forbidden));
        }
        db.manage("dream", &s);
        assert!(store.resolve(&scope, pointer).is_err());
        for action in ["disable", "forget"] {
            let current = store.inject(&scope, &query).unwrap();
            let old = current["groups"][0]["pointer"].as_str().unwrap();
            db.manage(action, &s);
            assert!(store.resolve(&scope, old).is_err());
            assert!(store.evidence(&scope, 4).is_err());
            if action == "forget" {
                train(&db);
            } else {
                db.manage("enable", &s);
            }
            db.manage("dream", &s);
            assert!(store.resolve(&scope, old).is_err());
        }
    }

    #[test]
    fn context_refusal_and_verifier_interrupt_survive_without_promotion() {
        let db = Db::new();
        let mut s = shop("sample", "选择规格", false);
        let scope = serde_json::from_value(s.job["scope"].clone()).unwrap();
        s.job["inject"] = json!({});
        s.detail["reject"] = json!(true);
        assert!(db.visit(&mut s, Policy::Exact, true).is_err());
        assert!(s.actions.is_empty());
        let receipt = db.manage("injections", &s);
        assert_eq!(receipt[0]["acknowledged"], false);
        let e = db.open().evidence(&scope, 1).unwrap();
        assert_eq!(e["evidence"]["events"][0]["acknowledged"], false);
        assert!(!e.to_string().contains("private error"));
        s.detail["reject"] = json!(false);
        let job = serde_json::from_value(s.job.clone()).unwrap();
        assert!(db
            .open()
            .run(job, &mut s, Policy::Exact, |_| Err("private error"))
            .is_err());
        let e = db.open().evidence(&scope, 2).unwrap();
        assert_eq!(
            e["evidence"]["events"].as_array().unwrap().last().unwrap()["verification"],
            "interrupted"
        );
        assert_eq!(db.manage("inspect", &s)["traces"], 0);
        db.manage("dream", &s);
        assert_eq!(db.manage("wiki", &s)["pages"], json!([]));
    }

    fn linked(model: &str) -> Shop {
        let mut s = shop(model, "选择规格", true);
        s.detail["targets"] =
            json!([{"name":"查看配送","effect":"unknown"},{"name":"选择规格","effect":"options"}]);
        s.detail["previous"] =
            json!({"price":1999,"spec":"128 GB","sku":"old","version":"previous"});
        s
    }

    #[test]
    fn a_contradicted_wiki_hit_cannot_return_via_exact() {
        let db = Db::new();
        for id in ["R1", "R1", "R2"] {
            db.visit(&mut linked(id), Policy::Exact, true).unwrap();
        }
        let mut s = linked("R4");
        db.manage("dream", &s);
        assert_eq!(db.manage("wiki", &s)["effect_ready"], false);
        db.visit(&mut linked("R3"), Policy::Exact, true).unwrap();
        db.manage("dream", &s);
        assert_eq!(db.manage("wiki", &s)["effect_ready"], true);
        s.detail["wrong_effect"] = json!(true);
        assert_eq!(
            db.visit(&mut s, Policy::Wiki, true),
            Err("wrong disclosure effect")
        );
        assert_eq!(s.actions.last(), Some(&Step::OpenOptions));
        assert_eq!(s.calls, 0);
        db.manage("dream", &s);
        let wiki = db.manage("wiki", &s);
        let mut roles: Vec<_> = wiki["pages"]
            .as_array()
            .unwrap()
            .iter()
            .map(|p| p["role"].as_str().unwrap())
            .collect();
        roles.sort();
        assert_eq!(roles, ["detail", "results", "search"]);
        assert_eq!(wiki["effect_ready"], false);
        assert_eq!(
            db.manage("inspect", &s)["versions"][0]["status"],
            "quarantined"
        );
        for policy in [
            Policy::Exact,
            Policy::Wiki,
            Policy::Effect,
            Policy::Off,
            Policy::Dream,
            Policy::Lexical,
        ] {
            let mut retry = linked("R5");
            assert_eq!(db.visit(&mut retry, policy, true), Err("blocked binding"));
            assert_eq!(retry.actions.last(), Some(&Step::OpenModel));
            assert_eq!(retry.calls, 0);
        }
    }

    #[test]
    fn unknown_target_cannot_override_a_unique_positive_binding() {
        let db = Db::new();
        let mut s = linked("R1");
        s.choice = 1;
        assert_eq!(db.visit(&mut s, Policy::Exact, true), Ok("structure"));
        assert_eq!(s.calls, 0);
        let mut two = linked("R2");
        two.extra = true;
        two.detail["targets"][1]["effect"] = json!("unknown");
        assert_eq!(
            db.visit(&mut two, Policy::Exact, true),
            Err("missing disclosure evidence")
        );
        assert_eq!(two.actions.last(), Some(&Step::OpenModel));
        let mut valid = linked("R3");
        valid.extra = true;
        valid.detail["targets"][1]["effect"] = json!("capacity");
        db.visit(&mut valid, Policy::Exact, true).unwrap();
        assert!(valid.actions.contains(&Step::ChooseCapacity));
    }

    #[test]
    fn expired_support_withdraws_paths_even_when_all_new_visits_fail() {
        let db = Db::new();
        let mut s = shop("R1", "选择规格", false);
        db.visit(&mut s, Policy::Exact, true).unwrap();
        db.manage("dream", &s);
        for _ in 0..64 {
            let mut failed = shop("R2", "选择规格", false);
            failed.duplicate = true;
            assert!(db.visit(&mut failed, Policy::Exact, true).is_err());
        }
        let notes = db.manage("notes", &s);
        assert_eq!(notes.as_array().unwrap().len(), 64);
        assert_eq!(notes[0]["run"], 2);
        assert_eq!(db.manage("inspect", &s)["traces"], 0);
        assert_eq!(db.manage("wiki", &s)["pages"], json!([]));
        assert_eq!(
            db.visit(&mut shop("R3", "选择规格", true), Policy::Exact, true),
            Ok("structure")
        );
    }
}

#[test]
fn pagination_stops_on_repeated_results_or_budget() {
    struct Listing {
        repeat: bool,
        next: usize,
    }
    impl Host for Listing {
        fn controls(&mut self) -> Result<Vec<Control>> {
            let other = if self.repeat { 0 } else { self.next };
            Ok(serde_json::from_value(json!([
               {"ref":"fill","step":"fill_model","role":"searchbox","name":"搜索商品"},
               {"ref":"search","step":"search","role":"button","name":"搜索"},
               {"ref":"different","step":"open_model","role":"link","name":format!("decoy-{other}")},
               {"ref":"more","step":"next_page","role":"button","name":"下一页"}
            ]))
            .unwrap())
        }
        fn act(&mut self, id: &str, step: Step, _: Option<&str>) -> Result<()> {
            if step == Step::NextPage {
                assert_eq!(id, "more");
                self.next += 1;
            }
            Ok(())
        }
        fn view(&mut self) -> Result<View> {
            panic!("target never appeared")
        }
        fn choose(&mut self, _: &str, _: &[&str]) -> Result<usize> {
            panic!("unexpected model call")
        }
    }
    for (repeat, steps, reason) in [
        (true, 1, "repeated results"),
        (false, 5, "pagination budget exhausted"),
    ] {
        let mut listing = Listing { repeat, next: 0 };
        let job = serde_json::from_value(Shop::new("target", Value::Null).job).unwrap();
        assert_eq!(lookup(job, &mut listing).unwrap_err(), reason);
        assert_eq!(listing.next, steps);
    }
}
