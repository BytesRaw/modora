# SPDX-License-Identifier: Apache-2.0
"""Demo conversations: a room for everyone, a private one and a direct chat."""

from datetime import timedelta
from typing import Any

from modora.addons.discuss.text import to_html
from modora.data import Command, record, ref
from modora.orm import fields

NOUPDATE = True

_now = fields.Datetime.now().replace(second=0)
#: Minutes since nine o'clock yesterday: what was said then stays on one day, whenever the demo
#: data are loaded.
_yesterday = 1440 + (_now.hour - 9) * 60 + _now.minute
_admin, _demo = ref("base.user_admin"), ref("base.user_demo")


def _said(name: str, room: str, author: Any, minutes_ago: int, text: str, **values: Any) -> Any:
    return record(
        name, "discuss.message", room_id=ref(room), author_id=author, text=text, body=to_html(text),
        date=f"{_now - timedelta(minutes=minutes_ago):%Y-%m-%d %H:%M:%S}", **values,
    )  # fmt: skip


def _with(*people: Any) -> list[Any]:
    return [
        Command.create({"user_id": user, "role": "member" if at else "owner"})
        for at, user in enumerate(people)
    ]


def _at(minutes_ago: int) -> str:
    return f"{_now - timedelta(minutes=minutes_ago):%Y-%m-%d %H:%M:%S}"


RECORDS = [
    record("general_admin", "discuss.member", room_id=ref("discuss.room_general"), user_id=_admin,
           role="owner"),
    record("general_demo", "discuss.member", room_id=ref("discuss.room_general"), user_id=_demo),
    record("room_offers", "discuss.room", name="Offers", kind="private",
           description="Offers being prepared", member_ids=_with(_demo, _admin)),
    _said("message_welcome", "discuss.room_general", _admin, _yesterday + 1440,
          "Welcome! This room is for **news and questions** of the whole team."),
    _said("message_fair", "discuss.room_general", _demo, _yesterday,
          "The stand for the trade fair is booked. Still to do:\n- print the leaflets\n"
          "- choose who travels on the first day"),
    _said("message_leaflets", "discuss.room_general", _admin, _yesterday - 20,
          "I will take care of the leaflets.", reply_to_id=ref("discuss.message_fair")),
    record("reaction_leaflets", "discuss.reaction", message_id=ref("discuss.message_leaflets"),
           user_id=_demo, emoji="👍"),
    _said("message_offer", "discuss.room_offers", _demo, 45,
          "Alice asked for the offer before Friday.",
          reference_ids=[Command.create({"res_model": "contact.contact",
                                         "res_id": ref("contact.person_alice")})]),
    _said("message_offer_answer", "discuss.room_offers", _admin, 35,
          "Fine, I will go through it this afternoon."),
]  # fmt: skip
