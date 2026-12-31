# SPDX-License-Identifier: Apache-2.0
"""Half a year of deals, around the day of the installation: enough for every report."""

from datetime import timedelta

from modora.data import Command, call, record, ref
from modora.orm import fields

NOUPDATE = True  # an upgrade would move the deals to its own week

_now = fields.Datetime.now().replace(minute=0, second=0, microsecond=0)
TODAY = _now.date()


def _ago(days: float) -> str:
    return f"{_now - timedelta(days=days):%Y-%m-%d %H:%M:%S}"


def _day(ahead: int) -> str:
    return f"{_now + timedelta(days=ahead):%Y-%m-%d}"


BLUEFIN = ("contact.company_bluefin", "contact.person_alice")
CEDAR = ("contact.company_cedar", "contact.person_mei")
DUNE = ("contact.company_dune", "contact.person_omar")
JONAS = (None, "contact.person_jonas")
N, Q, P, G, WON, LOST = "new", "qualified", "proposal", "negotiation", "won", "lost"

# name, who, owner, one-off, a month, source, labels, the stages with how many days ago the deal
# entered each, days until the expected close, the reason it was closed for
DEALS = [
    ("Warehouse scanners", BLUEFIN, "demo", 18000, 0, "website", ["hardware"],
     [(N, 170), (Q, 163), (P, 150), (G, 141), (WON, 133)], -135, "fit"),
    ("Route planning", BLUEFIN, "admin", 0, 900, "referral", ["service"],
     [(N, 160), (Q, 152), (P, 139), (WON, 120)], -118, "relation"),
    ("Office move", CEDAR, "demo", 7500, 0, "website", [],
     [(N, 155), (Q, 149), (LOST, 140)], -120, "budget"),
    ("Stone catalogue", CEDAR, "admin", 12000, 0, "fair", ["service"],
     [(N, 148), (Q, 139), (P, 125), (LOST, 101)], -100, "competitor"),
    ("Data platform pilot", DUNE, "demo", 24000, 0, "referral", ["software"],
     [(N, 131), (Q, 126), (P, 110), (G, 96), (WON, 84)], -80, "fit"),
    ("Dashboards", DUNE, "admin", 0, 450, "website", ["software"],
     [(N, 128), (Q, 120), (P, 108), (WON, 95)], -90, "price_won"),
    ("Label printers", BLUEFIN, "demo", 3200, 0, "newsletter", ["hardware"],
     [(N, 117), (LOST, 104)], -90, "silence"),
    ("Home office", JONAS, "demo", 1900, 0, "website", [],
     [(N, 110), (Q, 105), (LOST, 92)], -80, "price"),
    ("Showroom lights", CEDAR, "admin", 9800, 0, "fair", ["hardware"],
     [(N, 98), (Q, 90), (P, 81), (G, 70), (LOST, 58)], -55, "competitor"),
    ("Support contract", DUNE, "demo", 0, 1200, "referral", ["service"],
     [(N, 95), (Q, 91), (P, 80), (WON, 66)], -60, "relation"),
    ("Pallet tracking", BLUEFIN, "admin", 15500, 300, "website", ["hardware", "software"],
     [(N, 88), (Q, 79), (P, 64), (G, 52), (WON, 41)], -40, "fit"),
    ("Studio chairs", JONAS, "demo", 2400, 0, "newsletter", [],
     [(N, 74), (LOST, 61)], -50, "no_fit"),
    ("Second warehouse", BLUEFIN, "demo", 42000, 0, "referral", ["hardware"],
     [(N, 62), (Q, 55), (P, 38), (G, 12)], 12, None),
    ("Quarry sensors", CEDAR, "admin", 21000, 150, "fair", ["hardware"],
     [(N, 57), (Q, 44), (P, 27)], 20, None),
    ("Forecast models", DUNE, "demo", 30000, 0, "website", ["software"],
     [(N, 49), (Q, 40), (P, 9)], 35, None),
    ("Training days", DUNE, "admin", 5400, 0, "referral", ["service"],
     [(N, 45), (Q, 33), (P, 22), (WON, 15)], -14, "relation"),
    ("Fleet tablets", BLUEFIN, "admin", 13600, 0, "website", ["hardware"],
     [(N, 36), (Q, 25)], 45, None),
    ("Price list app", CEDAR, "demo", 0, 380, "newsletter", ["software"],
     [(N, 31), (Q, 10)], 50, None),
    ("Garden studio", JONAS, "demo", 6200, 0, "website", [],
     [(N, 24), (Q, 19), (LOST, 6)], 10, "budget"),
    ("Cold storage", BLUEFIN, "demo", 27500, 0, "fair", ["hardware"], [(N, 16), (Q, 5)], 60, None),
    ("Stone samples", CEDAR, "admin", 1800, 0, "website", [], [(N, 11)], 40, None),
    ("Data audit", DUNE, "demo", 8800, 0, "newsletter", ["service"], [(N, 3)], 55, None),
    ("Meeting room", JONAS, None, 3100, 0, "website", [], [(N, 1)], None, None),
    ("Yard cameras", BLUEFIN, None, 11200, 0, "website", ["hardware"], [(N, 0)], None, None),
]  # fmt: skip

