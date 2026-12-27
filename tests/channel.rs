//! Exercise stdio negotiation and mismatched or missing action receipts.
use serde_json::{json, Value};
use std::io::Write;
use std::process::{Command, Stdio};

fn run(messages: Vec<Value>) -> Vec<Value> {
    let mut child = Command::new(env!("CARGO_BIN_EXE_pagereflex"))
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
        .unwrap();
    let mut input = child.stdin.take().unwrap();
    for message in messages {
        writeln!(input, "{message}").unwrap();
    }
    drop(input);
    let output = child.wait_with_output().unwrap();
    assert!(!output.status.success());
    String::from_utf8(output.stdout)
        .unwrap()
        .lines()
        .map(|line| serde_json::from_str(line).unwrap())
        .collect()
}

fn job() -> Value {
    json!({
        "scope":{"workspace":"test","identity":"guest","origin":"https://shop.test","capability":"public-quote"},
        "model":"R1","spec":"256 GB","prior":null
    })
}

#[test]
fn legacy_and_refusing_hosts_stop_before_controls() {
    let legacy = run(vec![job()]);
    assert_eq!(legacy.len(), 1);
    assert_eq!(legacy[0]["reason"], "binding protocol 2 required");
    let mut current = job();
    current["binding_protocol"] = json!(2);
    let declined = run(vec![current, json!(false)]);
    assert_eq!(declined.len(), 2);
    assert_eq!(declined[0], json!({"op":"bind","version":2}));
    assert_eq!(declined[1]["reason"], "binding protocol refused");
}

#[test]
fn rejected_unknown_or_unverified_receipts_never_retry() {
    let mut current = job();
    current["binding_protocol"] = json!(2);
    let controls = json!([{"role":"searchbox","name":"搜索商品","ref":"a1","step":"fill_model"}]);
    for (receipt, reason) in [
        (None, "outcome unknown"),
        (Some(json!(true)), "outcome unknown"),
        (
            Some(json!({"ref":"a1","step":"search","state":"sent"})),
            "outcome unknown",
        ),
        (
            Some(json!({"ref":"a2","step":"fill_model","state":"sent"})),
            "outcome unknown",
        ),
        (
            Some(json!({"ref":"a1","step":"fill_model","state":"rejected"})),
            "stale binding",
        ),
        (
            Some(json!({"ref":"a1","step":"fill_model","state":"sent_unverified"})),
            "sent but unverified",
        ),
    ] {
        let mut messages = vec![current.clone(), json!(true), controls.clone()];
        messages.extend(receipt);
        let replies = run(messages);
        assert_eq!(
            replies
                .iter()
                .map(|m| m["op"].as_str().unwrap())
                .collect::<Vec<_>>(),
            ["bind", "controls", "act", "stop"]
        );
        assert_eq!(replies[3]["reason"], reason);
    }
}
