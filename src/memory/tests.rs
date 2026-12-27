//! Lifecycle invariants independent of the browser fixture.
use super::*;
use crate::{evidence::Evidence, Control, View};
use std::{fs, path::PathBuf};

fn scope() -> Scope {
    Scope {
        workspace: "safety".into(),
        identity: "guest".into(),
        origin: "https://store.test".into(),
        capability: "public-quote".into(),
    }
}

fn verified(book: &mut Book, label: &str, subject: &str, capacity: bool, inferred: bool) -> u64 {
    use Step::*;
    let mut steps = vec![FillModel, Search, OpenModel, OpenOptions];
    if capacity {
        steps.push(ChooseCapacity);
    }
    steps.push(SelectSpec);
    let version = book.remember(
        &Recipe {
            scope: scope(),
            picker: label.into(),
            steps: steps.clone(),
        },
        subject.into(),
        vec!["查看配送".into()],
        inferred,
        None,
    );
    book.record(
        Evidence {
            outcome: "verified".into(),
            steps,
            quote_changed: true,
            linked_options: true,
            options_opened: true,
            ..Default::default()
        },
        Some(version),
        None,
        vec![],
    );
    version
}

fn fail(book: &mut Book) {
    book.record(
        Evidence {
            outcome: "failed".into(),
            ..Default::default()
        },
        None,
        None,
        vec![],
    );
}

fn card(book: &Book, role: &str) -> Value {
    book.history.render(&scope())["pages"]
        .as_array()
        .unwrap()
        .iter()
        .find(|p| p["role"] == role)
        .cloned()
        .unwrap_or(Value::Null)
}

#[test]
fn distinct_subjects_promote_repaired_binding_while_old_action_stays_blocked() {
    let mut b = Book::default();
    let name = "选择规格";
    verified(&mut b, name, "A", false, false);
    verified(&mut b, name, "A", false, false);
    verified(&mut b, name, "B", false, true);
    assert_eq!(b.inspect()["versions"][0]["status"], "candidate");
    assert_eq!(b.inspect()["versions"][0]["sources"], json!([1, 2]));
    verified(&mut b, name, "B", false, false);
    assert_eq!(b.inspect()["versions"][0]["status"], "active");
    b.publish("first".into());
    assert!(!b.history.ready());
    let search = card(&b, "search");
    b.contradict(Binding::new(name, false), Some(1), false, Step::OpenOptions);
    fail(&mut b);
    assert!(b.blocks(&Binding::new("选 择 规格", false)));
    assert!(!b.blocks(&Binding::new(name, true)));
    assert_eq!(card(&b, "search"), search);
    assert!(card(&b, "quote").is_null());
    assert!(card(&b, "options").is_null());
    assert_eq!(card(&b, "detail")["edges"], json!([]));
    assert!(!b.publish("again".into()));
    verified(&mut b, name, "C", true, false);
    verified(&mut b, name, "C", true, false);
    assert_eq!(b.inspect()["versions"][1]["status"], "candidate");
    verified(&mut b, name, "D", true, false);
    b.publish("repaired".into());
    assert_eq!(b.inspect()["versions"][0]["status"], "quarantined");
    assert_eq!(b.inspect()["versions"][1]["status"], "active");
    assert_eq!(b.inspect()["versions"][1]["replaces"], 1);
    assert_eq!(card(&b, "quote")["versions"], json!([2]));
    assert!(!b.history.ready());
    assert!(b.blocks(&Binding::new(name, false)));
}

#[test]
fn removing_one_dependency_retires_the_old_pointer_without_losing_other_support() {
    let mut b = Book::default();
    for (label, subject) in [("选择规格", "A"), ("切换规格", "B"), ("更换规格", "C")] {
        verified(&mut b, label, subject, false, false);
    }
    assert_eq!(b.compile(), "validated");
    b.publish("initial".into());
    let options = card(&b, "options");
    let search = card(&b, "search");
    assert!(b.history.ready());
    b.contradict(
        Binding::new("选择规格", false),
        Some(1),
        false,
        Step::OpenOptions,
    );
    fail(&mut b);
    assert!(!b.history.ready());
    assert_ne!(card(&b, "options")["pointer"], options["pointer"]);
    assert_eq!(card(&b, "options")["sources"], json!([2, 3]));
    assert_eq!(card(&b, "search"), search);
    for _ in 0..2 {
        assert_eq!(b.compile(), "quarantined");
    }
    for (label, subject) in [("调整版本", "D"), ("切换版本", "E"), ("更换版本", "F")] {
        verified(&mut b, label, subject, false, false);
    }
    assert_eq!(b.compile(), "validated");
    assert_eq!(b.inspect()["generalization"]["replaces"], 1);
    assert_eq!(b.inspect()["generalization"]["sources"], json!([5, 6, 7]));
    assert!(b.blocks(&Binding::new("选择规格", false)));
}

