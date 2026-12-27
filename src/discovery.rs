//! Infer candidate page roles from a visible, grouped DOM/AX projection.
//! Group numbers are transient sibling/region identities supplied by the host.
//! Names are used only inside this call. Verification and promotion belong to the host.

use crate::Result;
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};

/// Deliberately has no Serialize or Debug implementation. Text can be private.
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Node {
    pub role: String,
    pub name: String,
    pub group: u32,
}

#[derive(Clone, Copy, Debug, Deserialize, Serialize, PartialEq, Eq, PartialOrd, Ord)]
#[serde(rename_all = "snake_case")]
pub enum Role {
    Search,
    Results,
    Detail,
    Reviews,
    Specs,
    Quote,
}

/// Only closed vocabulary and bounded aggregate counts may cross the storage boundary.
#[derive(Clone, Default, Debug, Deserialize, Serialize, PartialEq, Eq)]
#[serde(deny_unknown_fields)]
pub struct Fingerprint {
    pub roles: BTreeSet<Role>,
    pub search_forms: usize,
    pub largest_result_group: usize,
    pub titled_prices: usize,
    pub rated_items: usize,
    pub attribute_pairs: usize,
    pub mass_fields: usize,
}

fn positive_decimal(s: &str) -> bool {
    let digits = |v: &str| !v.is_empty() && v.bytes().all(|b| b.is_ascii_digit());
    let (whole, fraction) = s.split_once('.').map_or((s, None), |(w, f)| (w, Some(f)));
    digits(whole)
        && fraction.is_none_or(|f| f.len() <= 3 && digits(f))
        && s.bytes().any(|b| matches!(b, b'1'..=b'9'))
}

fn model_like(name: &str) -> bool {
    name.chars().any(char::is_alphabetic) && name.bytes().any(|b| b.is_ascii_digit())
}

fn price(s: &str) -> bool {
    s.strip_prefix(['¥', '￥', '$', '€', '£'])
        .or_else(|| s.strip_suffix('元'))
        .is_some_and(|number| positive_decimal(number.trim()))
}

fn mass(s: &str) -> bool {
    ["kg", "g", "千克", "克"].iter().any(|unit| {
        s.strip_suffix(unit)
            .is_some_and(|v| positive_decimal(v.trim()))
    })
}

// A rating needs an accompanying visible comment. Duplicate text across rows
// cannot turn a single review into a pattern.
fn comment(s: &str) -> Option<&str> {
    let stars = s.trim_start_matches('★');
    let body = stars.trim_start_matches('☆');
    let scale = s[..s.len() - body.len()].chars().count();
    (scale == 5 && stars != s && body.chars().any(char::is_alphabetic)).then_some(body.trim())
}

