# SPDX-License-Identifier: Apache-2.0
"""Currencies (ISO 4217) and exchange rates.

A rate says how many units of the currency one unit of a reference currency buys on a date.
Conversions divide by the source rate and multiply by the target rate, so any reference works
as long as rates of one company share it; a company normally gives its own currency the rate 1
(a currency without rate counts as 1). Rates of a company win over rates without company.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import sqlalchemy as sa

from modora import _, ui, view
from modora.exceptions import ValidationError
from modora.orm import api, fields, models
from modora.tools.rounding import round_half_up, round_to_step

_NBSP = "\N{NO-BREAK SPACE}"  # keeps the symbol next to the amount


class Currency(models.Model):
    _name = "locale.currency"
    _description = "Currency"
    _order = "active desc, name, id"
    _own_translations = True  # see lang.py

    name = fields.Char(required=True, size=3, help="ISO 4217 code, e.g. EUR.")
    full_name = fields.Char(translate=True, help="e.g. Euro")
    symbol = fields.Char()
    position = fields.Selection(
        [("before", "Before the amount"), ("after", "After the amount")],
        default="before",
        required=True,
        string="Symbol position",
    )
    numeric_code = fields.Char(size=3, help="ISO 4217 numeric code, e.g. 978.")
    decimal_places = fields.Integer(default=2)
    rounding = fields.Float(
        digits=(12, 6), help="Smallest amount step (default: one unit of the last decimal place)."
    )
    active = fields.Boolean(default=False)
    rate_ids = fields.One2many("locale.currency.rate", "currency_id", string="Rates")
    rate = fields.Float(
        compute="_compute_rate", digits=(16, 8), help="Rate on the context date for the company."
    )

    _name_unique = models.UniqueIndex("name", message="Currency codes must be unique.")

    @api.constrains("decimal_places", "rounding")
    def _check_rounding(self) -> None:
        for currency in self:
            if not 0 <= currency.decimal_places <= 12:
                raise ValidationError(
                    _(
                        "Currency {currency}: decimal places must be 0 to 12.",
                        currency=currency.name,
                    )
                )
            if currency.rounding < 0:
                raise ValidationError(
                    _("Currency {currency}: rounding cannot be negative.", currency=currency.name)
                )

    @api.depends("rate_ids.rate", "rate_ids.date", "rate_ids.company_id")
    def _compute_rate(self) -> None:
        moment = self._context_date()
        rates = self._rates(self.env.company, moment)
        for currency in self:
            currency.rate = rates.get(currency.id, 1.0)

    def _context_date(self) -> date:
        value: Any = self.env.context.get("date")
        if value is None:
            return fields.Date.today(self)
        return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])

    def _step(self) -> Decimal:
        if self.rounding:
            return Decimal(str(self.rounding))
        return Decimal(1).scaleb(-self.decimal_places)

    @api.private
    def round(self, amount: float) -> float:
        """``amount`` rounded to the currency's step (half away from zero)."""
        return self._round_amounts([amount])[0]

    @api.private
    def _amount_places(self) -> int | None:
        """The decimals amounts are rounded to; ``None`` when the step is another one."""
        return None if self.rounding else self.decimal_places

    def write(self, vals: Any) -> bool:  # type: ignore[override]
        self.env.transaction.places.clear()
        return super().write(vals)

    @api.private
    def _round_amounts(self, values: list[float]) -> list[float]:
        """Each of ``values`` rounded to the currency's step, half away from zero. ``Monetary``
        fields are rounded with it."""
        self.ensure_one()
        places = self._amount_places()
        if places is not None:
            return [round_half_up(value, places) for value in values]
        step = self._step()
        return [round_to_step(value, step) for value in values]

    @api.private
    def is_zero(self, amount: float) -> bool:
        """Whether ``amount`` rounds to zero in this currency."""
        return self.round(amount) == 0

    @api.private
    def _rates(self, company: Any, moment: date) -> dict[int, float]:
        """Latest rate on or before ``moment`` per currency of ``self`` (one query)."""
        if not self.ids:
            return {}
        rates = self.env["locale.currency.rate"].sudo()
        rates.flush_model()
        table = rates._sa_table
        company_ids = company.ids if company else []
        company_filter = table.c.company_id.is_(None)
        if company_ids:
            company_filter = sa.or_(company_filter, table.c.company_id.in_(company_ids))
        ranked = (
            sa.select(
                table.c.currency_id,
                table.c.rate,
                sa.func.row_number()
                .over(
                    partition_by=table.c.currency_id,
                    order_by=[
                        sa.case((table.c.company_id.is_(None), 1), else_=0),
                        table.c.date.desc(),
                        table.c.id.desc(),
                    ],
                )
                .label("position"),
            )
            .where(
                table.c.currency_id.in_([i for i in self.ids if type(i) is int]),
                table.c.date <= moment,
                company_filter,
            )
            .subquery()
        )
        stmt = sa.select(ranked.c.currency_id, ranked.c.rate).where(ranked.c.position == 1)
        return {row.currency_id: float(row.rate) for row in self.env.cr.execute(stmt).all()}

    @api.private
    def convert(
        self,
        amount: float,
        to_currency: Any,
        company: Any = None,
        moment: date | None = None,
        round: bool = True,
    ) -> float:
        """``amount`` in this currency converted to ``to_currency`` on ``moment`` (today)."""
        self.ensure_one()
        to_currency.ensure_one()
        if self == to_currency:
            return to_currency.round(amount) if round else amount
        company = company if company is not None else self.env.company
        rates = (self | to_currency)._rates(company, moment or fields.Date.today(self))
        value = amount / rates.get(self.id, 1.0) * rates.get(to_currency.id, 1.0)
        return to_currency.round(value) if round else value

    @api.private
    def format(self, amount: float) -> str:
        """``amount`` rounded and shown with the symbol, e.g. ``€ 1,234.50``."""
        self.ensure_one()
        number = f"{self.round(amount):,.{self.decimal_places}f}"
        symbol = self.symbol or self.name
        return (
            f"{symbol}{_NBSP}{number}" if self.position == "before" else f"{number}{_NBSP}{symbol}"
        )

    @view(id="currency_list", type="list")
    def _view_list(self) -> Any:
        return ui.list(
            ui.field("name"), ui.field("full_name"), ui.field("symbol"), ui.field("rate"),
            ui.field("active", widget="boolean"),
        )  # fmt: skip

    @view(id="currency_form", type="form")
    def _view_form(self) -> Any:
        return ui.form(
            ui.sheet(
                ui.group(
                    ui.group(ui.field("name"), ui.field("full_name"), ui.field("symbol"),
                             ui.field("position"), name="main"),
                    ui.group(ui.field("decimal_places"), ui.field("rounding"), ui.field("active"),
                             name="rounding"),
                ),
                ui.notebook(
                    ui.page("Rates",
                            ui.field("rate_ids", ui.list(ui.field("date"), ui.field("rate"),
                                                         editable="bottom"), nolabel=True),
                            name="rates"),
                ),
            )
        )  # fmt: skip

    @view(id="currency_search", type="search")
    def _view_search(self) -> Any:
        return ui.search(
            ui.field(
                "name", filter_domain="['|', ('name', 'ilike', self), ('full_name', 'ilike', self)]"
            ),
            ui.filter("active", "Active", domain=[("active", "=", True)]),
            ui.filter("archived", "Inactive", domain=[("active", "=", False)]),
        )


class CurrencyRate(models.Model):
    _name = "locale.currency.rate"
    _description = "Currency Rate"
    _order = "date desc, id desc"
    _rec_name = "date"

    currency_id = fields.Many2one("locale.currency", required=True, ondelete="cascade", index=True)
    date = fields.Date(required=True, default=fields.Date.today)
    rate = fields.Float(digits=(16, 8), required=True, default=1.0)
    company_id = fields.Many2one("org.company", ondelete="cascade")

    _unique_per_day = models.UniqueIndex(
        "currency_id", "date", "company_id", message="A currency has one rate per day and company."
    )

    @api.constrains("rate")
    def _check_rate(self) -> None:
        for rate in self:
            if rate.rate <= 0:
                raise ValidationError(_("Currency rates must be positive."))
