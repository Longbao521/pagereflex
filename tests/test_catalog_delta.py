"""Offline checks for task-scoped, advisory capability hints."""
from copy import deepcopy
from unittest import TestCase

from pagereflex.catalog import Catalog


class DeltaTests(TestCase):
    def setUp(self):
        self.menu = dict(task="核实型号、评价和同款报价",
                         sites=dict(shop="商户", brand="厂商", forum="社区", docs="文档", new="新站"),
                         operations=dict(check="核实型号、评价和同款报价", read="只读使用说明",
                                         feedback="核实评价"))
        self.cards = [
            dict(site="docs", operation="read", detail="核对语言"),
            dict(site="forum", operation="check", detail="按原帖去重"),
            dict(site="brand", operation="check", detail="核实手册型号"),
            dict(site="shop", operation="check", detail="核对当前商品规格"),
            dict(site="removed", operation="check", detail="不再允许的站点"),
            dict(site="shop", operation="buy", detail="不再允许的操作"),
        ]

    def test_only_one_matching_operation_keeps_all_complementary_sources(self):
        catalog = Catalog(self.menu, self.cards + self.cards)
        before = [catalog.present(mode) for mode in ("flat", "index", "full")]
        hints, handles = catalog.delta()
        self.assertEqual(hints, {"候选操作与站点编号": {"check": ["forum#2", "brand#3", "shop#4"]}})
        self.assertEqual(handles, ["2", "3", "4"])
        self.assertEqual(catalog.expand("3"), dict(site="brand", operation="check",
                                                   condition="核实手册型号", related=["forum", "shop"]))
        handles.clear()
        self.assertEqual([catalog.present(mode) for mode in ("flat", "index", "full")], before)
        self.assertEqual(catalog.delta()[1], ["2", "3", "4"])

    def test_no_hints_on_single_site_no_match_tie_or_unlearned_winner(self):
        for override in (dict(sites={"shop": "商户"}), dict(task="近期天气"),
                         dict(task="核实评价"), dict(task="查询配送", operations={
                             "delivery": "查询配送", "check": "查询商品"})):
            with self.subTest(override=override):
                self.assertEqual(Catalog({**self.menu, **override}, self.cards).delta(), ({}, []))
        self.assertEqual(Catalog(self.menu, []).delta(), ({}, []))

    def test_advice_neither_grants_permissions_nor_blocks_exploration(self):
        original = deepcopy(self.menu)
        catalog = Catalog(self.menu, self.cards)
        catalog.delta()
        self.assertEqual(self.menu, original)
        plan = dict(sites=["new"], operation="feedback", expand="")
        self.assertEqual(catalog.validate(plan), dict(sites=["new"], operation="feedback"))
        for override in (dict(sites=["removed"]), dict(operation="buy")):
            with self.assertRaises(ValueError):
                catalog.validate({**plan, **override})
        with self.assertRaises(ValueError):
            catalog.expand("5")
