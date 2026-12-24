# SPDX-License-Identifier: Apache-2.0
"""Tests of the shop (ARCHITECTURE §11): totals, numbering, the workflow, the printed order
and the confirmation email."""

from __future__ import annotations

from modora import Command
from modora.exceptions import UserError, ValidationError
from modora.tests import TransactionCase, tagged
from modora.tests.smtp import SmtpSink


@tagged("shop")
class TestOrder(TransactionCase):
    @classmethod
    def setUpClass(cls) -> None:
        super().setUpClass()
        cls.alice = cls.env.ref("contact.person_alice")

    def _order(self, **values):
        return self.env["shop.order"].create({
            "customer_id": self.alice.id,
            "line_ids": [Command.create({"product": "A", "quantity": 2, "price": 5}),
                         Command.create({"product": "B", "quantity": 1, "price": 2.5})],
            **values,
        })  # fmt: skip

    def test_total_and_number(self):
        order = self._order()
        self.assertEqual(order.amount_total, 12.5)
        self.assertEqual(order.line_count, 2)
        self.assertRegex(order.name, r"^SO\d{5}$")
        other = self._order()
        self.assertGreater(other.name, order.name)
        order.line_ids[0].quantity = 4
        self.assertEqual(order.amount_total, 22.5)
        self.assertEqual(order.currency_id, self.env.company.currency_id)

    def test_amounts_are_whole_cents(self):
        order = self._order(
            line_ids=[Command.create({"product": "A", "quantity": 3, "price": 0.1 + 0.2}),
                      Command.create({"product": "B", "quantity": 0.25, "price": 0.1})]
        )  # fmt: skip
        self.assertEqual(order.line_ids.mapped("subtotal"), [0.9, 0.03])
        self.assertEqual(order.amount_total, 0.93)

    def test_amounts_follow_a_change_of_the_currency(self):
        """What is known of a currency is forgotten when it changes."""
        order = self._order()
        line = order.line_ids[0]
        line.price = 1.234
        self.assertEqual(line.price, 1.23)
        order.currency_id.decimal_places = 3
        line.price = 1.2345
        self.assertEqual(line.price, 1.235)
        order.currency_id.rounding = 0.05
        line.price = 1.23
        self.assertEqual(line.price, 1.25)

    def test_workflow(self):
        order = self._order()
        self.assertTrue(order.action_confirm())
        self.assertEqual(order.state, "confirmed")
        with self.assertRaises(UserError):
            order.action_confirm()
        with self.assertRaises(UserError):
            order.action_draft()
        order.action_done()
        with self.assertRaises(UserError):
            order.action_cancel()
        cancelled = self._order()
        cancelled.action_cancel()
        cancelled.action_draft()
        self.assertEqual(cancelled.state, "draft")
        notes = self.env["mail.message"].search(
            [("res_model", "=", "shop.order"), ("res_id", "=", order.id),
             ("message_type", "=", "notification")]
        )  # fmt: skip
        self.assertTrue(notes.filtered(lambda m: "delivered" in (m.body or "")))
        # the status is tracked: draft → confirmed → done, one message per flush
        states = notes.mapped("change_ids").filtered(lambda c: c.field_name == "state")
        self.assertEqual(
            sorted((c.old_char, c.new_char) for c in states),
            [("confirmed", "done"), ("draft", "confirmed")],
        )

    def test_confirm_needs_lines(self):
        order = self.env["shop.order"].create({"customer_id": self.alice.id})
        with self.assertRaises(ValidationError):
            order.action_confirm()
            self.env.flush_all()

    def test_confirmation_email_with_the_order(self):
        order = self._order()
        with SmtpSink() as sink:
            sink.configure(self.env)
            order.action_confirm()
            self.assertFalse(self.env["mail.message"].search_count(
                [("res_model", "=", "shop.order"), ("res_id", "=", order.id),
                 ("message_type", "=", "email")]
            ))  # fmt: skip  # rendered by a job, not by the confirmation
            self.run_jobs(limit=1)
            [message] = self.env["mail.message"].search(
                [("res_model", "=", "shop.order"), ("res_id", "=", order.id),
                 ("message_type", "=", "email")]
            )  # fmt: skip
            self.assertEqual(message.subject, f"Order {order.name} confirmed")
            self.assertEqual(message.email_state, "outgoing")
            self.assertIn(self.alice, order.message_fetch()["followers"] and self.alice)
            self.assertGreaterEqual(self.run_jobs(), 1)
            self.assertTrue(sink.wait(1))
        self.assertEqual(message.email_state, "sent")
        received = sink.received[0]
        self.assertEqual(received.recipients, [self.alice.email])
        [pdf] = list(received.message.iter_attachments())
        self.assertEqual(pdf.get_filename(), f"Order-{order.name}.pdf")
        self.assertTrue(pdf.get_content().startswith(b"%PDF"))
        html = received.message.get_body(("html",))
        assert html is not None
        self.assertIn("$12.50", html.get_content())

    def test_printed_order(self):
        order = self._order(note="Leave at the door")
        action = self.env.ref("shop.report_order")
        content, filename, mimetype = action._render_report(order.ids, "pdf")
        self.assertTrue(content.startswith(b"%PDF"))
        self.assertEqual((filename, mimetype), (f"Order-{order.name}.pdf", "application/pdf"))
        html, _name, _type = action._render_report(order.ids, "html")
        self.assertIn(b"Leave at the door", html)
        self.assertEqual(order.action_print()["report"], "shop.report_order")

    def test_users_sell(self):
        demo = self.env.ref("base.user_demo")
        orders = self.env["shop.order"].with_user(demo.id)
        order = orders.create({"customer_id": self.alice.id,
                               "line_ids": [Command.create({"product": "C", "price": 1})]})  # fmt: skip
        order.action_confirm()
        self.assertEqual(order.state, "confirmed")

    def test_list_read_queries(self):
        orders = self.env["shop.order"]
        self.env.invalidate_all()
        with self.assertQueryCount(2):  # search + fetch, then the customers
            orders.search_fetch([], ["customer_id"]).mapped("customer_id.name")

    def test_views(self):
        described = self.env["shop.order"].get_views(
            [[None, "list"], [None, "kanban"], [None, "form"], [None, "search"]]
        )
        form = described["views"]["form"]["arch"]
        self.assertEqual(
            [child["tag"] for child in form["children"]], ["header", "sheet", "chatter"]
        )
        self.assertEqual(self.env["sys.action"].load_reports("shop.order")[0]["report"],
                         "shop.report_order")  # fmt: skip

    def test_related_record_buttons(self):
        """The order counts of the contact form's Orders button (added by this module through
        view inheritance) and the actions it opens, with the record as active_id."""
        first, second = self._order(), self._order()
        bob = self.env["contact.contact"].create({"name": "Bob Builder"})
        contacts = self.alice | bob
        contacts.invalidate_recordset()
        with self.assertQueryCount(1):  # one grouped count for the batch
            self.assertEqual(contacts.mapped("order_count"),
                             [self.alice.order_count, 0])  # fmt: skip
        self.assertGreaterEqual(self.alice.order_count, 2)
        self.assertEqual(first.customer_order_count, self.alice.order_count)

        # the button sits in the contact form's row of related-record buttons
        form = self.env["contact.contact"].get_views([[None, "form"]])["views"]["form"]["arch"]
        sheet = next(child for child in form["children"] if child["tag"] == "sheet")
        row = sheet["children"][0]
        self.assertEqual(row["tag"], "stat_buttons")
        self.assertIn("shop.action_customer_orders",
                      [button["attrs"]["name"] for button in row["children"]])  # fmt: skip

        actions = self.env["sys.action"]
        orders = self.env["shop.order"].search([("customer_id", "=", self.alice.id)])
        action = actions.load_action("shop.action_customer_orders", self.alice.id)
        self.assertEqual(self.env["shop.order"].search(action["domain"]), orders)
        self.assertEqual(action["context"], {"default_customer_id": self.alice.id})
        # from an order: the orders of its customer
        action = actions.load_action("shop.action_customer_orders_of_order", second.id)
        self.assertEqual(self.env["shop.order"].search(action["domain"]), orders)
        self.assertEqual(first.action_view_customer()["res_id"], self.alice.id)
