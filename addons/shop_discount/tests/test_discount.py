# SPDX-License-Identifier: Apache-2.0
"""Tests of the discount extension: fields, the extended compute and confirmation, the
report totals and the inherited views."""

from __future__ import annotations

from modora import Command
from modora.exceptions import UserError, ValidationError
from modora.tests import TransactionCase, tagged


@tagged("shop")
class TestDiscount(TransactionCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.order = cls.env["shop.order"].create({
            "customer_id": cls.env.ref("contact.person_alice").id,
            "line_ids": [Command.create({"product": "Chair", "quantity": 4, "price": 50})],
        })  # fmt: skip

    def test_amounts(self):
        self.assertEqual(self.order.amount_total, 200)
        self.order.discount = 12.5
        self.assertEqual(
            (self.order.amount_subtotal, self.order.amount_discount, self.order.amount_total),
            (200, 25, 175),
        )
        self.order.line_ids.quantity = 2  # the shop's dependency still triggers the compute
        self.assertEqual(self.order.amount_total, 87.5)
        with self.assertRaises(ValidationError):
            self.order.discount = 120
            self.env.flush_all()

    def test_large_discounts_need_a_manager(self):
        demo = self.env.ref("base.user_demo")
        self.order.discount = 30
        with self.assertRaisesRegex(UserError, "shop manager"):
            self.order.with_user(demo.id).action_confirm()
        self.assertEqual(self.order.state, "draft")
        demo.group_ids = [Command.link(self.env.ref("shop.group_shop_manager").id)]
        self.env.invalidate_all()
        self.order.with_user(demo.id).action_confirm()
        self.assertEqual(self.order.state, "confirmed")  # the shop's confirmation ran too
        self.run_jobs()
        self.assertTrue(self.env["mail.message"].search_count(
            [("res_model", "=", "shop.order"), ("res_id", "=", self.order.id),
             ("message_type", "=", "email")]
        ))  # fmt: skip

    def test_small_discounts_are_fine(self):
        demo = self.env.ref("base.user_demo")
        self.order.discount = 5
        self.order.with_user(demo.id).action_confirm()
        self.assertEqual(self.order.state, "confirmed")

    def test_report_totals(self):
        self.order.discount = 10
        self.assertEqual(self.order._report_totals(),
                         ["amount_subtotal", "discount", "amount_discount", "amount_total"])  # fmt: skip
        html, _name, _type = self.env.ref("shop.report_order")._render_report(
            self.order.ids, "html"
        )
        self.assertIn(b"Discount (%)", html)
        self.assertIn(b"$180.00", html)

    def test_inherited_views(self):
        views = self.env["shop.order"].get_views(
            [[None, "form"], [None, "list"], [None, "search"]]
        )["views"]

        def names(node):
            return [node["attrs"].get("name"), *(n for c in node["children"] for n in names(c))]

        form = [n for n in names(views["form"]["arch"]) if n]
        self.assertEqual(form[form.index("currency_id") + 1], "discount")
        self.assertLess(form.index("amount_discount"), form.index("amount_total"))
        listed = [n for n in names(views["list"]["arch"]) if n]
        self.assertEqual(listed[listed.index("amount_total") - 1], "discount")
        self.assertIn("discounted", names(views["search"]["arch"]))
