//! One JSON-lines session per invocation. The host controls the page, not the model.
use pagereflex::{lookup, Control, Host, Result, Step, View};
use serde::de::DeserializeOwned;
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

struct Channel;
impl Host for Channel {
    fn controls(&mut self) -> Result<Vec<Control>> {
        send(json!({"op": "controls"}))?;
        read()
    }

    fn act(&mut self, id: &str, step: Step, text: Option<&str>) -> Result<()> {
        send(json!({"op": "act", "step": step, "ref": id, "text": text}))?;
        if read::<bool>()? {
            Ok(())
        } else {
            Err("action refused")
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

fn main() {
    match read().and_then(|job| lookup(job, &mut Channel)) {
        Ok(result) => {
            let _ = send(json!({"op": "done", "result": result}));
        }
        Err(message) => {
            let _ = send(json!({"op":"stop","reason":message}));
            std::process::exit(1);
        }
    }
}
