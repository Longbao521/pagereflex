//! Observe existing host calls without adding reads, decisions, or retries.
//! Only Evidence is serializable. Live bindings and comparison values die
//! with the recorder, including on a failed or interrupted lookup.
use crate::{Control, Host, Job, Outcome, Result, Step, View};
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Evidence {
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub action_driver: Option<ActionDriver>,
    pub route: String,
    pub outcome: String,
    pub events: Vec<Event>,
    pub steps: Vec<Step>,
    pub options_opened: bool,
    pub linked_options: bool,
    pub quote_changed: bool,
    pub paginated: bool,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub(crate) enum Event {
    Surface {
        fingerprint: crate::discovery::Fingerprint,
    },
    Context {
        acknowledged: bool,
    },
    Controls {
        after: Option<Step>,
        count: usize,
        searchboxes: usize,
        buttons: usize,
        links: usize,
        model_matches: usize,
        spec_matches: usize,
    },
    Decision {
        candidates: usize,
        // None means the host did not return a decision.
        in_bounds: Option<bool>,
    },
    Action {
        step: Step,
        role: Role,
        parameter: Option<Parameter>,
        linked_to_options: bool,
        #[serde(default)]
        dispatch: Dispatch,
        acknowledged: bool,
    },
    View {
        after: Option<Step>,
        same_model: bool,
        same_origin: bool,
        same_page: Option<bool>,
        expanders: usize,
        has_linked_picker: bool,
        #[serde(default)]
        capacity_visible: bool,
        #[serde(default)]
        shipping_visible: bool,
        options_visible: bool,
        option_count: usize,
        spec_available: bool,
        selection_count: usize,
        same_spec: bool,
        quote_visible: bool,
        quote_matches_spec: bool,
        selection_changed: Option<bool>,
        sku_changed: Option<bool>,
        version_changed: Option<bool>,
        price_changed: Option<bool>,
    },
    ReadFailed {
        operation: Read,
    },
    Terminal {
        reason: Reason,
        verification: Verification,
    },
}

#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Dispatch {
    Rejected,
    Sent,
    SentUnverified,
    #[default]
    Unknown,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Read {
    Controls,
    View,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Role {
    Searchbox,
    Button,
    Link,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Parameter {
    Model,
    Spec,
    Picker,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Verification {
    Accepted,
    Rejected,
    Interrupted,
    NotReached,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Reason {
    QuoteVerified,
    ObservationVerified,
    StockOut,
    VerifierRejected,
    VerifierInterrupted,
    MissingControl,
    AmbiguousControl,
    RepeatedResults,
    PaginationBudgetExhausted,
    InconsistentDisclosure,
    MissingEvidence,
    CapabilityRemoved,
    WrongEffect,
    KnownCounterexample,
    StaleBinding,
    UnknownOutcome,
    BlockedChoice,
    WrongPage,
    InvalidOptions,
    InvalidQuote,
    HostFailure,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum ActionDriver {
    Cdp,
}

// Never derive Serialize on this transient state.
struct Previous {
    url: String,
    on_target: bool,
    binding: Option<String>,
    options_visible: bool,
    selection: Vec<String>,
    quote: Option<(String, String, u64)>,
}

pub(crate) struct Recorder<'a, H: Host> {
    host: &'a mut H,
    origin: String,
    model: String,
    spec: String,
    previous: Option<Previous>,
    linked_ref: Option<String>,
    pending: Option<(Step, bool)>,
    evidence: Evidence,
}

impl<'a, H: Host> Recorder<'a, H> {
    pub(crate) fn new(host: &'a mut H, job: &Job) -> Self {
        Self {
            host,
            origin: format!("{}/", job.scope.origin),
            model: job.model.clone(),
            spec: job.spec.clone(),
            previous: None,
            linked_ref: None,
            pending: None,
            evidence: Evidence {
                action_driver: job.action_driver,
                ..Evidence::default()
            },
        }
    }

    pub(crate) fn finish(mut self, route: &str, result: &Result<Outcome>) -> Evidence {
        use Reason::*;
        use Verification::*;
        self.evidence.route = match route {
            "none" | "exact" | "structure" | "model" | "dream" | "lexical" | "wiki" | "effect"
            | "abstain" => route,
            _ => "none",
        }
        .into();
        let (outcome, reason, verification) = match result {
            Ok(out) if out.offer.is_some() => ("verified", QuoteVerified, Accepted),
            Ok(_) => ("unavailable", StockOut, Accepted),
            Err("host rejected evidence") => ("failed", VerifierRejected, Rejected),
            Err("verifier interrupted") => ("failed", VerifierInterrupted, Interrupted),
            Err(error) => {
                let reason = match *error {
                    "missing control" => MissingControl,
                    "ambiguous control" => AmbiguousControl,
                    "inconsistent disclosure" => InconsistentDisclosure,
                    "missing disclosure evidence" => MissingEvidence,
                    "missing disclosure capability" => CapabilityRemoved,
                    "blocked binding" => KnownCounterexample,
                    "stale binding" => StaleBinding,
                    "outcome unknown" | "sent but unverified" => UnknownOutcome,
                    "wrong disclosure effect" => WrongEffect,
                    "repeated results" => RepeatedResults,
                    "pagination budget exhausted" => PaginationBudgetExhausted,
                    "choice outside read-only policy"
                    | "invalid choice"
                    | "no picker candidates"
                    | "no permitted disclosure button"
                    | "no unique disclosure button" => BlockedChoice,
                    "unexpected product or origin" => WrongPage,
                    "hidden options" | "missing or ambiguous options" => InvalidOptions,
                    "quote not ready" | "unverified quote" => InvalidQuote,
                    _ => HostFailure,
                };
                ("failed", reason, NotReached)
            }
        };
        self.evidence.outcome = outcome.into();
        self.evidence.events.push(Event::Terminal {
            reason,
            verification,
        });
        self.evidence
    }

    fn observe(&mut self, view: &View) {
        let same_model = view.model == self.model;
        let same_origin = view.url.starts_with(&self.origin);
        let on_target = same_model && same_origin;
        let before = self.previous.as_ref();
        let same_page = before.map(|v| v.url == view.url);
        let quote = view.quote.as_ref();
        let pair = before.and_then(|v| v.quote.as_ref()).zip(quote);
        let sku_changed = pair.map(|(old, new)| old.0 != new.sku);
        let version_changed = pair.map(|(old, new)| old.1 != new.version);
        let options_visible = view.options.is_some();
        let picker = view.linked_picker();
        let pending = self.pending.take();
        // Attribute an effect only to the immediately preceding acknowledged
        // step and only across two views of the same in-scope product.
        if let (Some(old), Some((step, linked))) = (before, pending) {
            if old.on_target && on_target && old.url == view.url {
                if matches!(step, Step::OpenOptions | Step::ChooseCapacity)
                    && !old.options_visible
                    && options_visible
                {
                    self.evidence.options_opened = true;
                    self.evidence.linked_options |= linked;
                }
                if step == Step::SelectSpec {
                    self.evidence.quote_changed |=
                        sku_changed == Some(true) || version_changed == Some(true);
                }
            }
        }
        self.evidence.events.push(Event::View {
            after: pending.map(|p| p.0),
            same_model,
            same_origin,
            same_page,
            expanders: view.expanders.len(),
            has_linked_picker: picker.is_some(),
            capacity_visible: view.capacity,
            shipping_visible: view.shipping,
            options_visible,
            option_count: view.options.as_ref().map_or(0, Vec::len),
            spec_available: view
                .options
                .as_ref()
                .is_some_and(|o| o.contains(&self.spec)),
            selection_count: view.selected.len(),
            same_spec: view.selected == [self.spec.as_str()],
            quote_visible: quote.is_some(),
            quote_matches_spec: quote.is_some_and(|q| q.spec == self.spec),
            selection_changed: before.map(|v| v.selection != view.selected),
            sku_changed,
            version_changed,
            price_changed: pair.map(|(old, new)| old.2 != new.price),
        });
        self.previous = Some(Previous {
            url: view.url.clone(),
            on_target,
            binding: view.linked_target().map(|t| t.handle.clone()),
            options_visible,
            selection: view.selected.clone(),
            quote: quote.map(|q| (q.sku.clone(), q.version.clone(), q.price)),
        });
    }
}

impl<H: Host> Host for Recorder<'_, H> {
    fn context(&mut self, index: &serde_json::Value) -> Result<()> {
        let result = self.host.context(index);
        self.evidence.events.push(Event::Context {
            acknowledged: result.is_ok(),
        });
        result
    }

    fn controls(&mut self) -> Result<Vec<Control>> {
        self.linked_ref = None;
        let nodes = self.host.controls().inspect_err(|_| {
            self.evidence.events.push(Event::ReadFailed {
                operation: Read::Controls,
            });
        })?;
        self.linked_ref = self
            .previous
            .as_ref()
            .and_then(|v| v.binding.as_deref())
            .filter(|id| {
                nodes.iter().filter(|n| n.id == *id).count() == 1
                    && nodes
                        .iter()
                        .any(|n| n.id == *id && n.step == Some(Step::OpenOptions))
            })
            .map(str::to_owned);
        let count = |role: &str| nodes.iter().filter(|n| n.role == role).count();
        self.evidence.events.push(Event::Controls {
            after: self.evidence.steps.last().copied(),
            count: nodes.len(),
            searchboxes: count("searchbox"),
            links: count("link"),
            buttons: count("button"),
            model_matches: nodes
                .iter()
                .filter(|n| n.role == "link" && n.name == self.model)
                .count(),
            spec_matches: nodes
                .iter()
                .filter(|n| n.role == "button" && n.name == self.spec)
                .count(),
        });
        Ok(nodes)
    }

    fn act(&mut self, id: &str, step: Step, text: Option<&str>) -> Result<()> {
        let (role, parameter) = match step {
            Step::FillModel => (Role::Searchbox, Some(Parameter::Model)),
            Step::OpenModel => (Role::Link, Some(Parameter::Model)),
            Step::OpenOptions => (Role::Button, Some(Parameter::Picker)),
            Step::SelectSpec => (Role::Button, Some(Parameter::Spec)),
            Step::Search | Step::ChooseCapacity | Step::NextPage => (Role::Button, None),
        };
        let linked = self.linked_ref.take().as_deref() == Some(id) && step == Step::OpenOptions;
        let result = self.host.act(id, step, text);
        self.evidence.events.push(Event::Action {
            step,
            role,
            parameter,
            linked_to_options: linked,
            dispatch: match result {
                Ok(()) => Dispatch::Sent,
                Err("stale binding") => Dispatch::Rejected,
                Err("sent but unverified") => Dispatch::SentUnverified,
                Err(_) => Dispatch::Unknown,
            },
            acknowledged: result.is_ok(),
        });
        self.pending = result.is_ok().then_some((step, linked));
        if result.is_ok() {
            self.evidence.steps.push(step);
            self.evidence.paginated |= step == Step::NextPage;
        }
        result
    }

    fn view(&mut self) -> Result<View> {
        self.linked_ref = None;
        let view = self.host.view().inspect_err(|_| {
            self.pending = None;
            self.evidence.events.push(Event::ReadFailed {
                operation: Read::View,
            });
        })?;
        self.observe(&view);
        Ok(view)
    }

    fn choose(&mut self, goal: &str, choices: &[&str]) -> Result<usize> {
        let result = self.host.choose(goal, choices);
        self.evidence.events.push(Event::Decision {
            candidates: choices.len(),
            in_bounds: result.ok().map(|index| index < choices.len()),
        });
        result
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::{from_value, json};

    struct Shop {
        visible: bool,
        selected: bool,
    }

    fn job() -> Job {
        from_value(json!({
            "scope": {"workspace":"private", "identity":"private", "origin":"https://private.test",
                      "capability":"public-quote"},
            "model":"private model", "spec":"private spec"
        }))
        .unwrap()
    }

    impl Host for Shop {
        fn controls(&mut self) -> Result<Vec<Control>> {
            Ok(from_value(json!([
                {"ref":"private ref","step":"open_options","role":"button","name":"Private"},
                {"ref":"private other","role":"button","name":"Other"},
                {"ref":"private unknown","role":"private role","name":"private name"}
            ]))
            .unwrap())
        }

        fn act(&mut self, id: &str, step: Step, _: Option<&str>) -> Result<()> {
            if id == "reject" {
                return Err("private failure");
            }
            self.visible |= step == Step::OpenOptions;
            self.selected |= step == Step::SelectSpec;
            Ok(())
        }

        fn view(&mut self) -> Result<View> {
            let spec = if self.selected {
                "private spec"
            } else {
                "private initial"
            };
            Ok(from_value(json!({
                "url":"https://private.test/item", "model":"private model",
                "expanders":["Private","Other"],
                "targets":[{"name":"Private","handle":"private ref","effect":"options"},{"name":"Other","handle":"private other","effect":"other"}],
                "selected":[spec], "options":self.visible.then_some(["private spec"]),
                "quote":{"sku":spec,"price":7654321,"version":"private token","spec":spec},
            }))
            .unwrap())
        }

        fn choose(&mut self, _: &str, _: &[&str]) -> Result<usize> {
            Ok(0)
        }
    }

    #[test]
    fn records_redacted_transitions_in_dispatch_order() {
        let mut shop = Shop {
            visible: false,
            selected: false,
        };
        let mut r = Recorder::new(&mut shop, &job());
        r.act("private input", Step::FillModel, Some("private model"))
            .unwrap();
        r.act("private next", Step::NextPage, None).unwrap();
        r.view().unwrap();
        r.controls().unwrap();
        r.choose("private goal", &["Private", "Other"]).unwrap();
        r.act("private ref", Step::OpenOptions, None).unwrap();
        r.view().unwrap();
        r.act("private spec", Step::SelectSpec, None).unwrap();
        let view = r.view().unwrap();
        let outcome = Outcome {
            url: view.url,
            model: view.model,
            spec: "private spec".into(),
            offer: view.quote,
            mode: "explored",
            hits: 0,
            drift_at: None,
            candidate: None,
        };
        let e = r.finish("model", &Ok(outcome));
        assert!(e.paginated && e.options_opened && e.linked_options && e.quote_changed);
        assert_eq!(e.outcome, "verified");
        assert!(matches!(
            e.events[4],
            Event::Decision {
                in_bounds: Some(true),
                ..
            }
        ));
        assert!(matches!(
            e.events[8],
            Event::View {
                same_model: true,
                same_spec: true,
                sku_changed: Some(true),
                version_changed: Some(false),
                selection_changed: Some(true),
                ..
            }
        ));
        let raw = serde_json::to_string(&e).unwrap();
        for secret in ["private", "7654321", "other", "https"] {
            assert!(!raw.to_lowercase().contains(secret));
        }
        assert_eq!(serde_json::from_str::<Evidence>(&raw).unwrap(), e);
    }

    #[test]
    fn no_link_credit_without_both_binding_and_effect() {
        for (visible, id) in [(true, "private ref"), (false, "private other")] {
            let mut shop = Shop {
                visible,
                selected: true,
            };
            let mut r = Recorder::new(&mut shop, &job());
            r.view().unwrap();
            r.controls().unwrap();
            r.act(id, Step::OpenOptions, None).unwrap();
            r.view().unwrap();
            r.act("private spec", Step::SelectSpec, None).unwrap();
            r.view().unwrap();
            let e = r.finish("exact", &Err("host rejected evidence"));
            assert_eq!(e.options_opened, !visible);
            assert!(!e.linked_options && !e.quote_changed);
            assert!(matches!(
                e.events.last(),
                Some(Event::Terminal {
                    verification: Verification::Rejected,
                    ..
                })
            ));
        }
    }

    #[test]
    fn distinguishes_verified_stock_out_from_interrupted_verification() {
        let mut shop = Shop {
            visible: true,
            selected: false,
        };
        let mut r = Recorder::new(&mut shop, &job());
        r.context(&json!({"private": "private context"})).unwrap();
        let stopped = Outcome {
            url: "private url".into(),
            model: "private model".into(),
            spec: "private spec".into(),
            offer: None,
            mode: "stopped",
            hits: 0,
            drift_at: None,
            candidate: None,
        };
        let e = r.finish("wiki", &Ok(stopped));
        assert_eq!(e.outcome, "unavailable");
        assert!(matches!(
            e.events.last(),
            Some(Event::Terminal {
                reason: Reason::StockOut,
                verification: Verification::Accepted,
            })
        ));
        assert!(!serde_json::to_string(&e).unwrap().contains("private"));
        let r = Recorder::new(&mut shop, &job());
        let e = r.finish("wiki", &Err("verifier interrupted"));
        assert_eq!(e.outcome, "failed");
        assert!(matches!(
            e.events.last(),
            Some(Event::Terminal {
                verification: Verification::Interrupted,
                ..
            })
        ));
    }

    #[test]
    fn refused_actions_are_visible_but_never_counted_as_steps() {
        let mut shop = Shop {
            visible: false,
            selected: false,
        };
        let mut r = Recorder::new(&mut shop, &job());
        let error = r.act("reject", Step::NextPage, None).unwrap_err();
        let e = r.finish("private route", &Err(error));
        assert_eq!(e.outcome, "failed");
        assert!(e.steps.is_empty() && !e.paginated);
        assert!(matches!(
            e.events.as_slice(),
            [
                Event::Action {
                    acknowledged: false,
                    ..
                },
                Event::Terminal {
                    reason: Reason::HostFailure,
                    ..
                }
            ]
        ));
        assert!(!serde_json::to_string(&e).unwrap().contains("private"));
    }
}
