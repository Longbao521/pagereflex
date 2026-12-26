//! Offline induction for one scope and path shape, in observation order.
use serde::{Deserialize, Serialize};
use std::collections::BTreeSet;

pub(crate) struct Example {
    pub subject: String,
    pub picker: String,
    pub alternatives: Vec<String>,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub(crate) enum Direction {
    Prefix,
    Suffix,
}

#[derive(Clone, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub(crate) struct Rule {
    pub direction: Direction,
    pub pattern: String,
    pub train_labels: usize,
    pub train_subjects: usize,
    pub held_out: usize,
}

fn meaningful(pattern: &str) -> bool {
    const GENERIC: &str =
        "选择 请选择 切换 更换 调整 查看 打开 展开 设置 修改 点击 更多 其他 商品 产品
        select choose switch change adjust view open show more edit pick click";
    (2..=6).contains(&pattern.chars().count())
        && pattern.chars().all(char::is_alphabetic)
        && (!pattern.is_ascii() || pattern.len() >= 4)
        && !GENERIC
            .split_whitespace()
            .any(|word| pattern.eq_ignore_ascii_case(word))
}

impl Direction {
    fn matches(self, pattern: &str, label: &str) -> bool {
        // Require an entire word in English, e.g. "size" must not match "resize".
        match self {
            Self::Prefix => label.strip_prefix(pattern).is_some_and(|rest| {
                !pattern.is_ascii() || rest.is_empty() || rest.starts_with(' ')
            }),
            Self::Suffix => label
                .strip_suffix(pattern)
                .is_some_and(|rest| !pattern.is_ascii() || rest.is_empty() || rest.ends_with(' ')),
        }
    }

    fn fit(self, train: &[Example]) -> Option<&str> {
        // Only consider the longest common edge. Never shorten it to pass a test.
        let mut edge = train.first()?.picker.chars();
        while !train.iter().all(|e| self.matches(edge.as_str(), &e.picker)) {
            match self {
                Self::Prefix => edge.next_back(),
                Self::Suffix => edge.next(),
            }?;
        }
        let pattern = edge.as_str().trim_matches(' ');
        meaningful(pattern).then_some(pattern)
    }
}

/// Freeze the first sufficiently diverse prefix. A later validation failure
/// vetoes promotion even when subsequent examples would pass.
pub(crate) fn compile(examples: &[Example]) -> Option<Rule> {
    let mut labels = BTreeSet::new();
    let mut subjects = BTreeSet::new();
    let last = examples.iter().position(|e| {
        labels.insert(&e.picker);
        subjects.insert(&e.subject);
        labels.len() >= 2 && subjects.len() >= 2
    })?;
    let (train, test) = examples.split_at(last + 1);
    let (direction, pattern) = match (Direction::Prefix.fit(train), Direction::Suffix.fit(train)) {
        (Some(p), None) => (Direction::Prefix, p),
        (None, Some(p)) => (Direction::Suffix, p),
        _ => return None,
    };
    let mut rule = Rule {
        direction,
        pattern: pattern.to_owned(),
        train_labels: labels.len(),
        train_subjects: subjects.len(),
        held_out: 0,
    };
    for e in examples {
        if e.subject.is_empty()
            || !direction.matches(pattern, &e.picker)
            || e.alternatives.iter().any(|s| direction.matches(pattern, s))
        {
            return None;
        }
    }
    for e in test {
        // Record both independently. A repeat can introduce a new subject or
        // label, but only a row introducing both counts as independent evidence.
        let new_label = labels.insert(&e.picker);
        let new_subject = subjects.insert(&e.subject);
        rule.held_out += usize::from(new_label && new_subject);
    }
    (rule.held_out > 0).then_some(rule)
}