#[test]
fn eviction_demotes_rules_but_never_reauthorizes_failed_actions() {
    let mut b = Book::default();
    for subject in ["A", "B", "C"] {
        verified(&mut b, "选择规格", subject, false, false);
    }
    b.publish("first".into());
    assert!(b.history.ready());
    b.contradict(
        Binding::new("切换规格", false),
        None,
        false,
        Step::OpenOptions,
    );
    for _ in 0..62 {
        fail(&mut b);
    }
    assert_eq!(b.notes().as_array().unwrap().len(), LIMIT);
    assert!(!b.history.ready());
    assert_eq!(b.inspect()["versions"][0]["status"], "active");
    fail(&mut b);
    assert_eq!(b.inspect()["versions"][0]["status"], "candidate");
    verified(&mut b, "选择规格", "D", false, true);
    assert!(card(&b, "options").is_null());
    b.publish("again".into());
    assert!(card(&b, "options").is_null());
    for _ in 0..LIMIT {
        fail(&mut b);
    }
    assert!(b.blocks(&Binding::new("切换规格", false)));
    assert!(b.traces.is_empty());
    assert_eq!(b.inspect()["versions"][0]["status"], "superseded");
    for n in 0..LIMIT {
        b.contradict(
            Binding::new(&format!("label-{n}"), false),
            None,
            false,
            Step::OpenOptions,
        );
    }
    assert_eq!(b.counterexamples.len(), LIMIT);
    assert!(b.block_overflow);
    assert!(b.blocks(&Binding::new("切换规格", false)));
}

struct TempDb(PathBuf);
impl TempDb {
    fn new() -> Self {
        let dir = std::env::temp_dir().join(format!(
            "pr-lifecycle-{}-{:?}",
            std::process::id(),
            std::thread::current().id()
        ));
        fs::create_dir(&dir).unwrap();
        Self(dir.join("store.sqlite"))
    }
    fn open(&self) -> Store {
        Store::open(&self.0).unwrap()
    }
}
impl Drop for TempDb {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(self.0.parent().unwrap());
    }
}

#[test]
fn migration_never_promotes_legacy_success_or_exposes_new_rows_to_v1() {
    let db = TempDb::new();
    let s = scope();
    let previous = json!({
        "disabled":false,"serial":2,
        "versions":[
            {"id":1,"picker":"选择规格","steps":["open_options"],"status":"active","verified":99,"last_verified":1,"failures":0},
            {"id":2,"picker":"切换规格","steps":["open_options"],"status":"quarantined","verified":1,"last_verified":1,"failures":1}],
        "traces":[{"version":1,"subject":"legacy","alternatives":[]}],
        "learned":null,"effect_blocked":true,
        "history":{"serial":0,"runs":[],"edition":{"id":"old","effect_ready":true,"pages":[]}}
    });
    let old = Connection::open(&db.0).unwrap();
    let legacy_table = "CREATE TABLE books_v1(workspace TEXT,identity TEXT,origin TEXT,capability TEXT,book TEXT,lease TEXT,PRIMARY KEY(workspace,identity,origin,capability))";
    old.execute_batch(legacy_table).unwrap();
    old.execute(
        "INSERT INTO books_v1 VALUES(?,?,?,?,?,'lease')",
        params![
            s.workspace,
            s.identity,
            s.origin,
            s.capability,
            previous.to_string()
        ],
    )
    .unwrap();
    drop(old);
    let store = db.open();
    let (mut book, lease) = store.read(&s).unwrap();
    assert_eq!(book.schema, 2);
    assert!(!book.history.ready());
    assert_eq!(book.supported().count(), 0);
    assert!(book.blocks(&Binding::new("切换规格", false)));
    assert_eq!(book.compile(), "insufficient_or_conflicting");
    assert!(!book.publish("legacy".into()));
    verified(&mut book, "选择规格", "A", false, false);
    assert_eq!(book.inspect()["versions"][2]["status"], "candidate");
    assert_eq!(book.inspect()["versions"][2]["verified"], 1);
    store.save(&s, &book, &lease).unwrap();
    let rollback = Connection::open(&db.0).unwrap();
    rollback.execute_batch(legacy_table).unwrap();
    assert_eq!(
        rollback
            .query_row("SELECT count(*) FROM books_v1", [], |r| r.get::<_, i64>(0))
            .unwrap(),
        0
    );
    assert_eq!(db.open().manage("inspect", &s).unwrap(), book.inspect());
    let mut invalid = previous;
    invalid["schema"] = json!(3);
    assert!(matches!(
        Book::decode(&invalid.to_string()),
        Err("unsupported memory schema")
    ));
}

