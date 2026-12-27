//! The host provides visible nodes and a verdict, never a page role or a site mapping.
use pagereflex::{
    memory::{Observation, Query, Store},
    Scope,
};
use serde_json::{from_value, json, Value};
use std::{fs, path::PathBuf};

struct Db(PathBuf);
impl Db {
    fn new() -> Self {
        let dir = std::env::temp_dir().join(format!(
            "pr-observe-{}-{:?}",
            std::process::id(),
            std::thread::current().id()
        ));
        fs::create_dir(&dir).unwrap();
        Self(dir)
    }
    fn open(&self) -> Store {
        Store::open(self.0.join("book.sqlite")).unwrap()
    }
}
impl Drop for Db {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn scope(origin: &str) -> Scope {
    from_value(json!({"workspace":"team","identity":"guest","origin":origin,"capability":"public-discovery"})).unwrap()
}

fn observation(scope: &Scope, name: &str, reviews: bool) -> Value {
    let n = |group, role: &str, name: &str| json!({"group":group,"role":role,"name":name});
    let home = vec![n(1, "searchbox", ""), n(1, "button", "Go")];
    let mut list = home.clone();
    list.extend([n(2, "link", "Other A3"), n(2, "link", name)]);
    let mut detail = vec![n(3, "heading", name), n(3, "output", "€612.95")];
    if reviews {
        detail.extend([
            n(4, "listitem", "★★★★☆ private comment"),
            n(5, "listitem", "★★★☆☆ second review"),
        ]);
    } else {
        detail.extend([
            n(4, "term", "weight"),
            n(4, "definition", "132 g"),
            n(5, "term", "battery"),
            n(5, "definition", "2 h"),
        ]);
    }
    json!({"scope":scope,"subject":name,"verified":true,
           "snapshots":[home,list,detail],"actions":["fill_model","search","open_model"]})
}

fn record(store: &Store, raw: Value) -> Value {
    store.observe(from_value(raw).unwrap()).unwrap()
}

fn train(store: &Store, site: &Scope, reviews: bool) {
    for name in ["Secret X1", "Secret X2"] {
        record(store, observation(site, name, reviews));
    }
    store.manage("dream", site).unwrap();
}

fn pointer(store: &Store, site: &Scope, tag: &str) -> String {
    let query = Query {
        tag: Some(tag.into()),
        ..Query::default()
    };
    let index = store.inject(site, &query).unwrap();
    index["groups"][0]["pointer"].as_str().unwrap().to_owned()
}

#[test]
fn duplicate_subjects_rejections_and_wrong_headings_do_not_teach() {
    let db = Db::new();
    let store = db.open();
    let site = scope("https://a.test");
    let first = observation(&site, "Secret X1", true);
    let mut invalid = observation(&site, "Secret X2", true);
    let mut forged = first.clone();
    forged["role"] = json!("specs");
    assert!(from_value::<Observation>(forged).is_err());
    record(&store, first.clone());
    store.manage("dream", &site).unwrap();
    assert_eq!(store.manage("wiki", &site).unwrap()["pages"], json!([]));
    record(&store, first);
    invalid["verified"] = json!(false);
    assert_eq!(record(&store, invalid.clone())["outcome"], "failed");
    invalid["verified"] = json!(true);
    invalid["subject"] = json!("Secret X3");
    assert_eq!(record(&store, invalid)["outcome"], "failed");
    store.manage("dream", &site).unwrap();
    assert_eq!(store.manage("wiki", &site).unwrap()["pages"], json!([]));
    let raw = store.evidence(&site, 1).unwrap();
    assert_eq!(
        raw["evidence"]["events"][2]["fingerprint"]["rated_items"],
        2
    );
    assert!(raw.get("subject").is_none());
    let notes = store.manage("notes", &site).unwrap();
    assert_eq!(notes[0]["reusable"], false);
    assert_eq!(notes[2]["outcome"], "failed");
    let disk = fs::read(db.0.join("book.sqlite")).unwrap();
    let stored = String::from_utf8_lossy(&disk);
    let public = json!([notes, raw]).to_string();
    for text in ["Secret X", "private comment", "€612.95"] {
        assert!(!stored.contains(text));
        assert!(!public.contains(text));
    }
}

#[test]
fn discover_edges_and_conditional_relations_from_independent_sources() {
    let db = Db::new();
    let a = scope("https://a.test");
    let b = scope("https://b.test");
    train(&db.open(), &a, true);
    train(&db.open(), &b, false);
    let store = db.open();
    let catalog = store.manage("catalog", &a).unwrap();
    assert_eq!(catalog["sites"].as_array().unwrap().len(), 2);
    let links = catalog["relations"].as_array().unwrap();
    let edge = |kind, from, to| {
        links
            .iter()
            .find(|r| r["type"] == kind && r["from"]["role"] == from && r["to"]["role"] == to)
            .unwrap()
    };
    assert!(edge("alternative", "quote", "quote")["requires"]
        .as_array()
        .unwrap()
        .contains(&json!("same_spec")));
    assert_eq!(
        edge("complementary", "reviews", "specs")["to"]["origin"],
        "https://b.test"
    );
    let transfer = edge("handoff", "specs", "reviews");
    assert_eq!(transfer["field"], "model");
    assert!(transfer["requires"]
        .as_array()
        .unwrap()
        .contains(&json!("allowed_transfer")));
    assert!(links
        .iter()
        .all(|r| r["type"] != "handoff" || r["from"]["role"] == "specs"));
    let read = |tag| store.resolve(&a, &pointer(&store, &a, tag)).unwrap();
    let review = read("comments");
    assert_eq!(review["observed"]["distinct_subjects"], 2);
    assert_eq!(review["sources"], json!([1, 2]));
    assert_eq!(review["edges"], json!([]));
    assert!(review["observed"]["same_screen"]
        .as_array()
        .unwrap()
        .contains(&json!("quote")));
    assert!(read("results")["edges"]
        .as_array()
        .unwrap()
        .contains(&json!("detail")));
}

#[test]
fn revocation_is_immediate_and_republication_needs_two_new_matching_subjects() {
    let db = Db::new();
    let store = db.open();
    let site = scope("https://a.test");
    train(&store, &site, true);
    let old = pointer(&store, &site, "reviews");
    let quote = pointer(&store, &site, "quote");
    assert_eq!(store.manage("dream", &site).unwrap()["changed"], false);
    assert!(store.resolve(&site, &old).is_ok());
    for (field, other) in [
        ("identity", "second"),
        ("workspace", "second"),
        ("capability", "public-quote"),
        ("origin", "https://b.test"),
    ] {
        let mut value = json!(site);
        value[field] = json!(other);
        let foreign = from_value(value).unwrap();
        assert!(store.resolve(&foreign, &old).is_err());
        if field != "origin" {
            assert_eq!(
                store.manage("catalog", &foreign).unwrap()["sites"],
                json!([])
            );
        }
    }
    record(&store, observation(&site, "Secret X3", false));
    assert!(store.resolve(&site, &old).is_err());
    let current = store.resolve(&site, &quote).unwrap();
    assert!(!current["observed"]["same_screen"]
        .as_array()
        .unwrap()
        .contains(&json!("reviews")));
    store.manage("dream", &site).unwrap();
    let catalog = store.manage("catalog", &site).unwrap();
    let caps = catalog["sites"][0]["capabilities"].as_array().unwrap();
    assert_eq!(caps.len(), 1);
    assert_eq!(caps[0]["role"], "quote");
    assert_eq!(caps[0]["pointer"], quote);
    record(&store, observation(&site, "Secret X3", false));
    store.manage("dream", &site).unwrap();
    assert_eq!(
        store.manage("catalog", &site).unwrap()["sites"][0]["capabilities"]
            .as_array()
            .unwrap()
            .len(),
        1
    );
    record(&store, observation(&site, "Secret X4", false));
    store.manage("dream", &site).unwrap();
    let new = pointer(&store, &site, "specs");
    assert_eq!(
        store.resolve(&site, &new).unwrap()["sources"],
        json!([3, 4, 5])
    );
    assert!(store.resolve(&site, &quote).is_ok());
    store.manage("disable", &site).unwrap();
    assert!(store.resolve(&site, &quote).is_err());
    assert!(store.resolve(&site, &new).is_err());
    assert!(store
        .observe(from_value(observation(&site, "Secret X5", false)).unwrap())
        .is_err());
    assert_eq!(store.manage("catalog", &site).unwrap()["sites"], json!([]));
    store.manage("enable", &site).unwrap();
    store.manage("dream", &site).unwrap();
    assert!(store.resolve(&site, &new).is_err());
    assert_ne!(new, pointer(&store, &site, "specs"));
}

#[test]
fn recommendations_on_earlier_pages_are_not_target_capabilities() {
    let db = Db::new();
    let store = db.open();
    let site = scope("https://b.test");
    for name in ["Secret X1", "Secret X2"] {
        let mut raw = observation(&site, name, false);
        let promo = observation(&site, "Advert X4", true);
        raw["snapshots"][0]
            .as_array_mut()
            .unwrap()
            .extend(promo["snapshots"][2].as_array().unwrap().iter().cloned());
        let note = record(&store, raw);
        assert_eq!(note["screens"][0], json!(["search"]));
    }
    store.manage("dream", &site).unwrap();
    let wiki = store.manage("wiki", &site).unwrap();
    let pages = wiki["pages"].as_array().unwrap();
    assert!(pages.iter().any(|p| p["role"] == "specs"));
    assert!(pages.iter().all(|p| p["role"] != "reviews"));
}

fn plan(
    store: &Store,
    site: &Scope,
    origins: &[&str],
    requirements: Value,
) -> pagereflex::Result<Value> {
    let request = json!({"scope":site,"allowed_origins":origins,
        "task":{"product":"Never stored R3","requirements":requirements}});
    store.plan(from_value(request).unwrap())
}

#[test]
fn exact_multicover_obeys_the_host_allow_list_and_rechecks_publication() {
    let db = Db::new();
    let store = db.open();
    let a = scope("https://a.test");
    let b = scope("https://b.test");
    let origins = ["https://a.test", "https://b.test"];
    train(&store, &a, true);
    train(&store, &b, false);
    let needs = json!([{"type":"reviews"},{"type":"specs","fields":["weight"]},{"type":"quote","sources":2}]);
    let result = plan(&store, &a, &origins, needs.clone()).unwrap();
    assert_eq!(result["status"], "covered");
    assert!(result["gaps"].as_array().unwrap().is_empty());
    assert!(!result.to_string().contains("Never stored"));
    let rows = result["selected"].as_array().unwrap();
    assert_eq!(rows.len(), 2);
    for (site, row) in [&a, &b].iter().zip(rows) {
        assert_eq!(row["origin"], json!(site)["origin"]);
        let bindings = row["bindings"].as_array().unwrap();
        assert_eq!(bindings.len(), 2);
        assert_eq!(bindings[1]["type"], "quote");
        for binding in bindings {
            let card = store
                .resolve(site, binding["pointer"].as_str().unwrap())
                .unwrap();
            assert_eq!(card["role"], binding["type"]);
        }
    }
    assert_eq!(rows[1]["bindings"][0]["fields"], json!(["mass"]));
    // Source B by itself covers both facts, despite A being listed first.
    let weight = json!([{"type":"quote"},{"type":"specs","fields":["weight"]}]);
    let only = plan(&store, &a, &origins, weight).unwrap();
    assert_eq!(only["selected"].as_array().unwrap().len(), 1);
    assert_eq!(only["selected"][0]["origin"], origins[1]);
    let partial = plan(&store, &a, &origins[..1], needs.clone()).unwrap();
    assert_eq!(partial["selected"], json!([]));
    assert_eq!(partial["gaps"].as_array().unwrap().len(), 2);
    assert_eq!(partial["gaps"][1]["missing"], 1);
    store.manage("disable", &b).unwrap();
    let missing = plan(&store, &a, &origins, needs).unwrap();
    assert_eq!(missing, partial);
    assert!(store
        .resolve(&b, rows[1]["bindings"][0]["pointer"].as_str().unwrap())
        .is_err());
}

#[test]
fn planner_never_inflates_sources_or_ignores_unknown_fields() {
    let db = Db::new();
    let store = db.open();
    let site = scope("https://a.test");
    train(&store, &site, false);
    let origins = ["https://a.test"];
    let quote = json!([{"type":"quote","sources":2}]);
    for bad in [
        "https://a.test",
        "https://a.test:443",
        "https://a.test:0443",
        "https://a.test/path",
    ] {
        assert!(plan(&store, &site, &[origins[0], bad], quote.clone()).is_err());
    }
    for needs in [
        json!([]),
        json!([{"type":"write"}]),
        json!([{"type":"quote","sources":0}]),
        json!([{"type":"specs"},{"type":"specs"}]),
        json!([{"type":"reviews","sources":9}]),
    ] {
        assert!(plan(&store, &site, &origins, needs).is_err());
    }
    let missing = plan(
        &store,
        &site,
        &origins,
        json!([{"type":"specs","fields":["weight","color"]}]),
    )
    .unwrap();
    assert_eq!(missing["status"], "gap");
    assert_eq!(missing["gaps"][0]["available"], 0);
    for field in ["workspace", "identity", "capability"] {
        let mut raw = json!(site);
        raw[field] = json!(if field == "capability" {
            "public-quote"
        } else {
            "other"
        });
        let foreign = from_value(raw).unwrap();
        let result = plan(&store, &foreign, &origins, json!([{"type":"quote"}]));
        if field == "capability" {
            assert!(result.is_err())
        } else {
            assert_eq!(result.unwrap()["status"], "gap")
        }
    }
    let forged = json!({"scope":site,"allowed_origins":origins,
        "task":{"product":"R3","requirements":[{"type":"quote","url":"https://elsewhere.test"}]}});
    assert!(from_value::<pagereflex::memory::PlanRequest>(forged).is_err());
}

#[test]
fn republished_role_replaces_its_relationships_without_resetting_quote() {
    let db = Db::new();
    let store = db.open();
    let a = scope("https://a.test");
    let b = scope("https://b.test");
    train(&store, &a, true);
    train(&store, &b, false);
    let relation = |from: &str, to: &str| {
        store.manage("catalog", &a).unwrap()["relations"]
            .as_array()
            .unwrap()
            .iter()
            .find(|r| r["from"]["role"] == from && r["to"]["role"] == to)
            .cloned()
            .unwrap_or(Value::Null)
    };
    let quote = relation("quote", "quote");
    let reviews = relation("reviews", "specs");
    assert_eq!(reviews["from"]["pointer"], pointer(&store, &a, "reviews"));
    assert!(reviews["revision"].is_string());
    record(&store, observation(&a, "Secret X3", false));
    assert!(relation("reviews", "specs").is_null());
    assert_eq!(relation("quote", "quote"), quote);
    for name in ["Secret X4", "Secret X4", "Secret X5"] {
        record(&store, observation(&a, name, true));
        store.manage("dream", &a).unwrap();
        if name == "Secret X4" {
            assert!(relation("reviews", "specs").is_null());
        }
        assert_eq!(relation("quote", "quote"), quote);
    }
    let repaired = relation("reviews", "specs");
    assert_ne!(repaired["revision"], reviews["revision"]);
    assert_eq!(repaired["to"], reviews["to"]);
    assert_eq!(repaired["from"]["pointer"], pointer(&store, &a, "reviews"));
    assert!(store
        .resolve(&a, reviews["from"]["pointer"].as_str().unwrap())
        .is_err());
}

#[test]
fn failed_visits_can_age_out_independent_support_without_republishing() {
    let db = Db::new();
    let store = db.open();
    let a = scope("https://a.test");
    let b = scope("https://b.test");
    train(&store, &a, true);
    train(&store, &b, false);
    let previous = pointer(&store, &a, "reviews");
    let survivor = pointer(&store, &b, "specs");
    let mut rejected = observation(&a, "Secret X3", true);
    rejected["verified"] = json!(false);
    for _ in 0..63 {
        record(&store, rejected.clone());
    }
    assert!(store.resolve(&a, &previous).is_err());
    assert!(store.resolve(&b, &survivor).is_ok());
    assert_eq!(store.manage("catalog", &a).unwrap()["relations"], json!([]));
    store.manage("dream", &a).unwrap();
    assert_eq!(store.manage("wiki", &a).unwrap()["pages"], json!([]));
}
