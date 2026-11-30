# SPDX-License-Identifier: Apache-2.0
"""The contact tag views show their colour with the ``color_swatch`` widget."""

from __future__ import annotations

from typing import Any

from modora import models, ui, view


class ContactTag(models.Model):
    _inherit = "contact.tag"

    @view(id="tag_list_swatch", inherit_id="contact.tag_list")
    def _view_list_swatch(self) -> Any:
        return ui.inherit(ui.attributes(ui.field("color"), widget="color_swatch"))

    @view(id="tag_form_swatch", inherit_id="contact.tag_form")
    def _view_form_swatch(self) -> Any:
        return ui.inherit(ui.attributes(ui.field("color"), widget="color_swatch"))