/// Infer multiple simultaneous roles. Abstain on ambiguous or insufficient signals.
/// No page URL, site identifier, task, navigation step or evaluator labels are used.
pub fn infer(nodes: &[Node]) -> Result<Fingerprint> {
    if nodes.len() > 2048
        || nodes
            .iter()
            .any(|n| n.role.len() > 64 || n.name.len() > 4096)
        || nodes.iter().map(|n| n.name.len()).sum::<usize>() > 256 * 1024
    {
        return Err("oversized page projection");
    }
    let mut groups: BTreeMap<u32, Vec<&Node>> = BTreeMap::new();
    for node in nodes {
        groups.entry(node.group).or_default().push(node);
    }
    let model_headings = nodes
        .iter()
        .filter(|n| n.role == "heading" && model_like(&n.name))
        .count();
    let mut facts = Fingerprint::default();
    let mut comments = BTreeSet::new();
    let mut attributes: BTreeMap<&str, BTreeSet<&str>> = BTreeMap::new();

    for group in groups.values() {
        let names = |roles: &[&str]| -> Vec<&str> {
            group
                .iter()
                .filter(|n| roles.contains(&n.role.as_str()))
                .map(|n| n.name.trim())
                .filter(|s| !s.is_empty())
                .collect()
        };
        if group.iter().filter(|n| n.role == "searchbox").count() == 1
            && !names(&["button"]).is_empty()
        {
            facts.search_forms += 1;
        }
        // Generic navigation links are weak evidence. Look for multiple distinct
        // model-like links in the same region, in conjunction with a search form.
        let links: BTreeSet<_> = names(&["link"])
            .into_iter()
            .filter(|name| model_like(name))
            .collect();
        facts.largest_result_group = facts.largest_result_group.max(links.len());
        if let [heading] = names(&["heading"]).as_slice() {
            if model_headings == 0 || model_like(heading) {
                facts.titled_prices += names(&["output", "status"])
                    .into_iter()
                    .filter(|s| price(s))
                    .count();
            }
        }
        if let [item] = names(&["listitem", "article"]).as_slice() {
            if let Some(text) = comment(item) {
                comments.insert(text);
            }
        }
        for (label, value) in [("term", "definition"), ("rowheader", "cell")] {
            if let ([key], [data]) = (names(&[label]).as_slice(), names(&[value]).as_slice()) {
                attributes.entry(key).or_default().insert(data);
            }
        }
    }
    facts.rated_items = comments.len();
    // A repeated field with conflicting values is not a reliable observation.
    for values in attributes.values().filter(|v| v.len() == 1) {
        facts.attribute_pairs += 1;
        facts.mass_fields += usize::from(values.iter().any(|value| mass(value)));
    }
    if facts.search_forms > 0 {
        facts.roles.insert(Role::Search);
        if facts.largest_result_group >= 2 {
            facts.roles.insert(Role::Results);
        }
    }
    // If several products appear on one surface, this projection cannot
    // attribute a rating, measurement or price to just one of them.
    if model_headings > 1 {
        return Ok(facts);
    }
    if facts.rated_items >= 2 {
        facts.roles.insert(Role::Reviews);
    }
    if facts.attribute_pairs >= 2 && facts.mass_fields > 0 {
        facts.roles.insert(Role::Specs);
    }
    if facts.titled_prices == 1 && !facts.roles.contains(&Role::Results) {
        facts.roles.extend([Role::Detail, Role::Quote]);
    }
    Ok(facts)
}

#[cfg(test)]
mod tests {
    use super::Role::*;
    use super::*;

    fn node(group: u32, role: &str, name: &str) -> Node {
        Node {
            group,
            role: role.to_owned(),
            name: name.to_owned(),
        }
    }

    #[test]
    fn results_need_joint_evidence_from_the_current_page() {
        let mut nodes = vec![
            node(1, "searchbox", ""),
            node(2, "button", "Find"),
            node(3, "link", "Bean Z7"),
            node(4, "link", "Bean Z8"),
            node(3, "link", "Bean Z7"),
            node(3, "link", "Help"),
        ];
        assert!(infer(&nodes).unwrap().roles.is_empty());
        nodes[1].group = 1;
        assert_eq!(infer(&nodes).unwrap().roles, BTreeSet::from([Search]));
        nodes[3].group = 3;
        let seen = infer(&nodes).unwrap();
        assert_eq!(seen.roles, BTreeSet::from([Search, Results]));
        assert_eq!(seen.largest_result_group, 2);
        nodes.reverse();
        for n in &mut nodes {
            n.group += 72;
        }
        assert_eq!(infer(&nodes).unwrap(), seen);
    }

    #[test]
    fn multiple_roles_share_a_page_without_persisting_text_or_group_ids() {
        let facts = infer(&[
            node(58732, "heading", "Private phone"),
            node(58732, "output", "￥2689"),
            node(7, "listitem", "★★★☆☆ 续航好"),
            node(8, "listitem", "★★★★★ Excellent case"),
            node(2, "term", "净重"),
            node(2, "definition", "187 克"),
            node(4, "term", "材质"),
            node(4, "definition", "铝合金"),
        ])
        .unwrap();
        assert_eq!(facts.roles, BTreeSet::from([Detail, Reviews, Specs, Quote]));
        let stored = serde_json::to_string(&facts).unwrap();
        for private in ["58732", "2689", "Private", "Excellent", "★", "克", "铝合金"] {
            assert!(!stored.contains(private));
        }
        assert_eq!(serde_json::from_str::<Fingerprint>(&stored).unwrap(), facts);
    }