// A competing host finishes while the first reader waits for a view. There must
// be no lock over the browser call and no retry of a dispatched action.
struct WrongObject<'a> {
    writer: &'a Store,
    concurrent: &'static str,
    clicks: usize,
}

impl Host for WrongObject<'_> {
    fn controls(&mut self) -> Result<Vec<Control>> {
        let step = [
            Step::FillModel,
            Step::Search,
            Step::OpenModel,
            Step::OpenOptions,
        ][self.clicks];
        let name = ["搜索商品", "搜索", "A", "选择规格"][self.clicks];
        let role = ["searchbox", "button", "link", "button"][self.clicks];
        Ok(vec![Control {
            id: "h".into(),
            role: role.into(),
            name: name.into(),
            step: Some(step),
        }])
    }
    fn act(&mut self, _: &str, _: Step, _: Option<&str>) -> Result<()> {
        self.clicks += 1;
        Ok(())
    }
    fn choose(&mut self, _: &str, _: &[&str]) -> Result<usize> {
        panic!("unexpected inference")
    }
    fn view(&mut self) -> Result<View> {
        let s = scope();
        if self.clicks == 4 {
            match self.concurrent {
                "add" => {
                    let (mut b, l) = self.writer.read(&s)?;
                    verified(&mut b, "切换规格", "B", false, false);
                    self.writer.save(&s, &b, &l)?;
                }
                cmd => {
                    self.writer.manage(cmd, &s)?;
                }
            }
        }
        Ok(serde_json::from_value(json!({"url":"https://store.test/item","model":if self.clicks==4 {"B"} else {"A"},
           "expanders":["选择规格"],"targets":[{"name":"选择规格","handle":"h","effect":"options"}],"selected":[]})).unwrap())
    }
}

#[test]
fn concurrent_wrong_object_merges_only_negative_evidence_and_obeys_forget() {
    let job = || serde_json::from_value(json!({"scope":scope(),"model":"A","spec":"S"})).unwrap();
    for concurrent in ["add", "disable", "forget"] {
        let db = TempDb::new();
        let mut reader = db.open();
        let mut host = WrongObject {
            writer: &db.open(),
            concurrent,
            clicks: 0,
        };
        let result = reader.run(job(), &mut host, Policy::Exact, |_| {
            panic!("verifier called")
        });
        assert_eq!(host.clicks, 4);
        let (b, lease) = reader.read(&scope()).unwrap();
        if concurrent == "add" {
            assert_eq!(result.unwrap_err(), "unexpected product or origin");
            assert_eq!(
                b.notes()[1]["attempts"][0]["reason"],
                "wrong_product_or_origin"
            );
            assert_eq!(b.inspect()["counterexamples"][0]["run"], 2);
            assert_eq!(b.inspect()["traces"], 1);
            assert_eq!(b.inspect()["versions"][0]["picker"], "切换规格");
            for policy in [
                Policy::Off,
                Policy::Lexical,
                Policy::Effect,
                Policy::Exact,
                Policy::Wiki,
                Policy::Dream,
            ] {
                host.clicks = 0;
                let revisit = reader.run(job(), &mut host, policy, |_| panic!("verifier called"));
                assert_eq!(revisit.unwrap_err(), "blocked binding");
                assert_eq!(host.clicks, 3);
            }
        } else {
            assert_eq!(result.unwrap_err(), "memory changed, stale write discarded");
            assert!(b.counterexamples.is_empty());
            assert_eq!(b.disabled, concurrent == "disable");
            assert_eq!(lease.is_none(), concurrent == "forget");
        }
    }
}
