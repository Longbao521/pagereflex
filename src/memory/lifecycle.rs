//! A verified observation may teach a rule. A proposed action may never certify
//! itself. The action veto is independent of how the candidate was selected.
use super::{Book, Generalization, Recipe, Status, Step, Trace, Version, LIMIT};
use crate::{dream, Result};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::collections::BTreeSet;

/// The enclosing book supplies workspace, identity, exact origin and capability.
/// No page text, object, list position, decision source or transient ref in this key.
#[derive(Clone, Debug, Serialize, Deserialize, PartialEq, Eq)]
pub(super) struct Binding {
    digest: String,
    via_capacity: bool,
}

impl Binding {
    pub(super) fn new(name: &str, via_capacity: bool) -> Self {
        let normalized = name.split_whitespace().collect::<String>().to_lowercase();
        Self {
            digest: format!("{:x}", Sha256::digest(normalized)),
            via_capacity,
        }
    }

    fn matches(&self, version: &Version) -> bool {
        *self
            == Self::new(
                &version.picker,
                version.steps.contains(&Step::ChooseCapacity),
            )
    }
}

#[derive(Serialize, Deserialize)]
pub(super) struct Counterexample {
    pub(super) binding: Binding,
    step: Step,
    run: u64,
    version: Option<u64>,
}

#[derive(Default, Serialize, Deserialize)]
pub(super) struct Attempt {
    pub(super) source: String,
    pub(super) version: Option<u64>,
    pub(super) rule_revision: Option<u64>,
    pub(super) card_revision: Option<String>,
    pub(super) multiple: bool,
    pub(super) expected: Option<String>,
    pub(super) reason: String,
}

impl Book {
    pub(super) fn decode(raw: &str) -> Result<Self> {
        let mut book: Self = serde_json::from_str(raw).map_err(|_| "invalid memory record")?;
        match book.schema {
            2 => {}
            0 | 1 => {
                // Legacy successes lack proof that the inspected node was used.
                // Keep the notes and hints; never infer an activation or a new card.
                book.schema = 2;
                book.history.retire_legacy();
                book.learned = None;
                book.traces.clear();
                for version in &mut book.versions {
                    if version.status.usable() {
                        version.status = Status::Superseded;
                        version.reason = Some("legacy_unbound".into());
                    }
                    if version.status == Status::Quarantined {
                        book.counterexamples.push(Counterexample {
                            binding: Binding::new(
                                &version.picker,
                                version.steps.contains(&Step::ChooseCapacity),
                            ),
                            run: 0,
                            step: Step::OpenOptions,
                            version: Some(version.id),
                        });
                    }
                }
            }
            _ => return Err("unsupported memory schema"),
        }
        Ok(book)
    }

    pub(super) fn blocks(&self, binding: &Binding) -> bool {
        self.block_overflow || self.counterexamples.iter().any(|c| c.binding == *binding)
    }

    /// Called only for an observed, contradictory effect. Ambiguity, network
    /// failure, missing stock and an unclassified rejection do not teach a veto.
    pub(super) fn contradict(
        &mut self,
        binding: Binding,
        version: Option<u64>,
        via_rule: bool,
        step: Step,
    ) {
        if self.blocks(&binding) {
            return;
        }
        let mut affected = Vec::new();
        for v in self
            .versions
            .iter_mut()
            .filter(|v| v.status.live() && binding.matches(v))
        {
            v.status = Status::Quarantined;
            v.reason = Some("wrong_effect".into());
            v.failures += 1;
            affected.push(v.id);
        }
        if via_rule
            || self
                .learned
                .as_ref()
                .is_some_and(|g| affected.iter().any(|id| g.dependencies.contains(id)))
        {
            self.retire_rule();
        }
        if self.counterexamples.len() < LIMIT {
            self.counterexamples.push(Counterexample {
                binding,
                step,
                run: self.history.next_id(),
                version,
            });
        } else {
            // Never turn eviction into reauthorization.
            self.block_overflow = true;
        }
        self.refresh_support();
    }

    pub(super) fn retire_rule(&mut self) {
        if let Some(g) = self.learned.as_mut() {
            if g.status == Status::Active {
                g.status = Status::Quarantined;
                self.relearn_after = self.history.next_id();
            }
        }
    }