    #[test]
    fn table_variation_and_conflicting_fields() {
        let mut nodes = vec![
            node(1, "cell", "0.187 kg"),
            node(1, "rowheader", "Mass"),
            node(2, "cell", "36 h"),
            node(2, "rowheader", "Power"),
        ];
        assert_eq!(infer(&nodes).unwrap().roles, BTreeSet::from([Specs]));
        nodes.extend([node(9, "cell", "200 g"), node(9, "rowheader", "Mass")]);
        let seen = infer(&nodes).unwrap();
        assert!(seen.roles.is_empty());
        assert_eq!(seen.attribute_pairs, 1);
        nodes.reverse();
        assert_eq!(infer(&nodes).unwrap(), seen);
    }

    #[test]
    fn reject_decoys_standalone_keywords_and_cross_group_evidence() {
        let nodes = [
            node(1, "button", "搜索 评论 价格 立即购买"),
            node(2, "heading", "Reviews Specs Quote Detail"),
            node(3, "output", "£299"),
            node(4, "listitem", "★★★★★"),
            node(5, "listitem", "★★★☆☆ Same"),
            node(6, "listitem", "★★★★★ Same"),
            node(7, "term", "weight"),
            node(8, "definition", "200 g"),
            node(9, "term", "storage"),
            node(9, "definition", "128 GB"),
        ];
        let seen = infer(&nodes).unwrap();
        assert_eq!((seen.rated_items, seen.mass_fields), (1, 0));
        assert!(seen.roles.is_empty());
    }

    #[test]
    fn ambiguous_products_and_unrelated_prices_do_not_describe_the_target() {
        let mut nodes = vec![
            node(1, "heading", "Lens L2"),
            node(2, "heading", "Delivery"),
            node(2, "output", "€9"),
            node(3, "listitem", "★★★★★ Sharp"),
            node(4, "listitem", "★★★★☆ Small"),
        ];
        assert_eq!(infer(&nodes).unwrap().roles, BTreeSet::from([Reviews]));
        nodes[1].name = "Lens L3".into();
        assert!(infer(&nodes).unwrap().roles.is_empty());
    }

    #[test]
    fn reject_invalid_amounts_and_multiple_offers() {
        for value in [
            "$-1",
            "¥0",
            "¥ 0.000",
            "￥2..3",
            "$123 click me",
            "1元起",
            "123",
        ] {
            assert!(infer(&[node(1, "heading", "X1"), node(1, "output", value)])
                .unwrap()
                .roles
                .is_empty());
        }
        let mut nodes = vec![node(1, "heading", "X1"), node(1, "output", " $ 3.99 ")];
        assert!(infer(&nodes).unwrap().roles.contains(&Quote));
        nodes.push(node(1, "output", "300元"));
        assert!(infer(&nodes).unwrap().roles.is_empty());
    }

    #[test]
    fn bound_projections_and_abstain_on_unknown_input() {
        assert_eq!(infer(&[]).unwrap(), Fingerprint::default());
        assert!(infer(&[node(1, "unknown", "search")])
            .unwrap()
            .roles
            .is_empty());
        assert!(infer(&[node(1, "heading", &"x".repeat(4097))]).is_err());
        let too_many: Vec<_> = (0..2049).map(|i| node(i, "heading", "x")).collect();
        assert!(infer(&too_many).is_err());
        let too_large: Vec<_> = (0..65)
            .map(|i| node(i, "link", &"x".repeat(4096)))
            .collect();
        assert!(infer(&too_large).is_err());
    }
}