# the same for the other companies: the company, the currency it works in, its team
OTHER_DEALS = [
    ("north", "USD", "north", [
        ("Loading ramps", BLUEFIN, "demo", 16500, 0, "referral", ["hardware"],
         [(N, 84), (Q, 76), (P, 60), (WON, 43)], -42, "relation"),
        ("Night shift lights", CEDAR, "admin", 7400, 0, "website", ["hardware"],
         [(N, 52), (Q, 41), (LOST, 30)], -20, "price"),
        ("Gate control", BLUEFIN, "demo", 23000, 0, "fair", ["hardware", "software"],
         [(N, 40), (Q, 28), (P, 8)], 25, None),
        ("Yearly service", DUNE, "admin", 0, 640, "website", ["service"], [(N, 6)], 40, None),
    ]),
    ("south", "USD", None, [
        ("Sample room", CEDAR, "demo", 5200, 0, "newsletter", [],
         [(N, 66), (Q, 58), (WON, 37)], -35, "fit"),
        ("Archive scanning", JONAS, "demo", 3900, 0, "website", ["service"],
         [(N, 21), (Q, 9)], 30, None),
    ]),
    ("harbour", "EUR", "harbour", [
        ("Mooring ropes", BLUEFIN, "admin", 28500, 0, "fair", ["hardware"],
         [(N, 90), (Q, 81), (P, 63), (G, 50), (WON, 34)], -33, "fit"),
        ("Crane inspection", BLUEFIN, "admin", 0, 850, "referral", ["service"],
         [(N, 47), (Q, 35), (P, 14)], 18, None),
        ("Dock sensors", CEDAR, "admin", 19800, 0, "website", ["hardware"], [(N, 13)], 60, None),
    ]),
    ("harbour_jeddah", "SAR", None, [
        ("Container tracking", DUNE, "admin", 142000, 0, "referral", ["software"],
         [(N, 55), (Q, 42), (P, 20)], 28, None),
        ("Port training", DUNE, "admin", 36000, 0, "website", ["service"],
         [(N, 70), (Q, 61), (WON, 29)], -28, "price_won"),
    ]),
]  # fmt: skip


