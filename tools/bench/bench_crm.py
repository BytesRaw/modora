# SPDX-License-Identifier: Apache-2.0
"""The CRM at scale on PostgreSQL (PLAN P14.12): 1,000,000 deals, a tenth of them open, with
the 3 million stage changes they made, and 2,000,000 contacts.

The screens are the requests the web client sends for them, one after the other (a browser
sends them together), for somebody who may see all deals. Each case has a target (ARCHITECTURE
§5.8), met on the development server (docs/benchmarks.md). A case above its target is named;
one above ``LIMIT`` times it fails the suite, in CI too, as in ``bench_discuss``.
``MODORA_BENCH_CRM_DEALS`` makes a smaller run (targets still apply).
"""

from __future__ import annotations

import itertools
import multiprocessing
import os
import tempfile
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Any

import flows as reference
import sqlalchemy as sa
from bench_core import report, suite

from modora.addons.base.models.sys_session import user_credential
from modora.db import Database, errors
from modora.modules import Loader
from modora.orm import SUPERUSER_ID, Command, Environment
from modora.tools import sql

DEALS = int(os.environ.get("MODORA_BENCH_CRM_DEALS", "1000000"))
CONTACTS = 2 * DEALS
SELLERS = 50
TEAMS = 5
DAYS = 3 * 365
"""The deals were opened evenly over so many days."""
SHARED_OUT = min(10_000, DEALS // 20)
CAPTURES = 50
"""A second."""
WORKERS = 4
"""Server processes."""
LIMIT = 3
"""Above this many times its target a case fails."""


def bench_crm(url: str, suite_name: str) -> None:
    suite(suite_name)
    print(f"{suite_name}: {DEALS:,} deals, {CONTACTS:,} contacts")
    with (
        tempfile.TemporaryDirectory(prefix="modora-crm-") as folder,
        reference.shop_database(url, Path(folder), ["crm"]) as registry,
    ):
        start = time.perf_counter()
        populate(registry)
        print(f"{suite_name}: filled in {time.perf_counter() - start:.0f} s")
        measure(registry)


def measure(registry: Any) -> None:
    above: list[str] = []
    failed: list[str] = []

    def timed(run: Callable[[], Any]) -> float:
        start = time.perf_counter()
        run()
        return time.perf_counter() - start

    def case(label: str, target: float, run: Callable[[], Any], repeat: int = 10) -> None:
        # the fastest run: other programs on the machine only make a run slower
        if repeat > 1:
            run()  # the statements are compiled and their pages are read once
        result(label, target, min(timed(run) for _ in range(repeat)))

    def result(label: str, target: float, seconds: float) -> None:
        report(f"{label} (target {target:g} ms)", seconds)
        if seconds * 1000 > target:
            above.append(f"{label}: {seconds * 1000:.1f} ms, target {target:g} ms")
        if seconds * 1000 > LIMIT * target:
            failed.append(above[-1])

    with registry.cursor() as cr:
        root = Environment(cr, SUPERUSER_ID, {}, su=True)
        seller = root["auth.user"].search([("login", "=", "s1")]).id
        companies = root["auth.user"].browse(seller).company_ids.ids
        env = Environment(  # the context the client sends
            cr, seller, {"lang": "en_US", "tz": "UTC", "uid": seller,
                         "allowed_company_ids": companies},
        )  # fmt: skip
        credential = user_credential(root, seller)

        def show(requests: list[Callable[[], Any]]) -> None:
            env.invalidate_all()  # a request finds nothing read before,
            credential.seed(root)  # but knows whose it is
            for request in requests:
                request()

        # in turn, so that a moment in which the machine is busy does not decide one of them
        shown = screens(env)
        rounds = [[timed(partial(show, screen[2])) for screen in shown] for _ in range(1 + 20)]
        for (label, target, _requests), *seconds in zip(shown, *rounds[1:], strict=True):
            result(label, target, min(seconds))
        cr.rollback()

    def share_out() -> None:
        with registry.cursor() as cr:  # not committed: the next round finds them again
            rules = Environment(cr, SUPERUSER_ID, {}, su=True)["crm.assignment_rule"]
            found = rules._run()
            assert found == SHARED_OUT, found
            rules.env.flush_all()
            cr.rollback()

    case(f"assigning {SHARED_OUT:,} deals", 15_000, share_out, repeat=2)

    # each its own request, to one of the server processes; every other one is by somebody who
    # is known
    numbers = itertools.count(1)
    database = registry.database
    with ProcessPoolExecutor(
        WORKERS, multiprocessing.get_context("spawn"), _start_worker,
        (database.url.render_as_string(hide_password=False), database.schema),
    ) as pool:  # fmt: skip

        def second() -> None:
            list(pool.map(_capture, itertools.islice(numbers, CAPTURES)))

        case(f"{CAPTURES} captures", 1_000, second)

    def learn() -> None:
        with registry.cursor() as cr:
            env = Environment(cr, SUPERUSER_ID, {}, su=True)
            assert env["crm.score_model"]._cron_learn() == 1
            env.flush_all()
            cr.rollback()

    case("training the scores", 60_000, learn, repeat=1)

    if above:
        print("above target:\n  " + "\n  ".join(above))
    if failed:
        raise SystemExit(f"above {LIMIT} times the target:\n  " + "\n  ".join(failed))


_worker: Any = None
"""The registry of a worker process."""


def _start_worker(url: str, schema: str | None) -> None:
    global _worker
    _worker = Loader(Database(url, schema=schema), data_dir=Path(tempfile.gettempdir())).registry()


def _capture(n: int) -> None:
    email = f"p{n * 17}@bench.example" if n % 2 else f"new{n}@bench.example"
    for _attempt in range(3):  # as the server does when two requests meet
        try:
            with _worker.cursor() as cr:
                Environment(cr, SUPERUSER_ID, {}, su=True)["crm.deal"]._capture([{
                    "name": f"Visitor {n}", "email": email, "message": "How much is it?",
                    "utm_source": f"source-{n % 10}",
                }], "form")  # fmt: skip
                cr.commit()
            return
        except errors.SerializationFailure:
            continue
    raise RuntimeError("capturing failed three times")


def screens(env: Any) -> list[tuple[str, float, list[Callable[[], Any]]]]:
    """``(name, target in ms, its requests)``, as the web client sends them."""
    deal, forecast = env["crm.deal"], env["crm.forecast"]
    funnel, rates = env["crm.funnel"], env["crm.win_rate"]
    pipeline = env["crm.pipeline"].search([], limit=1)
    now = datetime.now().replace(microsecond=0)
    month = now.replace(day=1, hour=0, minute=0, second=0)
    quarter = month.replace(month=(month.month - 1) // 3 * 3 + 1)
    year_ago = month.replace(year=month.year - 1)
    half_year_ago = (month - timedelta(days=150)).replace(day=1)

    def ran(start: datetime, back: int) -> dict[str, Any]:
        """The running period, and the same stretch of the one before."""
        before = start - timedelta(days=back)
        return {
            "period": [str(start), str(now)],
            "previous": [str(before), str(before + (now - start))],
        }

    named: dict[str, Any] = {"fields": {"display_name": {}}}
    labels = {"fields": {"display_name": {}, "color": {}}}
    card = {"name": {}, "organization_id": named, "contact_id": named, "value": {},
            "expected_close": {}, "is_response_late": {}, "is_stale": {}, "label_ids": labels,
            "activity_summary": {}, "activity_state": {}, "priority": {}, "user_id": named,
            "display_name": {}}  # fmt: skip
    form = _form_spec(env)
    one = deal.search([("kind", "=", "open")], limit=1, order="id desc").id
    mine = [("pipeline_id", "=", pipeline.id)]
    board = [*mine, ("is_current", "=", True)]
    is_open = [("kind", "=", "open")]
    current = [("is_current", "=", True)]
    return [
        ("board: first load", 300, [
            lambda: deal.read_group_spec(board, ["stage_id"],
                                         ["__count", "value:sum", "weighted_value:sum"], lanes=True),
            *(lambda stage=stage: deal.search_read_spec(
                card, domain=[*board, ("stage_id", "=", stage)], limit=40, count_limit=0)
              for stage in pipeline.stage_ids.ids),
        ]),
        ("deal form", 60, [
            lambda: deal.browse(one).read_spec(form),
            lambda: deal.browse(one).record_access(),
            lambda: env["crm.pipeline.stage"].name_search("", domain=mine, limit=30),
            lambda: deal.browse(one).message_fetch(),
        ]),
        ("forecast", 500, [
            lambda: forecast.read_group_spec(current, ["date:month"], [
                "__count", "closed:sum", "commit:sum", "best:sum", "weighted:sum",
                "last_weighted:sum", "target:sum"], limit=20_000),
        ]),
        ("dashboard", 2_000, [
            lambda: deal.aggregate_spec("value:sum", [("kind", "=", "won")], date="date_closed",
                                        **ran(month, 30)),
            lambda: rates.aggregate_spec("rate:avg", [], date="date", **ran(quarter, 91)),
            lambda: deal.aggregate_spec("weighted_value:sum", is_open),
            lambda: deal.aggregate_spec("__count", [("is_response_late", "=", True)]),
            lambda: deal.aggregate_spec("__count", [("is_stale", "=", True)]),
            lambda: forecast.read_group_spec(current, ["date:month"], [
                "__count", "weighted:sum", "commit:sum", "target:sum"], limit=20_000),
            lambda: deal.read_group_spec([("date_open", ">=", str(half_year_ago))],
                                         ["date_open:month"], ["__count", "value:sum"], limit=20_000),
            lambda: funnel.read_group_spec([("date", ">=", str(year_ago))], ["stage_id"],
                                           ["__count"], limit=20_000),
            lambda: rates.read_group_spec([("date", ">=", str(year_ago))], ["source_id"],
                                          ["__count", "rate:sum", "rate:count"], limit=20_000),
            lambda: deal.search_read_spec(
                {"name": {}, "stage_id": named, "expected_close": {}, "value": {},
                 "display_name": {}},
                domain=is_open, limit=5, order="value desc", count_limit=0),
        ]),
    ]  # fmt: skip


def _form_spec(env: Any) -> dict[str, Any]:
    """What the deal's form shows, as a read specification."""
    views = env["crm.deal"].get_views([[None, "form"]])
    described = views["models"]["crm.deal"]["fields"]
    names: set[str] = set()

    def walk(node: Any, of_deal: bool = True) -> None:
        if node["tag"] == "field" and of_deal:
            names.add(node["attrs"]["name"])
            of_deal = False  # below it are the fields of its lines
        for child in node.get("children", []):
            walk(child, of_deal)

    walk(views["views"]["form"]["arch"])
    relations = {"many2one", "many2many", "one2many"}
    return {
        name: {"fields": {"display_name": {}}} if described[name]["type"] in relations else {}
        for name in sorted(names) if name in described
    }  # fmt: skip


# ------------------------------------------------------------ the rows


def populate(
    registry: Any,
    deals: int = DEALS,
    contacts: int = CONTACTS,
    people: int = SELLERS,
    unassigned: int = SHARED_OUT,
) -> None:
    """The people through the ORM, the many rows by copying one that the ORM made."""
    with registry.cursor() as cr:
        env = Environment(cr, SUPERUSER_ID, {}, su=True)
        group = env.ref("crm.group_all").id
        sellers = env["auth.user"].create([
            {"name": f"Seller {i}", "login": f"s{i}", "group_ids": [Command.link(group)]}
            for i in range(people)
        ])  # fmt: skip
        size = people // TEAMS
        teams = env["org.team"].create([
            {"name": f"Team {i}", "member_ids": [
                Command.create({"user_id": user}) for user in sellers.ids[i * size : (i + 1) * size]
            ]} for i in range(TEAMS)
        ])  # fmt: skip
        env["crm.assignment_rule"].create({"name": "All", "team_id": teams[0].id})
        sources = env["attribution.source"].create([{"name": f"Source {i}"} for i in range(10)])
        year = datetime.now().year
        env["crm.target"].create([
            {"user_id": user, "period": "year", "date_start": f"{at}-01-01", "amount": 1_000_000}
            for user in sellers.ids for at in (year, year + 1)
        ])  # fmt: skip
        contact = env["contact.contact"].create({"name": "Person 0", "email": "p0@bench.example"})
        deal = env["crm.deal"].create({"name": "Deal 0", "contact_id": contact.id, "amount": 100})
        env.flush_all()

        _copy(cr, env["contact.contact"]._sa_table, contact.id, contacts, lambda n, _t: {
            "name": sa.func.concat("Person ", n),
            "email": sa.func.concat("p", n, "@bench.example"),
            "phone": sa.func.concat("+336", sa.func.lpad(sa.cast(n, sa.Text), 8, "0")),
        })  # fmt: skip

        stages = {s.kind: s for s in deal.pipeline_id.stage_ids if s.kind != "open"}
        opened = [s for s in deal.pipeline_id.stage_ids if s.kind == "open"]
        now = sa.func.date_trunc("second", sa.func.timezone("utc", sa.func.now()))

        def days(number: Any) -> Any:
            return number * sa.literal_column("interval '1 day'")

        def deal_row(n: Any, table: Any) -> dict[str, Any]:
            # the last tenth is open; of the others a third was won
            at_stage = _mixed(n, 1) % len(opened)
            kind = sa.case((n > deals * 0.9, "open"), (_mixed(n, 2) % 3 == 0, "won"), else_="lost")
            is_open = n > deals * 0.9

            def by_stage(pick: Callable[[Any], Any]) -> Any:
                return sa.case(
                    (sa.not_(is_open) & (_mixed(n, 2) % 3 == 0), pick(stages["won"])),
                    (sa.not_(is_open), pick(stages["lost"])),
                    *((at_stage == i, pick(stage)) for i, stage in enumerate(opened)),
                    else_=None,
                )

            began = now - days(sa.cast(deals - n, sa.Float) * DAYS / deals)
            ended = sa.func.least(began + days(5 + _mixed(n, 3) % 90), now)
            expected = sa.cast(now + days(_mixed(n, 4) % 90), sa.Date)
            value = 100 + _mixed(n, 5) % 10_000
            seller = _mixed(n, 6) % people
            return {
                "name": sa.func.concat("Deal ", n),
                "contact_id": contact.id + 1 + _mixed(n, 7) % contacts,
                "user_id": _pick(sellers.ids, seller),
                "team_id": _pick(teams.ids, seller // size),
                "source_id": _pick(sources.ids, _mixed(n, 8) % 10),
                "kind": kind, "stage_id": by_stage(lambda s: s.id),
                "reached_stage_id": sa.case(
                    (kind == "won", stages["won"].id), (is_open, by_stage(lambda s: s.id)),
                    else_=_pick([stage.id for stage in opened], _mixed(n, 9) % len(opened)),
                ),
                "probability": by_stage(lambda s: s.probability),
                "forecast_category": by_stage(lambda s: s.forecast_category or None),
                "date_open": began, "create_date": began,
                "date_stage": sa.case((is_open, began), else_=ended),
                "date_closed": sa.case((is_open, None), else_=ended),
                "stale_from": sa.case((is_open, began + days(14)), else_=None),
                "expected_close": expected,
                "forecast_date": sa.case((is_open, expected), (kind == "won", sa.cast(ended, sa.Date)),
                                         else_=None),
                "amount": value, "value": value,
                "weighted_value": value * by_stage(lambda s: s.probability) / 100,
            }  # fmt: skip

        table = env["crm.deal"]._sa_table
        _copy(cr, table, deal.id, deals, deal_row)
        # those nobody owns yet
        newest = sa.select(table.c.id).order_by(table.c.id.desc()).limit(unassigned)
        cr.execute(
            sa.update(table).where(table.c.id.in_(newest)).values(user_id=None, team_id=None)
        )

        # every deal went through a few open stages, and the closed ones to their last
        change = env["crm.deal.stage_change"]._sa_table
        cr.execute(sa.delete(change))
        steps = _numbers(len(opened))
        step = steps.c.n
        reached = 1 + _mixed(table.c.id, 9) % len(opened)
        base = {"deal_id": table.c.id, "pipeline_id": table.c.pipeline_id,
                "user_id": table.c.user_id, "value": table.c.value}  # fmt: skip
        ids = [stage.id for stage in opened]
        with _without_indexes(cr, change):
            _insert(cr, change, {
                **base, "from_stage_id": sa.case((step > 1, _pick(ids, step - 2)), else_=None),
                "to_stage_id": _pick(ids, step - 1), "days": 3,
                "date": table.c.date_open + days(step - 1),
            }, sa.select().select_from(table).join(steps, step <= reached))  # fmt: skip
            _insert(cr, change, {
                **base, "from_stage_id": _pick(ids, reached - 1), "to_stage_id": table.c.stage_id,
                "days": 10, "date": table.c.date_closed,
            }, sa.select().select_from(table).where(table.c.kind != "open"))  # fmt: skip
        env["crm.forecast_snapshot"]._cron_take((datetime.now() - timedelta(days=7)).date())
        cr.commit()
    with registry.database.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        for name in ("contact_contact", "crm_deal", "crm_deal_stage_change"):
            conn.execute(sql(f"VACUUM ANALYZE {name}"))


def _numbers(count: int) -> Any:
    """1 to ``count``, as the column ``n`` of a table."""
    series = sa.func.generate_series(1, count, type_=sa.Integer)
    return series.table_valued(sa.column("n", sa.Integer)).render_derived()


def _mixed(n: Any, salt: int) -> Any:
    """A whole number that looks like chance and is the same in every run."""
    chance = sa.func.hashint4(sa.cast(n, sa.Integer) + salt * 10_000_000, type_=sa.Integer)
    return sa.func.abs(chance // 2, type_=sa.Integer)


def _pick(ids: Iterable[int], index: Any) -> Any:
    return sa.case(dict(enumerate(ids)), value=index)


def _copy(cr: Any, table: Any, template: int, count: int, row: Callable[..., Any]) -> None:
    """``count`` copies of a row, each with the values ``row(n, table)`` of its own."""
    one = table.alias("template")
    numbers = _numbers(count)
    own = row(numbers.c.n, one)
    values = {c.name: own.get(c.name, one.c[c.name]) for c in table.c if c.name != "id"}
    with _without_indexes(cr, table):
        _insert(cr, table, values,
                sa.select().select_from(one).join(numbers, sa.true()).where(one.c.id == template))  # fmt: skip


def _insert(cr: Any, table: Any, values: dict[str, Any], rows: Any) -> None:
    columns = [sa.cast(sa.literal(v) if not isinstance(v, sa.ColumnElement) else v,
                       table.c[name].type).label(name) for name, v in values.items()]  # fmt: skip
    cr.execute(sa.insert(table).from_select(list(values), rows.add_columns(*columns)))


class _without_indexes:
    """Drops the indexes and foreign keys of a table for a while: filled and checked row by row
    they would take many minutes."""

    def __init__(self, cr: Any, table: Any) -> None:
        self.cr, self.name = cr, table.name

    def __enter__(self) -> None:
        self.indexes = self.cr.execute(sql(
            "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = current_schema()"
            " AND tablename = :name AND indexname NOT LIKE '%pkey'"
        ), {"name": self.name}).all()  # fmt: skip
        self.keys = self.cr.execute(sql(
            "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint"
            " WHERE contype = 'f' AND conrelid = CAST(:name AS regclass)"
        ), {"name": self.name}).all()  # fmt: skip
        for name, _definition in self.keys:
            self.cr.execute(sql(f'ALTER TABLE "{self.name}" DROP CONSTRAINT "{name}"'))
        for name, _definition in self.indexes:
            self.cr.execute(sql(f'DROP INDEX "{name}"'))

    def __exit__(self, *failed: Any) -> None:
        if failed[0] is None:
            self.cr.execute(sql("SET LOCAL maintenance_work_mem = '256MB'"))
            for _name, definition in self.indexes:
                self.cr.execute(sql(definition))
            for name, definition in self.keys:
                self.cr.execute(
                    sql(f'ALTER TABLE "{self.name}" ADD CONSTRAINT "{name}" {definition}')
                )