impl Rule {
    pub(crate) fn resolve<'a>(&self, visible: &'a [String]) -> Option<&'a str> {
        if self.train_labels < 2
            || self.train_subjects < 2
            || self.held_out == 0
            || !meaningful(&self.pattern)
        {
            return None;
        }
        let mut hits = visible
            .iter()
            .filter(|s| self.direction.matches(&self.pattern, s));
        let first = hits.next()?;
        hits.next().is_none().then_some(first.as_str())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn row(subject: &str, picker: &str) -> Example {
        Example {
            subject: subject.into(),
            picker: picker.into(),
            alternatives: vec!["查看配送".into()],
        }
    }

    fn history() -> Vec<Example> {
        vec![
            row("a", "选择规格"),
            row("b", "切换规格"),
            row("c", "调整规格"),
        ]
    }

    #[test]
    fn resolves_only_a_unique_current_label() {
        let rule = compile(&history()).unwrap();
        assert_eq!(rule.direction, Direction::Suffix);
        assert_eq!(rule.pattern, "规格");
        assert_eq!(
            rule.resolve(&["查看配送".into(), "更换规格".into()]),
            Some("更换规格")
        );
        assert_eq!(rule.resolve(&["查看配送".into()]), None);
        assert_eq!(rule.resolve(&["查看规格".into(), "更换规格".into()]), None);
        assert_eq!(rule.resolve(&["更换规格".into(), "更换规格".into()]), None);
    }

    #[test]
    fn malformed_rule_cannot_match_a_live_label() {
        let mut rule = compile(&history()).unwrap();
        rule.held_out = 0;
        assert_eq!(rule.resolve(&["更换规格".into()]), None);
        rule.held_out = 1;
        rule.pattern.clear();
        assert_eq!(rule.resolve(&["更换规格".into()]), None);
    }

    #[test]
    fn requires_both_kinds_of_novelty_in_the_same_later_row() {
        let mut rows = history();
        rows.pop();
        assert!(compile(&rows).is_none());
        rows.extend([
            row("a", "调整规格"),
            row("c", "选择规格"),
            row("c", "调整规格"),
        ]);
        assert!(compile(&rows).is_none());
        rows.push(row("d", "更换规格"));
        let rule = compile(&rows).unwrap();
        assert_eq!(
            (rule.train_subjects, rule.train_labels, rule.held_out),
            (2, 2, 1)
        );
        rows.extend([row("d", "更换规格"), row("a", "选择规格")]);
        assert_eq!(compile(&rows), Some(rule));
    }

    #[test]
    fn repeated_training_subject_or_label_delays_the_split() {
        for second in [row("a", "切换规格"), row("b", "选择规格")] {
            let rows = [row("a", "选择规格"), second, row("c", "调整规格")];
            assert!(compile(&rows).is_none());
        }
    }

    #[test]
    fn holdout_cannot_shorten_or_disambiguate_the_training_pattern() {
        for (a, b) in [
            ("选择商品规格", "切换商品规格"),
            ("配置甲规格", "配置乙规格"),
        ] {
            let rows = [
                row("a", a),
                row("b", b),
                row("c", "调整规格"),
                row("d", "更换规格"),
            ];
            assert!(compile(&rows).is_none());
        }
    }

    #[test]
    fn every_distractor_and_later_contradiction_vetoes_promotion() {
        for i in 0..4 {
            let mut rows = history();
            rows.push(row("a", "选择规格"));
            rows[i].alternatives.push("其他规格".into());
            assert!(compile(&rows).is_none());
        }
        let mut rows = history();
        rows.push(row("a", "更换版本"));
        assert!(compile(&rows).is_none());
    }

    #[test]
    fn rejects_generic_actions_fragments_and_oversized_patterns() {
        for edge in ["选择", "格", "规格一二三四五", "规格!", "Select ", "sizing"] {
            let rows = ["甲", "乙", "丙"].map(|s| row(s, &format!("{edge}{s}")));
            assert!(compile(&rows).is_none(), "{edge}");
        }
        let rows = [
            row("a", "Pick size"),
            row("b", "Set size"),
            row("c", "New size"),
        ];
        let rule = compile(&rows).unwrap();
        assert_eq!(rule.resolve(&["resize".into()]), None);
        assert_eq!(rule.resolve(&["Choose size".into()]), Some("Choose size"));
    }

    #[test]
    fn prefix_and_suffix_use_unicode_character_boundaries() {
        let rows = [
            row("a", "容量选项"),
            row("b", "容量调整"),
            row("c", "容量设置"),
        ];
        let rule = compile(&rows).unwrap();
        assert_eq!(rule.direction, Direction::Prefix);
        assert_eq!(rule.resolve(&["容量切换".into()]), Some("容量切换"));
        assert_eq!(rule.resolve(&["切换容量".into()]), None);
    }
}