def _deal(key, row, company_key=None, currency="USD", team="sales"):
    name, who, owner, once, monthly, source, labels, path, close, reason = row
    history = [
        Command.create({
            "pipeline_id": ref("crm.pipeline_sales"), "to_stage_id": ref(f"stage_{stage}"),
            "from_stage_id": ref(f"stage_{path[i - 1][0]}") if i else False,
            "date": _ago(days), "days": path[i - 1][1] - days if i else 0,
            "value": once + 12 * monthly, "user_id": ref(f"base.user_{owner or 'admin'}"),
        }) for i, (stage, days) in enumerate(path)
    ]  # fmt: skip
    company, person = who
    stage, since = path[-1]
    return record(
        f"deal_{key}", "crm.deal", name=name, contact_id=ref(person),
        organization_id=ref(company) if company else False,
        user_id=ref(f"base.user_{owner}") if owner else False, team_id=ref(f"team_{team}") if team else False,
        company_id=ref(f"base.company_{company_key}" if company_key else "base.main_company"),
        currency_id=ref(f"locale.currency_{currency}"),
        amount=once, recurring_amount=monthly, source_id=ref(f"source_{source}"),
        campaign_id=ref(f"campaign_{source}") if source in ("fair", "newsletter") else False,
        label_ids=[Command.set([ref(f"label_{label}") for label in labels])],
        priority="2" if once > 20000 else "1" if once > 10000 else "0",
        pipeline_id=ref("pipeline_sales"), stage_id=ref(f"stage_{stage}"),
        date_open=_ago(path[0][1]), date_stage=_ago(since), date_closed=_ago(since) if stage in (WON, LOST) else False,
        expected_close=_day(close) if close is not None else False,
        close_reason_id=ref(f"reason_{reason}") if reason else False, change_ids=history,
    )  # fmt: skip


