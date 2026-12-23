# SPDX-License-Identifier: Apache-2.0
"""``GET /studio/export/<id>`` downloads the customizations as a zipped addon: what the form
*Export customizations* (``studio.export``) was filled in with."""

from __future__ import annotations

import io
import zipfile

from starlette.responses import Response

from modora.http import Controller, NotFound, request, route


class StudioExportDownload(Controller):
    @route("/studio/export/{export_id:int}", type="http", auth="user", methods=["GET"])
    def download(self, export_id: int) -> Response:
        env = request.env
        wizard = env["studio.export"].search([("id", "=", export_id)])
        if not wizard or wizard.create_uid != env.user:
            raise NotFound("This export is gone. Start it again.")
        result = wizard._export()
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, text in result.files.items():
                archive.writestr(f"{result.name}/{name}", text)
        return Response(
            buffer.getvalue(),
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{result.name}.zip"'},
        )
