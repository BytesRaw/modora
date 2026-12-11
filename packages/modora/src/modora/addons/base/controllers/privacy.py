# SPDX-License-Identifier: Apache-2.0
"""Personal-data export (PLAN P11.14): ``GET /web/personal-data/<model>/<id>`` downloads
everything stored about one record of a model with ``_personal_data = True`` as JSON."""

from __future__ import annotations

from starlette.responses import Response

from modora.addons.base.models.sys_privacy import personal_data
from modora.http import Controller, NotFound, request, route
from modora.tools import json as fast_json


class Privacy(Controller):
    @route("/web/personal-data/{model}/{record_id:int}", type="http", auth="user",
           methods=["GET"])  # fmt: skip
    def export(self, model: str, record_id: int) -> Response:
        env = request.env
        if model not in env.registry or not getattr(env[model], "_personal_data", False):
            raise NotFound(f"{model} holds no personal data")
        record = env[model].browse(record_id).exists()
        if not record:
            raise NotFound(f"{model} {record_id} not found")
        data = personal_data(record)
        name = f"personal-data-{model.replace('.', '-')}-{record_id}.json"
        return Response(
            fast_json.dumps(data, indent=True),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )
