# SPDX-License-Identifier: Apache-2.0
"""The Discuss app: a screen of the client of its own, not a view of a model."""

from modora.data import menu, record

RECORDS = [
    record("action_discuss", "sys.action", name="Discuss", type="client", tag="discuss",
           path="discuss", target="main"),
    menu("menu_discuss", "Discuss", sequence=5, icon="discuss/icons/discuss.svg",
         action="action_discuss", groups=["base.group_user"]),
]  # fmt: skip
