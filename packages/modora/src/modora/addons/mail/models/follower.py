# SPDX-License-Identifier: Apache-2.0
"""Followers: the contacts who receive a record's comments by email."""

from __future__ import annotations

import sqlalchemy as sa

from modora.db.functions import in_ids
from modora.orm import api, fields, models


class MailFollower(models.Model):
    _name = "mail.follower"
    _description = "Follower"
    _order = "id"

    res_model = fields.Char(string="Model", required=True, index=True)
    res_id = fields.Integer(string="Record", required=True, index=True)
    contact_id = fields.Many2one("contact.contact", string="Contact", required=True,
                                 ondelete="cascade", index=True)  # fmt: skip

    _unique = models.UniqueIndex(
        "res_model", "res_id", "contact_id", message="The contact already follows this record."
    )

    @api.private
    def _merge_prepare(
        self, model_name: str, field_name: str, target_id: int, source_ids: list[int]
    ) -> None:
        """A merge must not make a contact follow a record twice: drop the sources' follower
        rows that the target already has (one statement)."""
        table = self._sa_table
        mine = table.alias("target")
        if field_name == "contact_id":  # contacts merged: same record followed by both
            duplicate = sa.exists().where(
                mine.c.contact_id == target_id, mine.c.res_model == table.c.res_model,
                mine.c.res_id == table.c.res_id,
            )  # fmt: skip
            condition = sa.and_(in_ids(table.c.contact_id, source_ids), duplicate)
        elif field_name == "res_id":  # followed records merged: same contact on both
            duplicate = sa.exists().where(
                mine.c.res_model == model_name, mine.c.res_id == target_id,
                mine.c.contact_id == table.c.contact_id,
            )  # fmt: skip
            condition = sa.and_(
                table.c.res_model == model_name, in_ids(table.c.res_id, source_ids), duplicate
            )
        else:
            return
        self.env.cr.execute(sa.delete(table).where(condition))

    @api.private
    def _erase_references(self, model_name: str, ids: list[int], texts: list[str]) -> None:
        """An erased contact follows nothing any more."""
        if model_name == "contact.contact":
            table = self._sa_table
            self.env.cr.execute(sa.delete(table).where(in_ids(table.c.contact_id, ids)))
