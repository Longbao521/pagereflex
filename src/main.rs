//! One JSON-lines session per invocation. The host controls the page, not the model.
use pagereflex::memory::{Policy, Query, Store};
use pagereflex::{lookup, Control, Host, Result, Step, View};
use serde::de::DeserializeOwned;
use serde::Deserialize;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Request {
    scope: pagereflex::Scope,
    #[serde(default)]
    query: Query,
    pointer: Option<String>,
    run: Option<u64>,
}
use serde_json::{json, Value};
use std::io::{self, BufRead, Write};

fn read<T: DeserializeOwned>() -> Result<T> {
    let mut line = String::new();
    io::stdin()
        .lock()
        .read_line(&mut line)
        .map_err(|_| "host disconnected")?;
    serde_json::from_str(&line).map_err(|_| "invalid host message")
}

fn send(message: Value) -> Result<()> {
    let mut writer = io::stdout().lock();
    writeln!(writer, "{message}")
        .and_then(|_| writer.flush())
        .map_err(|_| "output failed")
}

/// Refuse legacy name-only transports before asking them to perform any action.
fn start() -> Result<pagereflex::Job> {
    let job: pagereflex::Job = read()?;
    if job.binding_protocol != 2 {
        return Err("binding protocol 2 required");
    }
    send(json!({"op":"bind","version":2}))?;
    if !read::<bool>()? {
        return Err("binding protocol refused");
    }
    Ok(job)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Receipt {
    state: String,
    #[serde(rename = "ref")]
    handle: String,
    step: Step,
}

struct Channel;
impl Host for Channel {
    fn context(&mut self, index: &Value) -> Result<()> {
        send(json!({"op":"context","index":index}))?;
        if read::<bool>()? {
            Ok(())
        } else {
            Err("context refused")
        }
    }
    fn controls(&mut self) -> Result<Vec<Control>> {
        send(json!({"op": "controls"}))?;
        read()
    }

    fn act(&mut self, id: &str, step: Step, text: Option<&str>) -> Result<()> {
        send(json!({"op": "act", "step": step, "ref": id, "text": text}))?;
        let receipt: Receipt = read().map_err(|_| "outcome unknown")?;
        if receipt.handle != id || receipt.step != step {
            return Err("outcome unknown");
        }
        match receipt.state.as_str() {
            "sent" => Ok(()),
            "rejected" => Err("stale binding"),
            "sent_unverified" => Err("sent but unverified"),
            _ => Err("outcome unknown"),
        }
    }

    fn view(&mut self) -> Result<View> {
        send(json!({"op":"view"}))?;
        read()
    }

    fn choose(&mut self, goal: &str, choices: &[&str]) -> Result<usize> {
        send(json!({"op":"choose", "goal":goal, "choices": choices}))?;
        read()
    }
}

fn run(route: &mut &'static str) -> Result<Value> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    if args.is_empty() {
        let result = lookup(start()?, &mut Channel)?;
        return Ok(json!({"op":"done","result":result}));
    }
    if let [mode, command, path] = args.as_slice() {
        if mode == "memory" {
            let store = Store::open(path)?;
            if command == "plan" {
                return store.plan(read()?);
            }
            if command == "observe" {
                return store.observe(read()?);
            }
            if matches!(command.as_str(), "inject" | "resolve" | "evidence") {
                let req: Request = read()?;
                return match command.as_str() {
                    "inject" => store.inject(&req.scope, &req.query),
                    "resolve" => store.resolve(&req.scope, &req.pointer.ok_or("missing pointer")?),
                    _ => store.evidence(&req.scope, req.run.ok_or("missing run")?),
                };
            }
            return store.manage(command, &read()?);
        }
    }
    let usage =
        "usage: pagereflex [--db PATH [exact|dream|lexical|wiki|effect|off] | memory COMMAND PATH]";
    if !matches!(args.len(), 2 | 3) || args[0] != "--db" {
        return Err(usage);
    }
    let policy = match args.get(2).map(String::as_str).unwrap_or("exact") {
        "exact" => Policy::Exact,
        "wiki" => Policy::Wiki,
        "effect" => Policy::Effect,
        "dream" => Policy::Dream,
        "lexical" => Policy::Lexical,
        "off" => Policy::Off,
        _ => return Err(usage),
    };
    let mut store = Store::open(&args[1])?;
    let result = store.run(start()?, &mut Channel, policy, |outcome| {
        send(json!({"op":"verify","result":outcome}))?;
        read::<bool>()
    });
    *route = store.route;
    Ok(json!({"op":"done","result":result?,"route":route}))
}

fn main() {
    let mut route = "none";
    match run(&mut route) {
        Ok(message) => {
            if send(message).is_err() {
                std::process::exit(1);
            }
        }
        Err(reason) => {
            let _ = send(json!({"op":"stop","reason":reason,"route":route}));
            std::process::exit(1);
        }
    }
}
