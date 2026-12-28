# SPDX-License-Identifier: Apache-2.0
"""Tests of the quotations bridge: from a deal to its order and back."""

from __future__ import annotations

from modora import Command
from modora.exceptions import AccessError
from modora.tests import TransactionCase, assert_query_count, tagged


@tagged("crm", "shop")
class TestDealOrders(TransactionCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.customer = cls.env.ref("contact.company_cedar")
        cls.deal = cls.env["crm.deal"].create({
            "name": "Shelves", "organization_id": cls.customer.id, "amount": 1000,
        })  # fmt: skip

    def order(self, price: float, **values):
        return self.env["shop.order"].create({
            "customer_id": self.customer.id, "deal_id": self.deal.id,
            "line_ids": [Command.create({"product": "Shelf", "quantity": 2, "price": price})],
            **values,
        })  # fmt: skip

    def test_the_value_follows_the_orders(self):
        self.assertEqual(self.deal.value, 1000)
        first = self.order(300)
        self.assertEqual(self.deal.value, 600)
        self.assertEqual(self.order(400).amount_total, 800)
        self.assertEqual(self.deal.value, 800)  # quotations are alternatives: the latest
        first.line_ids.price = 350
        self.deal.pipeline_id.win_on_order = False
        first.action_confirm()
        self.assertEqual(self.deal.value, 700)  # what was ordered
        self.assertEqual(self.deal.kind, "open")
        first.action_cancel()
        self.assertEqual(self.deal.value, 800)
        self.deal.value_from_orders = False
        self.assertEqual(self.deal.value, 1000)
        self.deal.write({"value_from_orders": True, "recurring_amount": 10})
        self.assertEqual(self.deal.value, 920)

    def test_confirming_wins_the_deal(self):
        demo = self.env.ref("base.user_demo")
        demo.group_ids = [Command.set([self.env.ref("shop.group_shop_user").id])]  # no CRM
        won = self.deal.pipeline_id._stage("won")
        won.required_field_ids = [Command.link(self.env["sys.model.field"].search(
            [("model", "=", "crm.deal"), ("name", "=", "expected_close")]).id)]  # fmt: skip
        self.env.flush_all()
        self.order(300).with_user(demo.id).action_confirm()
        self.env.invalidate_all()
        self.assertEqual(
            (self.deal.kind, self.deal.probability, self.deal.value), ("won", 100, 600)
        )
        bodies = " ".join(m["body"] for m in self.deal.message_fetch()["messages"])
        self.assertIn(f"Won by an order that {demo.name} confirmed.", bodies)

    def test_a_quotation_starts_with_the_deal(self):
        action = self.env["sys.action"].load_action("crm_shop.action_new_order", self.deal.id)
        self.assertEqual(action["context"], {"default_deal_id": self.deal.id})
        euro = self.env["locale.currency"].search([("name", "=", "EUR")])
        self.deal.currency_id = euro
        names = ["deal_id", "customer_id", "currency_id"]
        orders = self.env["shop.order"].with_context(**action["context"])
        self.assertEqual(
            orders.default_get(names),
            {"deal_id": self.deal.id, "customer_id": self.customer.id, "currency_id": euro.id},
        )
        # somebody who may not see the deal learns nothing of it
        demo = self.env.ref("base.user_demo")
        demo.group_ids = [Command.set([self.env.ref("shop.group_shop_user").id])]
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            orders.with_user(demo.id).default_get(names)

    def test_orders_are_counted_for_who_may_see_them(self):
        self.order(1)
        self.order(2)
        demo = self.env.ref("base.user_demo")
        for groups, seen in ((["crm.group_all"], (0, False)),
                             (["crm.group_all", "shop.group_shop_user"], (2, True))):  # fmt: skip
            demo.group_ids = [Command.set([self.env.ref(group).id for group in groups])]
            self.env.invalidate_all()
            deal = self.deal.with_user(demo.id)
            self.assertEqual((deal.order_count, deal.can_order), seen)
        self.env.invalidate_all()
        deals = self.env["crm.deal"].search([])
        deals.mapped("name")
        with assert_query_count(self.env, 1):
            deals.mapped("order_count")