    pub(super) fn remember(
        &mut self,
        recipe: &Recipe,
        subject: String,
        alternatives: Vec<String>,
        inferred: bool,
        replaced: Option<u64>,
    ) -> u64 {
        let now = super::now();
        // Pagination is a guarded loop, not a fixed number of clicks.
        let steps: Vec<_> = recipe
            .steps
            .iter()
            .copied()
            .filter(|s| *s != Step::NextPage)
            .collect();
        let mut id = None;
        let mut predecessor = replaced;
        for v in self
            .versions
            .iter_mut()
            .filter(|v| v.picker == recipe.picker)
        {
            if v.status.live() && v.steps == steps {
                v.verified += 1;
                v.last_verified = now;
                if v.status == Status::Suspect && !inferred {
                    v.status = Status::Candidate;
                    v.reason = None;
                }
                id = Some(v.id);
            } else {
                if v.status.live() {
                    v.status = Status::Superseded;
                    v.reason = Some("path_changed".into());
                }
                predecessor = Some(v.id);
            }
        }
        let version = id.unwrap_or_else(|| {
            self.serial += 1;
            self.versions.push(Version {
                id: self.serial,
                picker: recipe.picker.clone(),
                steps,
                status: Status::Candidate,
                verified: 1,
                last_verified: now,
                failures: 0,
                replaces: predecessor,
                reason: None,
                independent_subjects: 0,
            });
            if self.versions.len() > LIMIT {
                self.versions.remove(0);
            }
            self.serial
        });
        self.traces.push(Trace {
            run: Some(self.history.next_id()),
            version,
            subject,
            alternatives,
            inferred,
        });
        version
    }

    /// Recalculate support on every append, including failed visits that age
    /// out a previous independent observation. Multiple clicks get one vote.
    pub(super) fn refresh_support(&mut self) {
        for v in self.versions.iter_mut().filter(|v| v.status.live()) {
            let samples = self
                .traces
                .iter()
                .filter(|t| t.version == v.id && !t.inferred)
                .map(|t| &t.subject)
                .collect::<BTreeSet<_>>();
            v.independent_subjects = samples.len();
            if !self.traces.iter().any(|t| t.version == v.id) {
                v.status = Status::Superseded;
                v.reason = Some("support_expired".into());
            } else if v.status != Status::Suspect {
                v.status = if samples.len() >= 2 {
                    Status::Active
                } else {
                    Status::Candidate
                };
            }
        }
        let usable: BTreeSet<_> = self.supported().map(|v| v.id).collect();
        if self.learned.as_ref().is_some_and(|g| {
            g.status == Status::Active
                && (g.dependencies.iter().any(|id| !usable.contains(id))
                    || g.sources
                        .iter()
                        .any(|id| !self.traces.iter().any(|t| t.run == Some(*id))))
        }) {
            self.learned = None;
        }
        self.history.revoke_dependencies(&usable, &self.traces);
    }

    pub(super) fn compile(&mut self) -> &'static str {
        if self.disabled {
            return "disabled";
        }
        let quarantined = self
            .learned
            .as_ref()
            .is_some_and(|g| g.status == Status::Quarantined);
        let mut examples = Vec::new();
        let mut dependencies = BTreeSet::new();
        let mut sources = Vec::new();
        let mut path: Option<&Vec<Step>> = None;
        for trace in self.traces.iter().filter(|t| !t.inferred) {
            let Some(run) = trace.run.filter(|id| *id > self.relearn_after) else {
                continue;
            };
            let Some(v) = self
                .versions
                .iter()
                .find(|v| v.id == trace.version && v.status.usable())
            else {
                continue;
            };
            if path.is_some_and(|p| p != &v.steps) {
                if !quarantined {
                    self.learned = None;
                }
                return "mixed_paths";
            }
            path = Some(&v.steps);
            dependencies.insert(v.id);
            sources.push(run);
            examples.push(dream::Example {
                subject: trace.subject.clone(),
                picker: v.picker.clone(),
                alternatives: trace.alternatives.clone(),
            });
        }
        let (Some(rule), Some(steps)) = (dream::compile(&examples), path) else {
            if quarantined {
                return "quarantined";
            }
            self.learned = None;
            return "insufficient_or_conflicting";
        };
        if self.learned.as_ref().is_some_and(|g| {
            g.status == Status::Active
                && g.rule == rule
                && &g.steps == steps
                && g.sources == sources
        }) {
            return "validated";
        }
        self.rule_serial += 1;
        self.learned = Some(Generalization {
            rule,
            steps: steps.clone(),
            hits: 0,
            status: Status::Active,
            revision: self.rule_serial,
            replaces: self.learned.as_ref().map(|g| g.revision),
            dependencies,
            sources,
        });
        "validated"
    }
}