RECORDS = [
    record("team_sales", "org.team", name="Sales", response_hours=4, leader_id=ref("base.user_admin"), member_ids=[
        Command.create({"user_id": ref("base.user_admin"), "capacity": 0.5}),
        Command.create({"user_id": ref("base.user_demo")}),
    ]),
    record("team_north", "org.team", name="North sales", sequence=20,
           company_id=ref("base.company_north"), leader_id=ref("base.user_admin"),
           member_ids=[Command.create({"user_id": ref("base.user_admin")}),
                       Command.create({"user_id": ref("base.user_demo")})]),
    record("team_harbour", "org.team", name="Harbour sales", sequence=30,
           company_id=ref("base.company_harbour"), leader_id=ref("base.user_admin"),
           member_ids=[Command.create({"user_id": ref("base.user_admin")})]),
    record("source_website", "attribution.source", name="Website"),
    record("source_referral", "attribution.source", name="Referral"),
    record("source_newsletter", "attribution.source", name="Newsletter"),
    record("source_fair", "attribution.source", name="Trade fair"),
    record("campaign_fair", "attribution.campaign", name="Trade fair stand", key="fair-stand",
           user_id=ref("base.user_admin"), date_from=_day(-160), date_to=_day(-50),
           description="Everybody we met at the stand."),
    record("campaign_newsletter", "attribution.campaign", name="Customer newsletter",
           key="newsletter", user_id=ref("base.user_demo"), date_from=_day(-120),
           description="The letter of every month."),
    record("label_hardware", "crm.deal.label", name="Hardware", color=1),
    record("label_software", "crm.deal.label", name="Software", color=4),
    record("label_service", "crm.deal.label", name="Service", color=3),
    record("score_referral", "crm.score_rule", name="Somebody recommended us", points=35,
           domain="[('source_id.name', '=', 'Referral')]"),
    record("score_company", "crm.score_rule", name="It is a company", points=25,
           domain="[('organization_id', '!=', False)]"),
    record("score_large", "crm.score_rule", name="Worth more than 10,000", points=30,
           domain="[('value', '>', 10000)]"),
    record("score_newsletter", "crm.score_rule", name="Only read the newsletter", points=-10,
           domain="[('source_id.name', '=', 'Newsletter')]"),
    *(_deal(number, row) for number, row in enumerate(DEALS, 1)),
    *(_deal(f"{company}_{number}", row, company, currency, team)
      for company, currency, team, rows in OTHER_DEALS for number, row in enumerate(rows, 1)),
    record("form_contact", "crm.capture_form", name="Talk to us", source_id=ref("source_website"),
           intro="Tell us what you are looking for and we will call you back.",
           consent="I agree that my details are kept to answer me."),
    record("cadence_offer", "mail.cadence", name="Follow up the offer", model="crm.deal",
           domain="[('kind', '=', 'open')]", step_ids=[
               Command.create({"sequence": 10, "kind_id": ref("mail.kind_call"),
                               "summary": "Ask what they think of the offer", "delay_count": 3,
                               "assignee": "field", "assignee_field": "user_id"}),
               Command.create({"sequence": 20, "kind_id": ref("mail.kind_email"),
                               "summary": "Send a similar project", "delay_count": 4,
                               "assignee": "field", "assignee_field": "user_id"}),
           ]),
    record("stage_proposal", "crm.pipeline.stage", cadence_id=ref("cadence_offer")),
    *(record(f"target_{who}", "crm.target", user_id=ref(f"base.user_{who}"),
             team_id=ref("team_sales"), period="year", date_start=TODAY.replace(month=1, day=1),
             amount=amount) for who, amount in (("admin", 180000), ("demo", 240000))),
    *(record(f"target_next_{who}", "crm.target", user_id=ref(f"base.user_{who}"),
             team_id=ref("team_sales"), period="quarter",
             date_start=TODAY.replace(year=TODAY.year + 1, month=1, day=1),
             amount=amount) for who, amount in (("admin", 50000), ("demo", 65000))),
    call("crm.forecast_snapshot", "_cron_take", TODAY - timedelta(days=7)),  # last week's forecast
    record("rule_all", "crm.assignment_rule", name="Everything by turns",
           team_id=ref("team_sales")),
    record("template_offer", "mail.template", name="After the offer", model="crm.deal",
           subject="Our offer: {{ object.name }}", recipient_field="contact_id",
           body_html="<p>Dear {{ object.contact_id.name }},</p><p>Did you have time to look at "
                     "our offer? I am glad to answer your questions.</p><p>{{ user.name }}</p>"),
    record("entry_samples", "crm.capture_entry", via="form", form_id=ref("form_contact"),
           result="new", deal_id=ref("deal_21"), contact_id=ref("contact.person_mei"),
           date=_ago(11), name="Mei Lin", email="mei@cedarstone.example",
           organization="Cedar & Stone", subject="Stone samples",
           message="Could you send us samples of your three lightest colours?",
           consent="I agree that my details are kept to answer me."),
    record("entry_cameras", "crm.capture_entry", via="form", form_id=ref("form_contact"),
           result="new", deal_id=ref("deal_24"), contact_id=ref("contact.person_alice"),
           date=_ago(0), name="Alice Martin", email="alice@bluefin.example",
           organization="Bluefin Logistics", subject="Yard cameras",
           message="We need eight cameras for the yard before the summer.",
           consent="I agree that my details are kept to answer me."),
    record("search_large", "sys.saved_search", name="Worth more than 20,000", model="crm.deal",
           action_id=ref("action_deals"), user_id=False,
           domain=[["kind", "=", "open"], ["value", ">", 20000]], group_by=["user_id"]),
    record("activity_offer", "mail.activity", res_model="crm.deal", res_id=ref("deal_13"),
           summary="Send the revised offer", date_deadline=_day(-1),
           kind_id=ref("mail.kind_email"), user_id=ref("base.user_demo")),
    record("activity_call", "mail.activity", res_model="crm.deal", res_id=ref("deal_15"),
           summary="Call about the scope", date_deadline=_day(0),
           kind_id=ref("mail.kind_call"), user_id=ref("base.user_demo")),
    record("activity_visit", "mail.activity", res_model="crm.deal", res_id=ref("deal_14"),
           summary="Visit the quarry", date_deadline=_day(4),
           kind_id=ref("mail.kind_meeting"), user_id=ref("base.user_admin")),
]  # fmt: skip
